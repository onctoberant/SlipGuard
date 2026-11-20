"""จูน ELA_THRESHOLD ของ baseline (ไม่ต้องเทรน) — ใช้ train เลือก threshold, รายงานผลบน val

วิธีรัน (จากโฟลเดอร์ ml/l5/):
    python ela_baseline.py --config config.yaml

ขั้นตอน:
    1. คำนวณ ela_score() ของทุกรูปใน train และ val (ฟังก์ชันเดียวกับ backend)
       + สลิปจริงบันทึกซ้ำ (resave_real_quality ใน config) เป็นตัวควบคุม
    2. เลือก threshold บน train ให้สลิปจริงโดนเตือนผิด ≤ max_fpr
    3. ใช้ threshold นั้นกับ val → ตัวเลขที่รายงานได้ (train ใช้เลือกค่าแล้ว ตัวเลขจะดีเกินจริง)
    4. แนะนำค่า ELA_THRESHOLD ให้ไปแก้ใน backend/app/vision/tamper.py

ไม่แตะ test
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from common import load_config, load_items, metrics_at, pct, pick_threshold, read_item, resave_fpr, write_json

from app.vision.tamper import ELA_THRESHOLD, ela_score  # noqa: E402


def scores(items, images: Path) -> tuple[np.ndarray, np.ndarray]:
    ys, ps = [], []
    for it in items:
        s = ela_score(read_item(it, images))
        ys.append(float(it.is_fake))
        ps.append(0.0 if s is None else s)  # None = ข้อมูลไม่พอ → check_tamper ข้าม (risk 0)
    return np.array(ys, np.float32), np.array(ps, np.float32)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=Path("config.yaml"))
    a = ap.parse_args()
    cfg = load_config(a.config)
    labels, images = Path(cfg["data"]["labels"]), Path(cfg["data"]["images"])
    q = cfg.get("resave_real_quality")

    it_tr, it_va = load_items(labels, "train", q), load_items(labels, "val", q)
    y_tr, p_tr = scores(it_tr, images)
    y_va, p_va = scores(it_va, images)
    t = pick_threshold(y_tr, p_tr, cfg["max_fpr"])          # เลือกบน train เท่านั้น
    m_tr, m_va = metrics_at(y_tr, p_tr, t), metrics_at(y_va, p_va, t)
    m_now = metrics_at(y_va, p_va, ELA_THRESHOLD)
    rs_tr, rs_va = resave_fpr(it_tr, p_tr, t), resave_fpr(it_va, p_va, t)

    print(f"ela_score สลิปจริง (train): median {np.median(p_tr[y_tr == 0]):.2f} · p97 {np.percentile(p_tr[y_tr == 0], 97):.2f}")
    if (y_tr == 1).any():
        print(f"ela_score สลิปปลอม (train): median {np.median(p_tr[y_tr == 1]):.2f}")
    print(f"threshold ที่เลือกจาก train (FP ≤ {cfg['max_fpr']:.0%}): {t:.2f} · resave q{q}")
    print("  (ในวงเล็บ = Wilson 95% CI)")
    for name, m in (("train", m_tr), ("val", m_va), (f"val @ ค่าปัจจุบัน {ELA_THRESHOLD}", m_now)):
        print(f"  {name:<24} FPR {pct(m['fp'], m['n_real'])} · recall {pct(m['tp'], m['n_fake'])} · error {m['error']:.3f}")
    for name, rs in (("train", rs_tr), ("val", rs_va)):
        o, r = rs["real_original"], rs["real_resaved"]
        print(f"  {name:<5} สลิปจริงเดิม FP {pct(o['fp'], o['n'])} · สลิปจริงบันทึกซ้ำ q{q} FP {pct(r['fp'], r['n'])}")
    print(f"\nแนะนำ: ELA_THRESHOLD = {t:.1f} ใน backend/app/vision/tamper.py (ถ้า FPR บน val ≤ {cfg['max_fpr']:.0%})")
    write_json(Path(cfg["out_dir"]) / "ela_baseline.json",
               {"threshold": t, "threshold_from": "train", "resave_real_quality": q,
                "train": m_tr, "val": m_va, "val_at_current_threshold": m_now,
                "train_resave": rs_tr, "val_resave": rs_va})


if __name__ == "__main__":
    main()
