"""จูน ELA_THRESHOLD ของ baseline (ไม่ต้องเทรน) — ใช้ train เลือก threshold, รายงานผลบน val

วิธีรัน (จากโฟลเดอร์ ml/l5/):
    python ela_baseline.py --config config.yaml

ขั้นตอน:
    1. คำนวณ ela_score() ของทุกรูปใน train และ val (ฟังก์ชันเดียวกับ backend)
    2. เลือก threshold บน train ให้สลิปจริงโดนเตือนผิด ≤ max_fpr
    3. ใช้ threshold นั้นกับ val → ตัวเลขที่รายงานได้ (train ใช้เลือกค่าแล้ว ตัวเลขจะดีเกินจริง)
    4. แนะนำค่า ELA_THRESHOLD ให้ไปแก้ใน backend/app/vision/tamper.py

ไม่แตะ test
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

from common import load_config, load_items, metrics_at, pick_threshold, write_json

from app.vision.tamper import ELA_THRESHOLD, ela_score  # noqa: E402


def scores(items, images: Path) -> tuple[np.ndarray, np.ndarray]:
    ys, ps = [], []
    for it in items:
        s = ela_score(cv2.imread(str(images / it.file), cv2.IMREAD_COLOR))
        ys.append(float(it.is_fake))
        ps.append(0.0 if s is None else s)  # None = ข้อมูลไม่พอ → check_tamper ให้ผ่าน
    return np.array(ys, np.float32), np.array(ps, np.float32)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=Path("config.yaml"))
    a = ap.parse_args()
    cfg = load_config(a.config)
    labels, images = Path(cfg["data"]["labels"]), Path(cfg["data"]["images"])

    y_tr, p_tr = scores(load_items(labels, "train"), images)
    y_va, p_va = scores(load_items(labels, "val"), images)
    t = pick_threshold(y_tr, p_tr, cfg["max_fpr"])
    m_tr, m_va = metrics_at(y_tr, p_tr, t), metrics_at(y_va, p_va, t)
    m_now = metrics_at(y_va, p_va, ELA_THRESHOLD)

    print(f"ela_score สลิปจริง (train): median {np.median(p_tr[y_tr == 0]):.2f} · p97 {np.percentile(p_tr[y_tr == 0], 97):.2f}")
    if (y_tr == 1).any():
        print(f"ela_score สลิปปลอม (train): median {np.median(p_tr[y_tr == 1]):.2f}")
    print(f"threshold ที่เลือกจาก train (FP ≤ {cfg['max_fpr']:.0%}): {t:.2f}")
    for name, m in (("train", m_tr), ("val", m_va), (f"val @ ค่าปัจจุบัน {ELA_THRESHOLD}", m_now)):
        print(f"  {name:<24} FPR {m['fp']}/{m['n_real']} · recall {m['tp']}/{m['n_fake']} · error {m['error']:.3f}")
    print(f"\nแนะนำ: ELA_THRESHOLD = {t:.1f} ใน backend/app/vision/tamper.py (ถ้า FPR บน val ≤ {cfg['max_fpr']:.0%})")
    write_json(Path(cfg["out_dir"]) / "ela_baseline.json", {"threshold": t, "train": m_tr, "val": m_va})


if __name__ == "__main__":
    main()
