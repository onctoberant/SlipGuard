"""ตรวจ labels.csv แล้วแบ่ง split train/val/test (70/15/15) ตามสลิปต้นฉบับ

วิธีรัน (จากโฟลเดอร์ backend/):

    python scripts/split_dataset.py \
        --locked <labels_sprint1.csv> \
        --new    <labels_new_real.csv> \
        --out    <โฟลเดอร์ผลลัพธ์บน Drive>

    --locked  ชุดที่ทีมเคยดู/ใช้จูนกฎมาแล้ว (ชุด 20+20 ของ Sprint 1) → บังคับ split=train ทุกแถว
    --new     สลิปจริงล็อตใหม่ (is_fake=0) → แบ่ง 70/15/15
    ใส่ --locked / --new ซ้ำได้หลายไฟล์

ผลลัพธ์ (มีข้อมูลจริง → เก็บใน Google Drive ทีมเท่านั้น ห้ามขึ้น Git):
    labels_all.csv             ทุกแถว + split, datetime เป็น ค.ศ. "YYYY-MM-DD HH:MM" (eval_vision.py อ่านได้)
    real_split_for_praew.csv   เฉพาะสลิปจริง: file,bank,split
                               (ส่งให้คนทำสลิปปลอม: สลิปปลอมต้องใช้ split เดียวกับ source_file)

หลักการแบ่ง (กัน leakage):
    1. ชุด locked → train ทั้งหมด (เคยใช้จูนกฎแล้ว ถ้าไปอยู่ test ตัวเลขจะดีเกินจริง)
    2. สลิปจริงล็อตใหม่ จัดกลุ่มตาม (bank, trans_ref) → รูปซ้ำของสลิปใบเดียวกันอยู่ split เดียวกัน
    3. แบ่งกลุ่มแยกตามธนาคาร (stratified) ด้วย seed คงที่ → รันซ้ำได้ผลเดิมทุกครั้ง
    4. สลิปปลอมทุกใบใช้ split ของ source_file เสมอ

ถ้าเพิ่มสลิปจริงล็อตใหม่ภายหลัง: อย่ารันแบ่งใหม่ทั้งหมด (split เดิมจะเปลี่ยน)
ให้ใส่ labels_all.csv เดิมเป็น --locked-keep (คง split เดิมของทุกแถว) แล้วใส่ล็อตใหม่เป็น --new
"""

from __future__ import annotations

import argparse
import csv
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

HEADER = ["file", "bank", "trans_ref", "amount", "datetime", "split", "is_fake", "fake_type", "source_file"]
# ตรงกับค่าใน app.vision.qr.BANK_CODES (ไม่ import ตรงๆ เพื่อให้สคริปต์รันได้โดยไม่ต้องมี opencv)
BANKS = {"BBL", "KBANK", "KTB", "TTB", "SCB", "CIMBT", "UOBT", "BAY", "GSB", "GHB", "BAAC", "TISCO"}
SPLITS = ("train", "val", "test")
SEED = 463
VAL_RATIO = 0.15
TEST_RATIO = 0.15  # ที่เหลือ (~70%) เป็น train

# ---------------------------------------------------------------- วันที่ไทย → ค.ศ.

TH_MONTHS = {"ม.ค.": 1, "ก.พ.": 2, "มี.ค.": 3, "เม.ย.": 4, "พ.ค.": 5, "มิ.ย.": 6,
             "ก.ค.": 7, "ส.ค.": 8, "ก.ย.": 9, "ต.ค.": 10, "พ.ย.": 11, "ธ.ค.": 12}
# "22 พ.ค. 69 00:50" หรือ "05 ก.ย. 2569 19:20"
TH_DATE = re.compile(r"^(\d{1,2})\s+(\S+)\s+(\d{2}|\d{4})\s+(\d{1,2}):(\d{2})$")
ISO_FORMAT = "%Y-%m-%d %H:%M"


def parse_when(raw: str) -> datetime:
    """รับทั้งแบบ ค.ศ. "2026-05-07 07:54" และแบบที่พิมพ์บนสลิปไทย (ปี พ.ศ. 2 หรือ 4 หลัก)"""
    raw = raw.strip()
    try:
        return datetime.strptime(raw, ISO_FORMAT)
    except ValueError:
        pass
    m = TH_DATE.match(raw)
    if not m or m.group(2) not in TH_MONTHS:
        raise ValueError(f"datetime อ่านไม่ได้: {raw!r}")
    day, month, year, hh, mm = m.groups()
    buddhist_year = int(year) + 2500 if len(year) == 2 else int(year)  # "69" → 2569
    return datetime(buddhist_year - 543, TH_MONTHS[month], int(day), int(hh), int(mm))


# ---------------------------------------------------------------- อ่าน + ตรวจทีละแถว


