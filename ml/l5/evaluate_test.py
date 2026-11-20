"""วัดผล L5 บนชุด test — รันครั้งเดียวตอนจบ (ตัวเลขที่ใส่รายงาน)

วิธีรัน (จากโฟลเดอร์ ml/l5/):
    python evaluate_test.py --config config.yaml --model runs/l5_tamper.onnx --final

กติกา (กัน leakage):
    - ต้องใส่ --final ถึงจะรัน และรันได้ครั้งเดียว: สร้างไฟล์ล็อก <out_dir>/TEST_DONE.json
      รันซ้ำจะไม่ยอม (ถ้าจำเป็นจริงๆ ใส่ --rerun-reason "..." เหตุผลจะถูกบันทึกในรายงาน)
    - ห้ามเอาผลนี้กลับไปแก้ threshold / เลือก model ใหม่ ถ้าแก้ = test ไม่เป็นข้อมูลที่ไม่เคยเห็นอีกต่อไป

วัดผ่าน OnnxTamperModel + check_tamper() ของ backend ตัวเดียวกับงานจริง (ไม่ใช่ PyTorch)
→ เวลาที่วัดได้ = เวลาจริงของ L5 บน CPU (รวมเตรียมรูป/ELA)

สลิปจริงบันทึกซ้ำ (resave_real_quality ใน config) ถูกเพิ่มเป็นตัวควบคุมเหมือน train/val:
    - ตารางหลัก = test เดิมเท่านั้น (ไม่รวมตัวควบคุม) → ตัวเลขที่ใส่รายงาน
    - ตารางแยก = FPR สลิปจริงเดิม vs สลิปจริงบันทึกซ้ำ (Wilson 95% CI) ไว้ดูว่า model จับ "การบันทึกซ้ำ" หรือไม่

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

import numpy as np

from common import decode, item_bytes, load_config, load_items, metrics_at, pct, resave_fpr, write_json

from app.vision.tamper import ELA_THRESHOLD, MAX_RISK, OnnxTamperModel, check_tamper, ela_score  # noqa: E402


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
    out.mkdir(parents=True, exist_ok=True)
    if not a.final:
        raise SystemExit("ต้องใส่ --final: test ใช้วัดผลครั้งเดียวตอนจบเท่านั้น (ระหว่างพัฒนาใช้ val)")
    if lock.exists() and not a.rerun_reason:
        raise SystemExit(f"เคยรัน test ไปแล้ว ({lock}) ถ้าจำเป็นต้องรันซ้ำให้ใส่ --rerun-reason \"...\"")

    q = cfg.get("resave_real_quality")
    all_items = load_items(Path(cfg["data"]["labels"]), "test", q)
    images = Path(cfg["data"]["images"])
    model = OnnxTamperModel(a.model)

    # ---- รันทีละรูปผ่านเส้นทางเดียวกับงานจริง
    # (หารูปในโฟลเดอร์ย่อย Real/ Fake/ Fake_gen/ เอง · ตัวควบคุม = bytes ที่บันทึก JPEG ซ้ำแล้ว)
    all_rows = []
    for it in all_items:
        data = item_bytes(it, images)
        img = decode(data)
        if img is None:
            raise SystemExit(f"เปิดรูปไม่ได้: {it.name}")
        t0 = time.perf_counter()
        result = check_tamper(data, model=model)
        ms = 1000 * (time.perf_counter() - t0)
        all_rows.append({"item": it, "prob": model.predict(img), "flag": not result.passed, "risk": result.risk,
                     "ms": ms, "ela": ela_score(img)})

    assert all(r["risk"] <= MAX_RISK for r in all_rows)
    rows = [r for r in all_rows if not r["item"].is_resaved]   # test เดิม (ตัวเลขหลัก)

    def scores(rs: list[dict]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        y = np.array([r["item"].is_fake for r in rs], np.float32)
        p = np.array([r["prob"] for r in rs], np.float32)
        e = np.array([r["ela"] if r["ela"] is not None else 0.0 for r in rs], np.float32)
        return y, p, e

    y, p, ela = scores(rows)
    m = metrics_at(y, p, model.threshold)
    # ---- ELA baseline บนชุดเดียวกัน (ไว้เทียบว่า model ช่วยจริงไหม)
    m_ela = metrics_at(y, ela, ELA_THRESHOLD)

    # ---- ตัวควบคุม: สลิปจริงเดิม vs สลิปจริงบันทึกซ้ำ
    all_list = [r["item"] for r in all_rows]
    _, p_all, ela_all = scores(all_rows)
    rs_model = resave_fpr(all_list, p_all, model.threshold)
    rs_ela = resave_fpr(all_list, ela_all, ELA_THRESHOLD)

    # ---- รายงาน
    times = [r["ms"] for r in rows]
    size_mb = a.model.stat().st_size / 1e6
    n_real, n_fake = m["n_real"], m["n_fake"]
    md = [
        "# ผล L5 บนชุด test (วัดครั้งเดียว)", "",
        f"- วันที่ {dt.date.today().isoformat()} · model `{a.model.name}` ({size_mb:.2f} MB) · input {model.input_mode} "
        f"{model.height}×{model.width} · threshold {model.threshold:.4f} (เลือกบน val)",
        f"- สลิปจริง {n_real} · สลิปปลอม {n_fake} · ช่วงในวงเล็บ = ความเชื่อมั่น 95% (Wilson)",
        f"- ตัวควบคุมสลิปจริงบันทึกซ้ำ: {'q' + str(q) if q else 'ปิด'} (ไม่นับรวมในตารางหลัก)",
    ]
    if a.rerun_reason:
        md.append(f"- ⚠️ **รันซ้ำ** เหตุผล: {a.rerun_reason}")
    md += ["", "| ตัววัด | model | ELA baseline |", "|---|---|---|",
           f"| จับสลิปปลอมได้ (recall) | {pct(m['tp'], n_fake)} | {pct(m_ela['tp'], n_fake)} |",
           f"| สลิปจริงโดนเตือนผิด (FPR) | {pct(m['fp'], n_real)} | {pct(m_ela['fp'], n_real)} |",
           f"| ผิดรวม | {pct(m['fp'] + m['fn'], len(rows))} | {pct(m_ela['fp'] + m_ela['fn'], len(rows))} |",
           f"| AUC | {m['auc']:.3f} | {m_ela['auc']:.3f} |", ""]

    if q:
        o, r_ = rs_model["real_original"], rs_model["real_resaved"]
        eo, er = rs_ela["real_original"], rs_ela["real_resaved"]
        md += [f"## ตัวควบคุม: สลิปจริงเดิม vs บันทึก JPEG ซ้ำ q{q} (เตือนผิด)", "",
               "| สลิปจริง | model | ELA baseline |", "|---|---|---|",
               f"| เดิม | {pct(o['fp'], o['n'])} | {pct(eo['fp'], eo['n'])} |",
               f"| บันทึกซ้ำ q{q} | {pct(r_['fp'], r_['n'])} | {pct(er['fp'], er['n'])} |", "",
               "ถ้าแถวบันทึกซ้ำสูงกว่าแถวเดิมชัดเจน (CI ไม่ทับกัน) = model จับ \"การบันทึกซ้ำ\" ไม่ใช่การตัดต่อ", ""]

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

    errors = [r for r in all_rows if r["flag"] != r["item"].is_fake]
    with open(out / "test_errors.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "resave_quality", "bank", "is_fake", "fake_type", "prob", "ela_score", "error_kind"])
        for r in sorted(errors, key=lambda r: -r["prob"]):
            it = r["item"]
            kind = "FP: สลิปจริงโดนเตือน" if not it.is_fake else "FN: ปลอมหลุด"
            w.writerow([it.file, it.resave_quality or "", it.bank, int(it.is_fake), it.fake_type, f"{r['prob']:.4f}",
                        "" if r["ela"] is None else f"{r['ela']:.2f}", kind])

    write_json(lock, {"date": dt.datetime.now().isoformat(timespec="seconds"), "model": str(a.model),
                      "resave_real_quality": q, "metrics": m, "metrics_ela": m_ela,
                      "test_resave": rs_model, "test_resave_ela": rs_ela, "rerun_reason": a.rerun_reason})
    print("\n".join(md))
    print(f"\nเขียนแล้ว: {out / 'test_report.md'}, {out / 'test_errors.csv'} (ล็อก: {lock})")


if __name__ == "__main__":
    main()
