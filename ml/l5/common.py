"""ของที่ใช้ร่วมกันใน ml/l5: อ่าน config, อ่าน labels, ชุดข้อมูล, ตัววัดผล, เลือก threshold

ทุกสคริปต์ใน ml/l5 import จากไฟล์นี้ เพื่อให้ "ข้อมูลเข้า" และ "วิธีวัด" เหมือนกันทุกที่
ELA ใช้ฟังก์ชันจาก backend (app.vision.tamper.ela_image) ตัวเดียวกับตอนใช้งานจริง
→ ตอนเทรนกับตอนรันจริงเตรียมรูปเหมือนกันแน่นอน
"""

from __future__ import annotations

import csv
import json
import random
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]          # รากของ repo
sys.path.insert(0, str(ROOT / "backend"))            # ให้ import app.* ได้

from app.vision.tamper import ela_image  # noqa: E402

INPUT_MODES = ("rgb", "ela")
IMAGENET_MEAN = [0.485, 0.456, 0.406]
IMAGENET_STD = [0.229, 0.224, 0.225]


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


def load_items(labels: Path, split: str | tuple[str, ...]) -> list[Item]:
    """อ่าน labels_all.csv เลือกเฉพาะ split ที่ต้องการ"""
    splits = (split,) if isinstance(split, str) else split
    with open(labels, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    items = [Item(r["file"].strip(), r["bank"].strip(), r["split"].strip(), r["is_fake"].strip() == "1",
                  r.get("fake_type", "").strip()) for r in rows]
    missing = [i.file for i in items if i.split not in ("train", "val", "test")]
    if missing:
        raise SystemExit(f"labels มีแถวที่ยังไม่มี split {len(missing)} แถว (รัน backend/scripts/split_dataset.py ก่อน)")
    return [i for i in items if i.split in splits]


def require_both_classes(items: list[Item], split: str) -> None:
    n_fake = sum(i.is_fake for i in items)
    if n_fake == 0 or n_fake == len(items):
        raise SystemExit(f"split {split} ต้องมีทั้งสลิปจริงและสลิปปลอม (ตอนนี้ปลอม {n_fake}/{len(items)}) "
                         "→ รอสลิปปลอมที่ทำตาม real_split_for_praew.csv ก่อน")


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
        img = cv2.imread(str(images / it.file), cv2.IMREAD_COLOR)
        if img is None:
            raise SystemExit(f"เปิดรูปไม่ได้: {images / it.file}")
        xs.append(prepare(img, mode, size))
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

    ใช้กับ val เท่านั้น แล้วเอา threshold นี้ไปใช้กับ test/งานจริงโดยไม่แก้อีก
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
        "recall": tp / n_fake if n_fake else float("nan"),     # จับสลิปปลอมได้
        "error": (fp + fn) / len(y) if len(y) else float("nan"),  # ผิดรวม (เป้าทีม ≤ 3%)
        "auc": roc_auc(y, p),
    }


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """ช่วงความเชื่อมั่น 95% ของสัดส่วน k/n (แบบเดียวกับ eval_vision.py ของบีม)"""
    if n == 0:
        return (float("nan"), float("nan"))
    ph = k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * np.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