@dataclass
class Row:
    values: dict[str, str]
    origin: str          # "locked" / "keep" / "new"
    where: str           # ไฟล์:บรรทัด ไว้บอกตำแหน่งตอน error
    converted_date: bool = False

    def __getitem__(self, key: str) -> str:
        return self.values[key]

    def __setitem__(self, key: str, value: str) -> None:
        self.values[key] = value

    @property
    def is_fake(self) -> bool:
        return self.values["is_fake"] == "1"


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def load(path: Path, origin: str, report: Report) -> list[Row]:
    rows: list[Row] = []
    with open(path, newline="", encoding="utf-8-sig") as f:  # utf-8-sig: รองรับ CSV จาก Excel
        reader = csv.DictReader(f)
        if reader.fieldnames != HEADER:
            report.errors.append(f"{path.name}: หัวคอลัมน์ต้องเป็น {','.join(HEADER)} แต่ได้ {reader.fieldnames}")
            return rows
        for line, raw in enumerate(reader, start=2):
            row = Row({k: (raw.get(k) or "").strip() for k in HEADER}, origin, f"{path.name}:{line}")
            check_row(row, report)
            rows.append(row)
    return rows


def check_row(row: Row, report: Report) -> None:
    """ตรวจค่าในแถวเดียว และแปลงรูปแบบให้เป็นมาตรฐาน (amount 2 ทศนิยม, datetime ค.ศ.)"""
    err = report.errors.append
    where = f"{row.where} ({row['file'] or '?'})"
    if not row["file"]:
        err(f"{where}: file ว่าง")
    if row["bank"].upper() not in BANKS:
        err(f"{where}: bank ไม่รู้จัก {row['bank']!r}")
    row["bank"] = row["bank"].upper()
    if not row["trans_ref"]:
        err(f"{where}: trans_ref ว่าง")
    try:
        amount = Decimal(row["amount"].replace(",", ""))
        if amount <= 0 or amount != amount.quantize(Decimal("0.01")):
            err(f"{where}: amount ต้องมากกว่า 0 และไม่เกิน 2 ทศนิยม ได้ {row['amount']!r}")
        row["amount"] = f"{amount:.2f}"
    except InvalidOperation:
        err(f"{where}: amount ไม่ใช่ตัวเลข {row['amount']!r}")
    try:
        when = parse_when(row["datetime"])
        iso = when.strftime(ISO_FORMAT)
        row.converted_date = row["datetime"] != iso
        row["datetime"] = iso
    except ValueError as e:
        err(f"{where}: {e}")
    if row["split"] and row["split"] not in SPLITS:
        err(f"{where}: split ต้องเป็น {'/'.join(SPLITS)} หรือว่าง ได้ {row['split']!r}")
    if row["is_fake"] not in {"0", "1"}:
        err(f"{where}: is_fake ต้องเป็น 0 หรือ 1 ได้ {row['is_fake']!r}")
    elif row.is_fake and not (row["fake_type"] and row["source_file"]):
        err(f"{where}: สลิปปลอมต้องมี fake_type และ source_file")
    elif not row.is_fake and (row["fake_type"] or row["source_file"]):
        err(f"{where}: สลิปจริงต้องเว้น fake_type และ source_file ว่าง")
    if row.origin == "new" and row.is_fake:
        err(f"{where}: ไฟล์ --new ต้องเป็นสลิปจริงเท่านั้น (สลิปปลอมตามมาทีหลังตาม split ของต้นฉบับ)")
    if row.origin == "keep" and row["split"] not in SPLITS:
        err(f"{where}: ไฟล์ --locked-keep ต้องมี split ครบทุกแถว")


def cross_check(rows: list[Row], report: Report) -> None:
    """ตรวจข้ามแถว: ชื่อไฟล์ซ้ำ, source_file มีจริงไหม, สลิปซ้ำ, ล็อตใหม่ซ้ำกับชุดเดิม"""
    for name, n in Counter(r["file"] for r in rows).items():
        if n > 1:
            report.errors.append(f"file ซ้ำ {n} แถว: {name}")

    real = {r["file"]: r for r in rows if not r.is_fake}
    for r in rows:
        if not r.is_fake:
            continue
        src = real.get(r["source_file"])
        if src is None:
            report.errors.append(f"{r.where} ({r['file']}): source_file {r['source_file']!r} ไม่มีในสลิปจริง")
        elif src["trans_ref"] != r["trans_ref"]:
            # ไม่ใช่ error: บางวิธีปลอม (splice/copy_move) ตั้งใจเปลี่ยนเลขอ้างอิงบนรูป
            report.warnings.append(f"{r['file']} ({r['fake_type']}): trans_ref ไม่ตรงกับต้นฉบับ {src['file']}")

    groups: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for r in real.values():
        groups[(r["bank"], r["trans_ref"])].append(r)
    dup = [g for g in groups.values() if len(g) > 1]
    if dup:
        report.warnings.append(f"สลิปจริงเลขอ้างอิงซ้ำ {len(dup)} กลุ่ม ({sum(map(len, dup))} รูป) "
                               "→ นับเป็นสลิปใบเดียวกัน อยู่ split เดียวกัน (ควรเปิดดูว่าเป็นรูปซ้ำจริงไหม)")
    for g in dup:
        if len({(r["amount"], r["datetime"]) for r in g}) > 1:
            report.errors.append(f"เลขอ้างอิงเดียวกันแต่ยอด/เวลาไม่ตรง: {[r['file'] for r in g]}")
        if len({r.origin for r in g}) > 1:
            report.errors.append(f"สลิปล็อตใหม่ซ้ำกับชุดที่มีอยู่แล้ว (leakage): {[r['file'] for r in g]}")


