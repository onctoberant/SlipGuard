"""ของที่ใช้ร่วมกันใน ml/l5: อ่าน config, อ่าน labels, ชุดข้อมูล, ตัววัดผล, เลือก threshold

ทุกสคริปต์ใน ml/l5 import จากไฟล์นี้ เพื่อให้ "ข้อมูลเข้า" และ "วิธีวัด" เหมือนกันทุกที่
ELA ใช้ฟังก์ชันจาก backend (app.vision.tamper.ela_image) ตัวเดียวกับตอนใช้งานจริง
→ ตอนเทรนกับตอนรันจริงเตรียมรูปเหมือนกันแน่นอน

20 พ.ย. เพิ่ม 2 อย่าง:
1. หารูปในโฟลเดอร์ย่อยเอง (โครง drive: Real/ + Fake/ + Fake_gen/) — คอลัมน์ file เป็นชื่อไฟล์อย่างเดียว
   แบบเดียวกับ app.verify.evaluate ของวี
2. สลิปจริงบันทึกซ้ำ (resave) เป็นตัวควบคุม: สลิปปลอมทุกใบถูกเปิดแล้วบันทึก JPEG ใหม่ (บีบอัด 2 รอบ)
   ส่วนสลิปจริงบีบอัดรอบเดียว → model อาจจำแค่ "รูปนี้ถูกบันทึกซ้ำ" แทนร่องรอยตัดต่อ
   จึงเพิ่มสลิปจริงที่บันทึก JPEG ซ้ำ (คุณภาพเดียวกับสคริปต์แพรว) โดยไม่แก้อะไร ติด label "จริง"
   ทุก split → model ต้องแยกให้ได้ว่า "ถูกบันทึกซ้ำเฉยๆ" ไม่ใช่ปลอม
   สำเนา resave สร้างจากสลิปจริงใน split เดียวกันเท่านั้น (ไม่ข้าม split)

ทุกสคริปต์เปิดรูปผ่าน read_item() / item_bytes() เท่านั้น (ห้ามใช้ images / it.file ตรงๆ)
"""

from __future__ import annotations

import csv
import json
import random
import sys
from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]          # รากของ repo
sys.path.insert(0, str(ROOT / "backend"))            # ให้ import app.* ได้

from app.vision.tamper import ela_image  # noqa: E402

INPUT_MODES = ("rgb", "ela")
SPLITS = ("train", "val", "test")
IMAGENET_MEAN = [0.485, 0.456, 0.406]
IMAGENET_STD = [0.229, 0.224, 0.225]
IMAGE_EXTS = {".jpg", ".jpeg", ".png"}


# ---------------------------------------------------------------- config


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["_path"] = str(path)
    return cfg


def set_seed(seed: int) -> None:
    """ตั้ง seed ทุกที่ที่มีการสุ่ม ให้รันซ้ำได้ผลใกล้เคียงเดิม (บน CPU จะได้ผลเหมือนเดิม)"""
    import torch

    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True, warn_only=True)


# ---------------------------------------------------------------- labels


@dataclass(frozen=True)
class Item:
    file: str
    bank: str
    split: str
    is_fake: bool
    fake_type: str
    resave_quality: int | None = None   # มีค่า = สลิปจริงที่บันทึก JPEG ซ้ำด้วยคุณภาพนี้ (ตัวควบคุม)

    @property
    def name(self) -> str:
        """ชื่อไว้แสดง/บันทึกผล (แยกรูปเดิมกับรูป resave)"""
        return f"{self.file}#resave{self.resave_quality}" if self.resave_quality else self.file

    @property
    def is_resaved(self) -> bool:
        return bool(self.resave_quality)


