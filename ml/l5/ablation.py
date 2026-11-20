"""Ablation: เทียบ input แบบ RGB กับ ELA บน val (ทุก input × 3 seeds) แล้วสรุปเป็นตาราง

วิธีรัน (จากโฟลเดอร์ ml/l5/):
    python ablation.py --config config.yaml

ทำไมต้องหลาย seed: ข้อมูลน้อย ผลของการเทรนครั้งเดียวแกว่งได้มาก (ขึ้นกับการสุ่มลำดับ/น้ำหนักเริ่มต้น)
ถ้า RGB กับ ELA ต่างกันน้อยกว่าความแกว่งระหว่าง seed = ยังสรุปไม่ได้ว่าแบบไหนดีกว่า

ผลลัพธ์: <out_dir>/ablation.md + ablation.json (ทุกตัวเลขมาจาก val เท่านั้น)
    + FPR แยกสลิปจริงเดิม / สลิปจริงบันทึกซ้ำ (resave_real_quality) พร้อม Wilson 95% CI ทุกรอบ
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from common import load_config, pct, write_json

COLUMNS = [("auc", "AUC"), ("recall", "จับปลอมได้ (FP≤3%)"), ("fpr", "สลิปจริงโดนเตือน"), ("error", "ผิดรวม")]


def mean_std(values: list[float]) -> str:
    v = np.array(values, dtype=float)
    return f"{v.mean():.3f} ± {v.std(ddof=1) if len(v) > 1 else 0:.3f}"


def resave_cell(r: dict, key: str) -> str:
    v = (r.get("val_resave") or {}).get(key) or {}
    return pct(v.get("fp", 0), v.get("n", 0))


def summarize(results: list[dict], max_fpr: float, resave_q: int | None = None) -> tuple[str, str]:
    modes = sorted({r["input_mode"] for r in results})
    lines = ["# Ablation L5: input RGB vs ELA (val)", "",
             f"threshold ของแต่ละรอบเลือกบน val ให้สลิปจริงโดนเตือนผิด ≤ {max_fpr:.0%} · ค่า = mean ± std ข้าม seed",
             f"สลิปจริงบันทึกซ้ำ (ตัวควบคุม, label จริง): {'q' + str(resave_q) if resave_q else 'ปิด'} "
             "· รวมอยู่ใน FPR/ผิดรวม ด้านล่าง", "",
             "| input | n seeds | " + " | ".join(name for _, name in COLUMNS) + " |",
             "|---|---|" + "---|" * len(COLUMNS)]
    score = {}
    for mode in modes:
        rs = [r for r in results if r["input_mode"] == mode]
        cells = [mean_std([r["val"][k] for r in rs]) for k, _ in COLUMNS]
        lines.append(f"| {mode} | {len(rs)} | " + " | ".join(cells) + " |")
        score[mode] = (np.mean([r["val"]["recall"] for r in rs]), np.mean([r["val"]["auc"] for r in rs]))

    lines += ["", "## รายรอบ", "", "| input | seed | best epoch | " + " | ".join(n for _, n in COLUMNS)
              + " | เตือนผิด: สลิปจริงเดิม | เตือนผิด: บันทึกซ้ำ |",
              "|---|---|---|" + "---|" * (len(COLUMNS) + 2)]
    for r in sorted(results, key=lambda r: (r["input_mode"], r["seed"])):
        cells = [f"{r['val'][k]:.3f}" for k, _ in COLUMNS]
        cells += [resave_cell(r, "real_original"), resave_cell(r, "real_resaved")]
        lines.append(f"| {r['input_mode']} | {r['seed']} | {r['best_epoch']} | " + " | ".join(cells) + " |")
    lines += ["", "ช่วงในวงเล็บ = Wilson 95% CI · ถ้า 'บันทึกซ้ำ' สูงกว่า 'เดิม' ชัดเจน = model จับการบันทึกซ้ำ ไม่ใช่การตัดต่อ"]

    winner = max(score, key=score.get)
    best_runs = [r for r in results if r["input_mode"] == winner]
    best_run = max(best_runs, key=lambda r: (r["val"]["recall"], r["val"]["auc"]))
    goal = all(r["goal_val_error_le_3pct"] for r in best_runs)

    # ต่างกันน้อยกว่าความแกว่งระหว่าง seed (std) = ยังบอกไม่ได้ว่าแบบไหนดีกว่า
    recalls = {m: [r["val"]["recall"] for r in results if r["input_mode"] == m] for m in modes}
    spread = max(np.std(v, ddof=1) if len(v) > 1 else 0.0 for v in recalls.values())
    gap = max(score[m][0] for m in modes) - min(score[m][0] for m in modes)
    verdict = f"**{winner}**" if gap > spread and gap > 0 else f"ยังสรุปไม่ได้ (ต่างกัน {gap:.3f} ≤ std {spread:.3f})"
    lines += ["", "## สรุป", "",
              f"- input ที่ดีกว่าบน val (recall เฉลี่ยที่ FP ≤ {max_fpr:.0%}): {verdict}",
              f"- รอบที่ใช้ export: `{winner}_seed{best_run['seed']}` (เลือกจาก val เท่านั้น)",
              f"- เป้า 'ผิดรวมบน val ≤ 3%' ทุก seed: **{'ผ่าน' if goal else 'ยังไม่ผ่าน'}**"
              + ("" if goal else " → คง MAX_RISK = 40 (⚠️) ใน backend/app/vision/tamper.py"),
              "- ถ้าค่าเฉลี่ยของสองแบบห่างกันน้อยกว่า std ให้เขียนว่า 'ยังสรุปไม่ได้' ไม่ใช่ว่าแบบไหนชนะ"]
    return "\n".join(lines), f"{winner}_seed{best_run['seed']}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=Path("config.yaml"))
    a = ap.parse_args()
    cfg = load_config(a.config)
    out = Path(cfg["out_dir"])
    from train import train_one  # import ตอนใช้ (summarize ใช้ได้โดยไม่ต้องมี torch)

    results = [train_one(cfg, mode, seed) for mode in cfg["inputs"] for seed in cfg["seeds"]]
    md, best = summarize(results, cfg["max_fpr"], cfg.get("resave_real_quality"))
    (out / "ablation.md").write_text(md, encoding="utf-8")
    write_json(out / "ablation.json", {"results": results, "selected_run": best})
    print("\n" + md)
    print(f"\nexport ต่อด้วย: python export_onnx.py --run {out / best}")


if __name__ == "__main__":
    main()
