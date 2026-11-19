"""วัดผล L5 บนชุด test — รันครั้งเดียวตอนจบ (ตัวเลขที่ใส่รายงาน)

วิธีรัน (จากโฟลเดอร์ ml/l5/):
    python evaluate_test.py --config config.yaml --model runs/l5_tamper.onnx --final

กติกา (กัน leakage):
    - ต้องใส่ --final ถึงจะรัน และรันได้ครั้งเดียว: สร้างไฟล์ล็อก <out_dir>/TEST_DONE.json
      รันซ้ำจะไม่ยอม (ถ้าจำเป็นจริงๆ ใส่ --rerun-reason "..." เหตุผลจะถูกบันทึกในรายงาน)
    - ห้ามเอาผลนี้กลับไปแก้ threshold / เลือก model ใหม่ ถ้าแก้ = test ไม่เป็นข้อมูลที่ไม่เคยเห็นอีกต่อไป

วัดผ่าน OnnxTamperModel + check_tamper() ของ backend ตัวเดียวกับงานจริง (ไม่ใช่ PyTorch)
→ เวลาที่วัดได้ = เวลาจริงของ L5 บน CPU (รวมเตรียมรูป/ELA)

ผลลัพธ์ (มีชื่อไฟล์ของข้อมูลจริง → เก็บใน Drive):
    test_report.md   ตารางผลรวม + แยกธนาคาร + แยกวิธีปลอม + เวลา + ขนาด model + เทียบ ELA baseline
    test_errors.csv  รายรูปที่ผิด ไว้ทำ error analysis
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import statistics
import time
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from common import load_config, load_items, metrics_at, wilson, write_json

from app.vision.tamper import ELA_THRESHOLD, MAX_RISK, OnnxTamperModel, check_tamper, ela_score  # noqa: E402


def pct(k: int, n: int) -> str:
    if n == 0:
        return "–"
    lo, hi = wilson(k, n)
    return f"{k}/{n} = {100 * k / n:.0f}% [{100 * lo:.0f}–{100 * hi:.0f}]"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=Path("config.yaml"))
    ap.add_argument("--model", type=Path, required=True)
    ap.add_argument("--final", action="store_true", help="ยืนยันว่าเป็นการวัดครั้งสุดท้าย")
    ap.add_argument("--rerun-reason", default="", help="เหตุผลถ้าต้องรันซ้ำ (บันทึกในรายงาน)")
    a = ap.parse_args()

    cfg = load_config(a.config)
    out = Path(cfg["out_dir"])
    lock = out / "TEST_DONE.json"
    if not a.final:
        raise SystemExit("ต้องใส่ --final: test ใช้วัดผลครั้งเดียวตอนจบเท่านั้น (ระหว่างพัฒนาใช้ val)")
    if lock.exists() and not a.rerun_reason:
        raise SystemExit(f"เคยรัน test ไปแล้ว ({lock}) ถ้าจำเป็นต้องรันซ้ำให้ใส่ --rerun-reason \"...\"")

    items = load_items(Path(cfg["data"]["labels"]), "test")
    images = Path(cfg["data"]["images"])
    model = OnnxTamperModel(a.model)

    # ---- รันทีละรูปผ่านเส้นทางเดียวกับงานจริง
    rows = []
    for it in items:
        data = (images / it.file).read_bytes()
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        t0 = time.perf_counter()
        result = check_tamper(data, model=model)
        ms = 1000 * (time.perf_counter() - t0)
        rows.append({"item": it, "prob": model.predict(img), "flag": not result.passed, "risk": result.risk,
                     "ms": ms, "ela": ela_score(img)})

    y = np.array([r["item"].is_fake for r in rows], np.float32)
    p = np.array([r["prob"] for r in rows], np.float32)
    m = metrics_at(y, p, model.threshold)
    assert all(r["risk"] <= MAX_RISK for r in rows)

    # ---- ELA baseline บนชุดเดียวกัน (ไว้เทียบว่า model ช่วยจริงไหม)
    ela = np.array([r["ela"] if r["ela"] is not None else 0.0 for r in rows], np.float32)
    m_ela = metrics_at(y, ela, ELA_THRESHOLD)

    # ---- รายงาน
    times = [r["ms"] for r in rows]
    size_mb = a.model.stat().st_size / 1e6
    n_real, n_fake = m["n_real"], m["n_fake"]
    md = [
        "# ผล L5 บนชุด test (วัดครั้งเดียว)", "",
        f"- วันที่ {dt.date.today().isoformat()} · model `{a.model.name}` ({size_mb:.2f} MB) · input {model.input_mode} "
        f"{model.height}×{model.width} · threshold {model.threshold:.4f} (เลือกบน val)",
        f"- สลิปจริง {n_real} · สลิปปลอม {n_fake} · ช่วงในวงเล็บ = ความเชื่อมั่น 95% (Wilson)",
    ]
    if a.rerun_reason:
        md.append(f"- ⚠️ **รันซ้ำ** เหตุผล: {a.rerun_reason}")
    md += ["", "| ตัววัด | model | ELA baseline |", "|---|---|---|",
           f"| จับสลิปปลอมได้ (recall) | {pct(m['tp'], n_fake)} | {pct(m_ela['tp'], n_fake)} |",
           f"| สลิปจริงโดนเตือนผิด (FPR) | {pct(m['fp'], n_real)} | {pct(m_ela['fp'], n_real)} |",
           f"| ผิดรวม | {pct(m['fp'] + m['fn'], len(rows))} | {pct(m_ela['fp'] + m_ela['fn'], len(rows))} |",
           f"| AUC | {m['auc']:.3f} | {m_ela['auc']:.3f} |", ""]

    md += ["## แยกธนาคาร (สลิปจริงโดนเตือน / จับปลอมได้)", "", "| ธนาคาร | เตือนผิด | จับได้ |", "|---|---|---|"]
    by_bank = defaultdict(list)
    for r in rows:
        by_bank[r["item"].bank].append(r)
    for bank, rs in sorted(by_bank.items()):
        real = [r for r in rs if not r["item"].is_fake]
        fake = [r for r in rs if r["item"].is_fake]
        md.append(f"| {bank} | {pct(sum(r['flag'] for r in real), len(real))} | {pct(sum(r['flag'] for r in fake), len(fake))} |")

    md += ["", "## แยกวิธีปลอม", "", "| fake_type | จับได้ |", "|---|---|"]
    by_type = defaultdict(list)
    for r in rows:
        if r["item"].is_fake:
            by_type[r["item"].fake_type or "?"].append(r)
    for ft, rs in sorted(by_type.items()):
        md.append(f"| {ft} | {pct(sum(r['flag'] for r in rs), len(rs))} |")

    md += ["", "## เวลา L5 ต่อรูป (CPU, รวมเปิดรูป + ELA + model)", "",
           f"p50 {statistics.median(times):.0f} ms · p95 {np.percentile(times, 95):.0f} ms · max {max(times):.0f} ms", "",
           f"risk สูงสุดที่ให้: {max(r['risk'] for r in rows)} (จำกัดที่ {MAX_RISK})"]
    (out / "test_report.md").write_text("\n".join(md), encoding="utf-8")

    errors = [r for r in rows if r["flag"] != r["item"].is_fake]
    with open(out / "test_errors.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "bank", "is_fake", "fake_type", "prob", "ela_score", "error_kind"])
        for r in sorted(errors, key=lambda r: -r["prob"]):
            it = r["item"]
            kind = "FP: สลิปจริงโดนเตือน" if not it.is_fake else "FN: ปลอมหลุด"
            w.writerow([it.file, it.bank, int(it.is_fake), it.fake_type, f"{r['prob']:.4f}",
                        "" if r["ela"] is None else f"{r['ela']:.2f}", kind])

    write_json(lock, {"date": dt.datetime.now().isoformat(timespec="seconds"), "model": str(a.model),
                      "metrics": m, "rerun_reason": a.rerun_reason})
    print("\n".join(md))
    print(f"\nเขียนแล้ว: {out / 'test_report.md'}, {out / 'test_errors.csv'} (ล็อก: {lock})")


if __name__ == "__main__":
    main()