def check_source_split(rows: list[dict]) -> None:
    """กัน leakage: สลิปปลอมที่มี source_file ต้องอยู่ split เดียวกับสลิปต้นฉบับ

    (make_fake_slips.py ทำแบบนี้อยู่แล้ว ตรงนี้กันกรณีแก้ split ใน labels ด้วยมือภายหลัง)
    """
    split_of = {Path(r["file"].strip()).name: r["split"].strip() for r in rows}
    bad = []
    for r in rows:
        src = Path((r.get("source_file") or "").strip()).name
        if src and src in split_of and split_of[src] != r["split"].strip():
            bad.append(f"{r['file'].strip()} ({r['split'].strip()}) ← {src} ({split_of[src]})")
    if bad:
        raise SystemExit(f"สลิปปลอม {len(bad)} ใบอยู่คนละ split กับต้นฉบับ (leakage) เช่น {bad[:3]}")


def load_items(labels: Path, split: str | tuple[str, ...], resave_quality: int | None = None) -> list[Item]:
    """อ่าน labels_all.csv เลือกเฉพาะ split ที่ต้องการ

    resave_quality: ถ้าใส่ (เช่น 92) จะเพิ่มสำเนา "สลิปจริงบันทึกซ้ำ" ของสลิปจริงทุกใบใน split เดียวกัน
    (label = จริง) · ไม่ใส่ = ได้แค่แถวใน labels ตามเดิม
    """
    splits = (split,) if isinstance(split, str) else tuple(split)
    with open(labels, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    items = [Item(r["file"].strip(), r["bank"].strip(), r["split"].strip(), r["is_fake"].strip() == "1",
                  (r.get("fake_type") or "").strip()) for r in rows]
    missing = [i.file for i in items if i.split not in SPLITS]
    if missing:
        raise SystemExit(f"labels มีแถวที่ยังไม่มี split {len(missing)} แถว (รัน backend/scripts/split_dataset.py ก่อน)")
    dup = sorted(f for f, n in Counter(i.file for i in items).items() if n > 1)
    if dup:
        raise SystemExit(f"labels มีชื่อไฟล์ซ้ำ {len(dup)} ชื่อ เช่น {dup[:3]}")
    check_source_split(rows)
    items = [i for i in items if i.split in splits]
    if resave_quality:
        items += [replace(i, resave_quality=int(resave_quality)) for i in items if not i.is_fake]
    return items


def require_both_classes(items: list[Item], split: str) -> None:
    n_fake = sum(i.is_fake for i in items)
    if n_fake == 0 or n_fake == len(items):
        raise SystemExit(f"split {split} ต้องมีทั้งสลิปจริงและสลิปปลอม (ตอนนี้ปลอม {n_fake}/{len(items)}) "
                         "→ รอสลิปปลอมที่ทำตาม real_split_for_praew.csv ก่อน")


# ---------------------------------------------------------------- หารูป + เปิดรูป


@lru_cache(maxsize=None)
def _image_index(images: str) -> dict[str, Path]:
    """ชื่อไฟล์ → path ของทุกรูปใต้โฟลเดอร์ images (รวมโฟลเดอร์ย่อย) · สร้างครั้งเดียวต่อโฟลเดอร์"""
    index: dict[str, Path] = {}
    dup: list[str] = []
    for p in sorted(Path(images).rglob("*")):
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS and not p.name.startswith("."):
            if p.name in index:
                dup.append(p.name)
            index[p.name] = p
    if dup:
        raise SystemExit(f"ชื่อรูปซ้ำในหลายโฟลเดอร์ {len(dup)} ชื่อ เช่น {dup[:3]} → เปลี่ยนชื่อให้ไม่ซ้ำก่อน")
    return index


def find_image(images: Path, file: str) -> Path:
    """หา path ของรูปจากชื่อไฟล์ (ลองตรงๆ ก่อน ไม่เจอค่อยหาในโฟลเดอร์ย่อย)"""
    direct = Path(images) / file
    if direct.is_file():
        return direct
    path = _image_index(str(images)).get(Path(file).name)
    if path is None:
        raise SystemExit(f"หารูปไม่เจอ: {file} (ใต้ {images})")
    return path


def encode_jpeg(img_bgr: np.ndarray, quality: int) -> bytes:
    """บันทึกเป็น JPEG คุณภาพ quality (แบบเดียวกับ write_image ใน make_fake_slips.py)"""
    ok, buf = cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        raise SystemExit("บันทึก JPEG ไม่ได้")
    return buf.tobytes()


def decode(data: bytes) -> np.ndarray | None:
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def resave_jpeg(img_bgr: np.ndarray, quality: int) -> np.ndarray:
    """บันทึกเป็น JPEG คุณภาพ quality แล้วเปิดกลับ (จำลองการบันทึกซ้ำแบบสคริปต์สลิปปลอม ไม่แก้เนื้อหา)"""
    return decode(encode_jpeg(img_bgr, quality))


def item_bytes(it: Item, images: Path) -> bytes:
    """bytes ของรูปแบบที่ backend จะได้รับ · ตัวควบคุม = ไฟล์เดิมที่บันทึก JPEG ซ้ำ 1 รอบ"""
    path = find_image(images, it.file)
    data = path.read_bytes()
    if not it.resave_quality:
        return data
    img = decode(data)
    if img is None:
        raise SystemExit(f"เปิดรูปไม่ได้: {path}")
    return encode_jpeg(img, it.resave_quality)


def read_item(it: Item, images: Path) -> np.ndarray:
    """เปิดรูปของ item เป็น BGR · ถ้าเป็นตัวควบคุมจะบันทึก JPEG ซ้ำก่อนคืน"""
    img = decode(item_bytes(it, images))
    if img is None:
        raise SystemExit(f"เปิดรูปไม่ได้: {it.name}")
    return img


# ---------------------------------------------------------------- เตรียมรูป


def prepare(img_bgr: np.ndarray, mode: str, size: tuple[int, int]) -> np.ndarray:
    """รูป BGR → array float32 C×H×W ที่ normalize แล้ว (ต้องตรงกับ OnnxTamperModel.preprocess ใน backend)

    ลำดับสำคัญ: ทำ ELA กับ "รูปเต็มขนาด" ก่อน แล้วค่อยย่อ
    (ถ้าย่อก่อน ร่องรอยการบีบอัดของ JPEG จะหายไปกับการย่อ)
    """
    x = ela_image(img_bgr) if mode == "ela" else img_bgr
    x = cv2.cvtColor(x, cv2.COLOR_BGR2RGB)
    h, w = size
    x = cv2.resize(x, (w, h), interpolation=cv2.INTER_AREA)
    x = (x.astype(np.float32) / 255.0 - np.array(IMAGENET_MEAN, np.float32)) / np.array(IMAGENET_STD, np.float32)
    return x.transpose(2, 0, 1)


def load_tensors(items: list[Item], images: Path, mode: str, size: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """โหลดรูปทั้งหมดเข้าหน่วยความจำครั้งเดียว (ชุดข้อมูลมีหลักร้อยรูป ไม่ต้องโหลดใหม่ทุก epoch)"""
    xs, ys = [], []
    for it in items:
        xs.append(prepare(read_item(it, images), mode, size))
        ys.append(float(it.is_fake))
    return np.stack(xs), np.array(ys, np.float32)


# ---------------------------------------------------------------- ตัววัดผล


def roc_auc(y: np.ndarray, p: np.ndarray) -> float:
    """AUC แบบนับคู่ (ไม่ต้องพึ่ง sklearn): โอกาสที่สลิปปลอมได้คะแนนสูงกว่าสลิปจริง"""
    pos, neg = p[y == 1], p[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    greater = (pos[:, None] > neg[None, :]).sum()
    ties = (pos[:, None] == neg[None, :]).sum()
    return float((greater + 0.5 * ties) / (len(pos) * len(neg)))


def pick_threshold(y: np.ndarray, p: np.ndarray, max_fpr: float) -> float:
    """เลือก threshold ต่ำสุด (จับปลอมได้มากสุด) ที่สลิปจริงโดนเตือนผิด ≤ max_fpr

    เลือกบน split ที่ "ไม่ใช่ test" เท่านั้น แล้วเอาไปใช้กับ test/งานจริงโดยไม่แก้อีก:
      - ELA baseline (ไม่ได้เทรน): เลือกบน train รายงานบน val
      - model: เลือกบน val (train ใช้เทรนไปแล้ว) → ผลบน val จะดีเกินจริงเล็กน้อย ตัวเลขจริงดูที่ test
    หมายเหตุ: สลิปจริงใน val น้อย (17 ใบ + resave 17) → 3% ของ 34 ≈ 1 ใบ ตัวเลข FPR จึงหยาบ ต้องรายงาน Wilson CI
    """
    real = np.sort(p[y == 0])
    if len(real) == 0:
        return 0.5
    allowed = int(np.floor(max_fpr * len(real)))      # จำนวนสลิปจริงที่ยอมให้เตือนผิดได้
    # threshold ต้องสูงกว่าคะแนนสลิปจริงอันดับที่ (allowed+1) จากบน
    t = real[len(real) - allowed - 1]
    return float(np.nextafter(t, np.inf))


def metrics_at(y: np.ndarray, p: np.ndarray, threshold: float) -> dict:
    """ผลที่ threshold หนึ่งๆ: positive = สลิปปลอม"""
    pred = p >= threshold
    tp = int(((pred == 1) & (y == 1)).sum())
    fp = int(((pred == 1) & (y == 0)).sum())
    fn = int(((pred == 0) & (y == 1)).sum())
    tn = int(((pred == 0) & (y == 0)).sum())
    n_real, n_fake = tn + fp, tp + fn
    return {
        "threshold": threshold,
        "n_real": n_real, "n_fake": n_fake,
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "fpr": fp / n_real if n_real else float("nan"),        # สลิปจริงโดนเตือนผิด
        "fpr_ci95": wilson(fp, n_real),
        "recall": tp / n_fake if n_fake else float("nan"),     # จับสลิปปลอมได้
        "recall_ci95": wilson(tp, n_fake),
        "error": (fp + fn) / len(y) if len(y) else float("nan"),  # ผิดรวม (เป้าทีม ≤ 3%)
        "auc": roc_auc(y, p),
    }


def resave_fpr(items: list[Item], p: np.ndarray, threshold: float) -> dict:
    """FPR แยกเฉพาะสลิปจริงที่บันทึกซ้ำ — ถ้าสูงกว่าสลิปจริงเดิมมาก = model จับ "การบันทึกซ้ำ" ไม่ใช่การตัดต่อ"""
    mask = np.array([i.is_resaved for i in items], bool)
    orig = np.array([(not i.is_fake) and not i.is_resaved for i in items], bool)
    out = {}
    for name, m in (("real_original", orig), ("real_resaved", mask)):
        n = int(m.sum())
        fp = int((p[m] >= threshold).sum()) if n else 0
        out[name] = {"n": n, "fp": fp, "fpr": fp / n if n else float("nan"), "fpr_ci95": wilson(fp, n)}
    return out


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """ช่วงความเชื่อมั่น 95% ของสัดส่วน k/n (แบบเดียวกับ eval_vision.py ของบีม)"""
    if n == 0:
        return (float("nan"), float("nan"))
    ph = k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * np.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return (float(max(0.0, c - h)), float(min(1.0, c + h)))


def pct(k: int, n: int) -> str:
    """k/n = x% [CI95 ต่ำ–สูง] (Wilson) ไว้ใส่ตารางรายงาน"""
    if n == 0:
        return "–"
    lo, hi = wilson(k, n)
    return f"{k}/{n} = {100 * k / n:.0f}% [{100 * lo:.0f}–{100 * hi:.0f}]"


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