# ---------------------------------------------------------------- แบ่ง split


def assign_splits(rows: list[Row], seed: int = SEED) -> None:
    # 1) locked → train, keep → คง split เดิม
    for r in rows:
        if r.origin == "locked":
            r["split"] = "train"

    # 2) สลิปจริงล็อตใหม่: กลุ่มละ (bank, trans_ref) แบ่งแยกตามธนาคาร
    rng = random.Random(seed)
    by_bank: dict[str, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r.origin == "new":
            by_bank[r["bank"]][r["trans_ref"]].append(r)
    for bank in sorted(by_bank):                      # sorted → ลำดับคงที่ ผลไม่ขึ้นกับลำดับในไฟล์
        refs = sorted(by_bank[bank])
        rng.shuffle(refs)
        n = len(refs)
        n_test, n_val = round(n * TEST_RATIO), round(n * VAL_RATIO)
        plan = ["test"] * n_test + ["val"] * n_val + ["train"] * (n - n_test - n_val)
        for ref, split in zip(refs, plan):
            for r in by_bank[bank][ref]:
                r["split"] = split

    # 3) สลิปปลอมตาม split ของต้นฉบับ
    split_of = {r["file"]: r["split"] for r in rows if not r.is_fake}
    for r in rows:
        if r.is_fake:
            r["split"] = split_of[r["source_file"]]


# ---------------------------------------------------------------- เขียนไฟล์ + สรุป


def write_csv(path: Path, rows: list[Row], cols: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows([r[c] for c in cols] for r in rows)


def summary(rows: list[Row]) -> str:
    out = ["split   real  fake  รวม"]
    c = Counter((r["split"], r.is_fake) for r in rows)
    for s in SPLITS:
        out.append(f"{s:<6} {c[(s, False)]:>5} {c[(s, True)]:>5} {c[(s, False)] + c[(s, True)]:>5}")
    n_real = sum(not r.is_fake for r in rows)
    out.append(f"{'รวม':<6} {n_real:>5} {len(rows) - n_real:>5} {len(rows):>5}")

    new = [r for r in rows if r.origin == "new"]
    if new:
        out += ["", "สลิปจริงล็อตใหม่ แยกธนาคาร (รูป/สลิปไม่ซ้ำ):"]
        for bank in sorted({r["bank"] for r in new}):
            cells = []
            for s in SPLITS:
                g = [r for r in new if r["bank"] == bank and r["split"] == s]
                cells.append(f"{s} {len(g)}/{len({r['trans_ref'] for r in g})}")
            out.append(f"  {bank:<6} " + "  ".join(cells))
        uniq = {s: len({(r['bank'], r['trans_ref']) for r in new if r["split"] == s}) for s in SPLITS}
        total = sum(uniq.values())
        out.append("  สัดส่วน (นับสลิปไม่ซ้ำ): " + "  ".join(f"{s} {100 * uniq[s] / total:.0f}%" for s in SPLITS))
    return "\n".join(out)


def run(locked: list[Path], keep: list[Path], new: list[Path], out: Path, seed: int = SEED) -> list[Row]:
    report = Report()
    rows: list[Row] = []
    for paths, origin in ((locked, "locked"), (keep, "keep"), (new, "new")):
        for p in paths:
            rows += load(p, origin, report)
    cross_check(rows, report)

    n_conv = sum(r.converted_date for r in rows)
    if n_conv:
        print(f"แปลงวันที่ไทย (พ.ศ.) เป็น ค.ศ. {n_conv} แถว")
    for w in report.warnings:
        print("WARN ", w)
    for e in report.errors:
        print("ERROR", e)
    if report.errors:
        raise SystemExit(f"พบ {len(report.errors)} error ยังไม่เขียนไฟล์")

    assign_splits(rows, seed)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "labels_all.csv", rows, HEADER)
    write_csv(out / "real_split_for_praew.csv", [r for r in rows if not r.is_fake], ["file", "bank", "split"])
    print(summary(rows))
    print(f"\nเขียนแล้ว: {out / 'labels_all.csv'}\n          {out / 'real_split_for_praew.csv'}")
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--locked", type=Path, action="append", default=[], help="ชุดที่ต้องอยู่ train ทั้งหมด")
    ap.add_argument("--locked-keep", type=Path, action="append", default=[], help="labels เดิมที่แบ่งแล้ว (คง split)")
    ap.add_argument("--new", type=Path, action="append", default=[], help="สลิปจริงล็อตใหม่ที่จะแบ่ง 70/15/15")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=SEED)
    a = ap.parse_args()
    run(a.locked, a.locked_keep, a.new, a.out, a.seed)


if __name__ == "__main__":
    main()
