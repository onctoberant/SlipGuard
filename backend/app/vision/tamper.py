"""L5: หาร่องรอยการตัดต่อบนรูปสลิป

มี 2 ระดับ:
    1. baseline (ใช้ได้ทันที ไม่ต้องเทรน): ELA (Error Level Analysis) + กฎ threshold
    2. model (เมื่อเทรนเสร็จ): MobileNetV3 ที่ export เป็น .onnx (ดู ml/l5/) รันด้วย onnxruntime

------------------------------------------------------------------------
ELA คืออะไร (อธิบายแบบง่าย)
------------------------------------------------------------------------
JPEG เป็นการบีบอัดแบบเสียข้อมูล ทุกครั้งที่ save ซ้ำ รูปจะเปลี่ยนไปนิดหนึ่ง
แต่ส่วนที่ "เคยถูก save มาหลายรอบแล้ว" จะเปลี่ยนน้อยลงเรื่อยๆ (อิ่มตัว)

ELA = เอารูปมา save เป็น JPEG ใหม่อีกรอบ แล้วดูว่าแต่ละจุดเปลี่ยนไปเท่าไร
    - รูปจริงจากแอปธนาคาร: ทั้งรูปผ่านการบีบอัดมาจำนวนรอบเท่ากัน → เปลี่ยนพอๆ กันทั้งรูป
    - สลิปที่ถูกแก้: ตัวหนังสือที่พิมพ์ทับใหม่ยังไม่เคยถูกบีบอัด → ตรงนั้นเปลี่ยนมากกว่าส่วนอื่นชัดเจน

ela_score() วัดว่า "บริเวณที่เปลี่ยนมากที่สุด" ห่างจาก "ระดับปกติของรูปนั้น" แค่ไหน
เทียบเฉพาะบล็อกที่มีขอบ/ตัวหนังสือ (พื้นสีเรียบ ELA ≈ 0 เสมอ ไม่มีข้อมูล)

ข้อจำกัด (เขียนไว้ใน design ด้วย):
    - รูปที่ถูกบีบอัดหนักหลังแก้ (เช่นส่งผ่าน LINE หลายทอด) ร่องรอยจะจางลง
    - สลิปที่แก้แล้ว save เป็น PNG / แคปหน้าจอใหม่ทั้งใบ → ELA แทบไม่เห็นอะไร
    - ELA เห็นชัดเมื่อรูปเดิมถูกบีบอัดแรงกว่า ELA_QUALITY ถ้ารูปเดิม quality สูง (85–95) แทบไม่เห็น
    - แถบสี/โลโก้/QR ให้ค่าผิดปกติได้แม้ไม่ถูกแก้ → threshold ต้องจูนกับสลิปจริง
    (ผลทดลองกับรูปจำลองอยู่ใน docs/design/l5-tamper.md)

------------------------------------------------------------------------
กฎของทีม
------------------------------------------------------------------------
L5 ห้ามตัดสิน ❌ เอง จนกว่าจะผ่านเป้า "ผิดพลาดบน val ≤ 3%" (สลิปจริงโดนเตือนผิด ≤ 3%)
→ risk สูงสุด MAX_RISK = 40 (⚠️) ทั้ง baseline และ model
threshold ทุกตัวจูนบน train/val เท่านั้น ห้ามดู test
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from app.core.contracts import LayerResult
from app.vision.precheck import ImageInput, load_image  # ใช้ตัวเปิดรูปเดียวกับ L1/L2

LAYER = "L5_tamper"

# risk สูงสุดที่ L5 ให้ได้: 40 = ⚠️ (scoring.py: SUSPICIOUS_AT=30, FAIL_AT=70)
# เพิ่มได้เมื่อวัดบน val แล้ว false positive ≤ 3% เท่านั้น (บันทึกผลใน docs ก่อนแก้ค่า)
MAX_RISK = 40

# ---- ค่าของ ELA (ต้องตรงกันทั้งตอนเทรนใน ml/l5 และตอนใช้งานจริง)
ELA_QUALITY = 75        # quality ที่ใช้ save ซ้ำ: ELA เห็นชัดเมื่อ ≤ quality เดิมของรูป (รูปจาก LINE ราว 70–85)
BLOCK_PX = 16           # ขนาดบล็อกที่ใช้เฉลี่ย (ตัวหนังสือบนสลิปสูงราว 20–40px)
MIN_EDGE = 2.0          # บล็อกที่ขอบเฉลี่ยต่ำกว่านี้ = พื้นเรียบ ไม่มีข้อมูล ไม่นับ
WINDOW_BLOCKS = 3       # รวมบล็อกข้างเคียง 3×3 (≈ 48px) ให้ "บริเวณ" ที่ผิดปกติชนะ noise บล็อกเดียว
MIN_CONTENT_BLOCKS = 20 # บล็อกที่มีเนื้อหาน้อยกว่านี้ = ข้อมูลไม่พอ ไม่ตัดสิน

# ---- threshold ของ baseline (robust z-score ดู ela_score)
# จากรูปจำลอง: สลิปขาวดำปกติ ≈ 2.5–3, ตัวหนังสือพิมพ์ทับบนสลิป q70 ≈ 8.6
# แต่สลิปที่มีแถบสี/โลโก้ (ยังไม่ถูกแก้) ได้ 5–10 → ตั้งสูงไว้ก่อนเพื่อลดเตือนผิด
# 20 พ.ย. จูนด้วย ml/l5/ela_baseline.py บน train (จริง 106 + บันทึกซ้ำ q92 106 / ปลอม 232)
# ผล: ELA แยกจริง/ปลอมไม่ออก (median จริง 3.82 ≈ ปลอม 3.75 · recall train 6%, val 0/34)
# → ELA เป็นแค่ baseline + ตัวสำรองตอนไม่มี model · ตัวตัดสินจริงคือ model ONNX
# baseline ที่จูนจาก train = 5.2 (ใช้รายงาน A4 ใน ml/l5/runs/ela_baseline.json) แต่จับปลอมไม่ได้เลย
# → ค่าที่ใช้จริงตอนไม่มี model ตั้ง 12 ไว้ ลดสลิปจริงโดน ⚠️ (ไม่เสีย recall เพราะ 0/34 เท่ากัน)
ELA_THRESHOLD = 12.0

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- ELA


def _resave_diff(img: np.ndarray, quality: int) -> np.ndarray:
    """|รูป − รูปเดียวกันที่ save เป็น JPEG ซ้ำ| คืน uint8 ขนาดเท่ารูป"""
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("encode JPEG ไม่สำเร็จ")
    flag = cv2.IMREAD_GRAYSCALE if img.ndim == 2 else cv2.IMREAD_COLOR
    return cv2.absdiff(img, cv2.imdecode(buf, flag))


def ela_image(img: np.ndarray, quality: int = ELA_QUALITY) -> np.ndarray:
    """แผนที่ ELA แบบรูปสี 3 ช่อง uint8 (ยืดค่า ×10 ให้เห็นชัด) ใช้เป็น input ของ model และไว้ดูด้วยตา

    ยืดด้วยค่าคงที่ ไม่ normalize ต่อรูป เพื่อให้ "ระดับ" ELA เทียบกันข้ามรูปได้
    """
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    diff = _resave_diff(img, quality).astype(np.float32)
    return np.clip(diff * 10.0, 0, 255).astype(np.uint8)


def _block_means(values: np.ndarray, block: int) -> np.ndarray:
    """เฉลี่ยค่าเป็นบล็อก block×block (ตัดเศษขอบที่ไม่เต็มบล็อกทิ้ง)"""
    h, w = values.shape[:2]
    h, w = h - h % block, w - w % block
    return values[:h, :w].reshape(h // block, block, w // block, block).mean(axis=(1, 3))


def ela_score(image: ImageInput) -> float | None:
    """คะแนนความผิดปกติของ ELA ทั้งรูป ยิ่งสูงยิ่งน่าสงสัย (None = เปิดรูปไม่ได้/เนื้อหาน้อยเกิน)

    ขั้นตอน:
        1. ELA ของความสว่าง (ไม่ใช้สี เพราะ JPEG บีบสีแรงกว่าอยู่แล้ว ทำให้โลโก้สีดูผิดปกติ)
        2. เฉลี่ยเป็นบล็อก 16×16 แล้วหารด้วย "ความแรงของขอบ" ในบล็อกเดียวกัน
           (ตัวหนังสือหนา/คมได้ ELA สูงโดยธรรมชาติ หารแล้วเหลือแค่ "บีบอัดมาต่างกันไหม")
        3. รวมบล็อกข้างเคียง 3×3 → ได้ค่าต่อ "บริเวณ"
        4. robust z-score: (บริเวณที่สูงสุด − ค่ากลาง) ÷ MAD
           = บริเวณที่แปลกที่สุด ห่างจากระดับปกติของรูปนี้กี่ "ช่วงปกติ"
           ใช้ median/MAD แทน mean/std เพราะไม่ถูกดึงด้วยบริเวณที่ถูกแก้เอง
    """
    img = load_image(image)
    if img is None:
        return None
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    ela = _block_means(_resave_diff(gray, ELA_QUALITY).astype(np.float32), BLOCK_PX)
    edge = _block_means(np.abs(cv2.Laplacian(gray, cv2.CV_32F)), BLOCK_PX)
    content = edge >= MIN_EDGE
    if int(content.sum()) < MIN_CONTENT_BLOCKS:
        return None
    ratio = np.where(content, ela / np.maximum(edge, 1e-3), 0).astype(np.float32)

    k = np.ones((WINDOW_BLOCKS, WINDOW_BLOCKS), np.float32)
    total = cv2.filter2D(ratio, -1, k, borderType=cv2.BORDER_CONSTANT)
    count = cv2.filter2D(content.astype(np.float32), -1, k, borderType=cv2.BORDER_CONSTANT)
    regions = (total / np.maximum(count, 1))[count >= k.size / 2]  # บริเวณที่มีเนื้อหาอย่างน้อยครึ่งหนึ่ง
    if regions.size == 0:
        return None

    median = float(np.median(regions))
    mad = float(np.median(np.abs(regions - median))) * 1.4826  # ×1.4826 ให้เทียบเท่า std ของข้อมูลปกติ
    return (float(regions.max()) - median) / max(mad, 1e-6)


# ---------------------------------------------------------------- ONNX model


@dataclass
class OnnxTamperModel:
    """โหลด model .onnx ที่ export จาก ml/l5/export_onnx.py

    ค่าที่ต้องตรงกับตอนเทรน (ขนาด input, ใช้ RGB หรือ ELA, mean/std, threshold)
    ถูกฝังไว้ใน metadata ของไฟล์ .onnx แล้ว → ไม่ต้องตั้งค่าซ้ำฝั่ง backend
    """

    path: Path

    def __post_init__(self) -> None:
        import onnxruntime as ort  # import ตอนใช้ ให้ backend รันได้แม้ยังไม่ได้ลง onnxruntime

        self.session = ort.InferenceSession(str(self.path), providers=["CPUExecutionProvider"])
        meta = self.session.get_modelmeta().custom_metadata_map
        self.input_mode = meta.get("input_mode", "ela")                 # "rgb" หรือ "ela"
        self.height, self.width = json.loads(meta.get("input_size", "[448, 224]"))
        self.mean = np.array(json.loads(meta.get("mean", "[0.485, 0.456, 0.406]")), np.float32)
        self.std = np.array(json.loads(meta.get("std", "[0.229, 0.224, 0.225]")), np.float32)
        self.threshold = float(meta.get("threshold", "0.5"))            # เลือกบน val ให้ FP ≤ 3%
        self.input_name = self.session.get_inputs()[0].name

    def preprocess(self, img_bgr: np.ndarray) -> np.ndarray:
        """ต้องเหมือน ml/l5/dataset.py ทุกขั้น ไม่งั้นผลจริงจะไม่ตรงกับที่วัดตอนเทรน"""
        x = ela_image(img_bgr) if self.input_mode == "ela" else img_bgr
        x = cv2.cvtColor(x, cv2.COLOR_BGR2RGB)
        x = cv2.resize(x, (self.width, self.height), interpolation=cv2.INTER_AREA)
        x = (x.astype(np.float32) / 255.0 - self.mean) / self.std
        return x.transpose(2, 0, 1)[None]  # HWC → 1×C×H×W

    def predict(self, img_bgr: np.ndarray) -> float:
        """ความน่าจะเป็นที่รูปถูกตัดต่อ (0–1)"""
        logits = self.session.run(None, {self.input_name: self.preprocess(img_bgr)})[0]
        return float(1.0 / (1.0 + np.exp(-logits.reshape(-1)[0])))  # sigmoid


@lru_cache(maxsize=1)
def default_model() -> OnnxTamperModel | None:
    """โหลด model จาก env TAMPER_MODEL_PATH ครั้งเดียว ถ้าไม่ได้ตั้งหรือโหลดไม่ได้ → ใช้ ELA baseline"""
    path = os.environ.get("TAMPER_MODEL_PATH")
    if not path:
        logger.warning("L5: ไม่ได้ตั้ง TAMPER_MODEL_PATH → ใช้ ELA baseline")
        return None
    if not Path(path).is_file():
        logger.warning("L5: ตั้ง TAMPER_MODEL_PATH=%s แต่ไม่พบไฟล์ → ใช้ ELA แทน", path)
        return None
    try:
        model = OnnxTamperModel(Path(path))
    except Exception:  # noqa: BLE001 — model พังต้องไม่ทำให้ทั้งระบบตรวจสลิปพัง
        logger.warning("L5: โหลด model %s ไม่ได้ → ใช้ ELA แทน", path, exc_info=True)
        return None
    logger.warning("L5: ใช้ model %s", path)
    return model


# ---------------------------------------------------------------- ฟังก์ชันหลัก


def _cap(risk: int) -> int:
    return max(0, min(MAX_RISK, risk))


def check_tamper(
    image: ImageInput,
    model: OnnxTamperModel | None = None,
    threshold: float = ELA_THRESHOLD,
) -> LayerResult:
    """ฟังก์ชันหลักของ L5: รับรูปสลิป คืน LayerResult (risk ไม่เกิน MAX_RISK เสมอ)

    - มี model → ใช้ผลของ model ตัดสิน (แนบคะแนน ELA ไว้ใน reason เพื่อช่วยแม่ค้าดู)
    - ไม่มี model → ใช้ ELA baseline
    - เปิดรูปไม่ได้ / ข้อมูลไม่พอ → ผ่านแบบไม่ให้ risk (L1 แจ้งลูกค้าเรื่องรูปแล้ว)
    """
    img = load_image(image)
    if img is None:
        return LayerResult(layer=LAYER, passed=False, risk=0, reason="ข้าม L5: เปิดรูปไม่ได้")

    if model is None:
        model = default_model()

    score = ela_score(img)

    if model is not None:
        prob = model.predict(img)
        if prob >= model.threshold:
            return LayerResult(layer=LAYER, passed=False, risk=_cap(MAX_RISK),
                               reason=f"พบร่องรอยที่อาจถูกตัดต่อ (model {prob:.2f}) กรุณาตรวจสลิปด้วยตัวเอง")
        return LayerResult(layer=LAYER, passed=True, risk=0)

    if score is None:
        return LayerResult(layer=LAYER, passed=False, risk=0, reason="ข้าม L5: รูปมีรายละเอียดน้อยเกินจะตรวจ")
    if score >= threshold:
        return LayerResult(layer=LAYER, passed=False, risk=_cap(MAX_RISK),
                           reason=f"พบบางส่วนของรูปบีบอัดต่างจากส่วนอื่น อาจถูกตัดต่อ (ELA {score:.1f}) "
                                  "กรุณาตรวจสลิปด้วยตัวเอง")
    return LayerResult(layer=LAYER, passed=True, risk=0)
