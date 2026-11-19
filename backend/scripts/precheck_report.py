"""รัน L1 precheck() กับรูปสลิปจริง แล้วสรุปผลเป็น markdown (ส่งให้บีมใช้จูน threshold)

วิธีรัน (จากโฟลเดอร์ backend/):

    # สลิปจริงชุด 20 ใบแรก (Sprint 1 = train ทั้งหมด จูนได้)
    python scripts/precheck_report.py --images <โฟลเดอร์รูป> --labels <labels_all.csv> \
        --split train --only real_{01..20} --out <ไฟล์ผล.md>

    # หรือไม่ใช้ labels: รันทุกรูปที่ชื่อขึ้นต้นด้วย real_ ในโฟลเดอร์
    python scripts/precheck_report.py --images <โฟลเดอร์รูป> --glob "real_*.JPG"

    ใน docker:  docker compose run --rm -v "<โฟลเดอร์สลิป>:/data" api \
                    python scripts/precheck_report.py --images /data/images --glob "real_*.JPG"

ผลลัพธ์มีแค่ชื่อไฟล์ + ค่าที่วัดได้ ไม่มีเลขอ้างอิง/ยอดเงิน แต่ชื่อไฟล์ผูกกับ labels จริง → เก็บใน Drive ไม่ commit

------------------------------------------------------------------------
blur_score (variance ของ Laplacian) อธิบายแบบง่าย
------------------------------------------------------------------------
1. แปลงรูปเป็นขาวดำ
2. Laplacian = ฟิลเตอร์ที่ "ตอบสนองเฉพาะตรงที่สีเปลี่ยนฉับพลัน" เช่นขอบตัวหนังสือ
   - ตรงพื้นเรียบ (สีเท่ากันรอบๆ) ได้ค่า ≈ 0
   - ตรงขอบคม (ดำติดขาว) ได้ค่าบวก/ลบสูงมาก
3. variance = วัดว่าค่าพวกนั้น "กระจาย" แค่ไหน
   - รูปคม: มีทั้ง 0 (พื้น) และค่าสูงมาก (ขอบ) ปนกัน → กระจายมาก → variance สูง
   - รูปเบลอ: ขอบถูกเกลี่ยจนค่อยๆ ไล่สี Laplacian ได้ค่าเล็กๆ ทั้งรูป → variance ต่ำ
4. precheck ถือว่า "เบลอ" ถ้า blur_score < BLUR_THRESHOLD (ตอนนี้ 100)

ข้อควรระวัง: ค่านี้ขึ้นกับขนาดรูป รูปเดียวกันที่ถูกขยายจะดูเบลอลง (ขอบกว้างขึ้น)
และขึ้นกับ "ปริมาณตัวหนังสือ" ในรูป สลิปที่พื้นที่ว่างเยอะได้ค่าต่ำกว่า
ดังนั้นต้องดูการกระจายของค่าบนสลิปจริงก่อนตั้ง threshold (ตารางด้านล่างมีให้)
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ให้ import app.* ได้

from app.vision.precheck import (  # noqa: E402
    BLUR_THRESHOLD,
    MIN_SIDE_PX,
    blur_score,
    load_image,
    precheck,
)

# จับคู่ข้อความ reason ของ precheck() กับชื่อเช็ก (precheck หยุดที่ข้อแรกที่ไม่ผ่าน)
CHECK_OF_REASON = [
    ("เปิดรูปไม่ได้", "1 เปิดรูปไม่ได้"),
    ("เล็กเกินไป", "2 รูปเล็กเกินไป"),
    ("แนวนอน", "3 แนวนอน"),
    ("เบลอ", "4 เบลอ"),
]


def which_check(reason: str) -> str:
    for key, name in CHECK_OF_REASON:
        if key in reason:
            return name
    return "อื่นๆ"


def pick_files(args: argparse.Namespace) -> list[Path]:
    if args.labels:
        with open(args.labels, newline="", encoding="utf-8-sig") as f:
            rows = [r for r in csv.DictReader(f) if r["is_fake"].strip() == "0"]
        if args.split:
            rows = [r for r in rows if r["split"].strip() == args.split]
        names = [r["file"].strip() for r in rows]
    else:
        names = sorted(p.name for p in args.images.glob(args.glob))
    if args.only:
        names = [n for n in names if Path(n).stem in set(args.only)]
    return [args.images / n for n in names]


def measure(path: Path) -> dict:
    """รัน precheck() จริง + วัดค่าทุกข้อแยกกัน (precheck หยุดที่ข้อแรก แต่รายงานอยากเห็นทุกค่า)"""
    data = path.read_bytes() if path.exists() else b""
    result = precheck(data)
    img = load_image(data) if data else None
    row = {"file": path.name, "passed": result.passed, "risk": result.risk,
           "check": "" if result.passed else which_check(result.reason), "reason": result.reason,
           "width": "", "height": "", "blur": None}
    if img is not None:
        h, w = img.shape[:2]
        row.update(width=w, height=h, blur=blur_score(img))
    return row


def to_markdown(rows: list[dict]) -> str:
    n = len(rows)
    warned = [r for r in rows if not r["passed"]]
    blurs = [r["blur"] for r in rows if r["blur"] is not None]
    out = [
        "# ผล L1 precheck() กับสลิปจริง",
        "",
        f"- รูปทั้งหมด **{n}** ใบ · ผ่าน **{n - len(warned)}** · โดน ⚠️ **{len(warned)}** ใบ",
        f"- threshold ตอนนี้: ด้านสั้น ≥ {MIN_SIDE_PX}px, blur_score ≥ {BLUR_THRESHOLD:.0f}",
    ]
    if blurs:
        out.append(f"- blur_score: min {min(blurs):.0f} · median {statistics.median(blurs):.0f} · max {max(blurs):.0f}")
    out.append("")
    if warned:
        out += ["## โดน ⚠️ เพราะเช็กไหน", "", "| เช็ก | จำนวน |", "|---|---|"]
        for check, c in sorted(Counter(r["check"] for r in warned).items()):
            out.append(f"| {check} | {c} |")
        out.append("")
    out += ["## รายรูป (เรียง blur_score น้อย→มาก)", "",
            "| file | ผล | เช็กที่ไม่ผ่าน | ขนาด (w×h) | blur_score |", "|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (r["blur"] is None, r["blur"] or 0)):
        size = f"{r['width']}×{r['height']}" if r["width"] else "–"
        blur = f"{r['blur']:.0f}" if r["blur"] is not None else "–"
        out.append(f"| {r['file']} | {'✅' if r['passed'] else '⚠️'} | {r['check'] or '–'} | {size} | {blur} |")
    out += ["", "หมายเหตุ: สลิปทุกใบในชุดนี้เป็นสลิปจริง ⚠️ ทุกใบ = L1 เตือนผิด (false alarm) "
                "ถ้าเยอะให้ดูว่าควรลด BLUR_THRESHOLD หรือย่อรูปก่อนวัด (ดู docs/design ส่วน L1)"]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--images", type=Path, required=True, help="โฟลเดอร์รูปสลิป")
    ap.add_argument("--labels", type=Path, help="labels_all.csv (ใช้เลือกเฉพาะสลิปจริง is_fake=0)")
    ap.add_argument("--split", choices=["train", "val"], help="กรอง split (ไม่มี test: ห้ามใช้ test จูน threshold)")
    ap.add_argument("--glob", default="real_*", help="ใช้เมื่อไม่ได้ใส่ --labels")
    ap.add_argument("--only", nargs="*", help="เลือกเฉพาะชื่อไฟล์ (ไม่มีนามสกุล) เช่น real_01 real_02")
    ap.add_argument("--out", type=Path, help="เขียนผลเป็นไฟล์ .md (ไม่ใส่ = พิมพ์ออกจอ)")
    args = ap.parse_args()

    files = pick_files(args)
    if not files:
        raise SystemExit("ไม่เจอรูปที่ตรงเงื่อนไข")
    md = to_markdown([measure(p) for p in files])
    if args.out:
        args.out.write_text(md, encoding="utf-8")
        print(f"เขียนแล้ว: {args.out}")
    else:
        print(md)


if __name__ == "__main__":
    main()
