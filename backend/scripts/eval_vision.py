"""วัดผล L1 (เช็กรูป), L2 (QR) และ L3 (OCR) บนชุดสลิปของทีม แยกตามธนาคาร (เกณฑ์ A4)

วิธีรัน (จากโฟลเดอร์ backend/):

    python scripts/eval_vision.py --labels <labels.csv> --images <โฟลเดอร์รูป>            # ชุด val (ค่าเริ่มต้น)
    python scripts/eval_vision.py --labels <labels.csv> --images <โฟลเดอร์รูป> --split test --final

ใน docker (ชี้โฟลเดอร์สลิปจาก drive ทีมเข้าไปที่ /data):

    docker compose run --rm -v "<โฟลเดอร์สลิป>:/data" api \
        python scripts/eval_vision.py --labels /data/labels.csv --images /data/images

รูปอยู่ในโฟลเดอร์ย่อยได้ (เช่น <โฟลเดอร์สลิป>/Real/, Fake/) สคริปต์หาจากชื่อไฟล์ให้เอง
→ ชี้ --images ไปที่โฟลเดอร์บนสุด เช่น --labels /data/labels_all.csv --images /data

รูปแบบ labels.csv (หัวคอลัมน์ต้องตรง, ช่องที่ไม่รู้เว้นว่างได้):

    file,bank,trans_ref,amount,datetime,split,is_fake,fake_type,source_file
    kbank_001.jpg,KBANK,016322143215BTF04711,1250.00,2026-11-18 14:32,val,0,,
    kbank_001_amount.jpg,KBANK,016322143215BTF04711,1250.00,2026-11-18 14:32,val,1,edit_amount,kbank_001.jpg

- bank      ชื่อย่อธนาคารผู้โอนแบบเดียวกับ app.vision.qr.BANK_CODES (KBANK, SCB, BBL, KTB, ...)
- amount    ยอดตามจริงบนสลิป (ทศนิยม 2 ตำแหน่ง ไม่มีจุลภาค)
- datetime  เวลาโอนแบบ ค.ศ. "YYYY-MM-DD HH:MM"
- split     train / val / test (แบ่งตามใบต้นฉบับ: สลิปปลอมต้องอยู่ split เดียวกับ source_file)
- is_fake   0 = สลิปจริง, 1 = สลิปปลอมที่ทีมสร้าง

กัน leakage: ระหว่างปรับกฎ OCR ใช้ --split train หรือ val เท่านั้น
ตัวเลขที่ใส่รายงานต้องมาจาก --split test --final ครั้งสุดท้าย

ผลลัพธ์ (โฟลเดอร์ --out ค่าเริ่มต้น eval_out/ อยู่ใน .gitignore เพราะมีเลขอ้างอิง/ยอดเงินของคนจริง):
- summary.md     ตารางแยกธนาคาร + เวลาต่อรูป (เอาไปใส่สไลด์/รายงานได้)
- per_image.csv  ผลรายรูป ไว้ทำ error analysis
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ให้ import app.* ได้

from app.vision.ocr import OCRStatus, read_slip_text  # noqa: E402
from app.vision.precheck import precheck  # noqa: E402
from app.vision.qr import BANK_CODES, QRStatus, read_slip_qr  # noqa: E402

REQUIRED_COLUMNS = {"file", "bank", "trans_ref", "amount", "datetime", "split", "is_fake"}
PROTECTED_SPLITS = {"test", "all"}


# ---------------------------------------------------------------- stats


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """ช่วงความเชื่อมั่น 95% ของสัดส่วน k/n (Wilson) — ใช้ได้ดีกว่า ±1.96·SE ตอน n น้อย"""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def fmt_rate(k: int, n: int) -> str:
    if n == 0:
        return "–"
    lo, hi = wilson(k, n)
    return f"{k}/{n} = {100 * k / n:.0f}% [{100 * lo:.0f}–{100 * hi:.0f}]"


def percentile(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]


# ---------------------------------------------------------------- labels


@dataclass
class Label:
    file: str
    bank: str
    trans_ref: str
    amount: Decimal | None
    when: datetime | None
    split: str
    is_fake: bool
    fake_type: str = ""


def _parse_amount(raw: str) -> Decimal | None:
    raw = (raw or "").replace(",", "").strip()
    if not raw:
        return None
    try:
        return Decimal(raw).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError(f"amount ไม่ใช่ตัวเลข: {raw!r}") from None


def _parse_when(raw: str) -> datetime | None:
    raw = (raw or "").strip()
    return datetime.strptime(raw, "%Y-%m-%d %H:%M") if raw else None


def load_labels(path: Path) -> list[Label]:
    with open(path, newline="", encoding="utf-8-sig") as f:  # utf-8-sig: รองรับ CSV จาก Excel
        reader = csv.DictReader(f)
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f"labels.csv ขาดคอลัมน์: {', '.join(sorted(missing))}")
        labels = []
        for i, row in enumerate(reader, start=2):
            try:
                labels.append(Label(
                    file=row["file"].strip(),
                    bank=row["bank"].strip().upper(),
                    trans_ref=row["trans_ref"].strip(),
                    amount=_parse_amount(row["amount"]),
                    when=_parse_when(row["datetime"]),
                    split=row["split"].strip().lower(),
                    is_fake=row["is_fake"].strip() in {"1", "true", "yes"},
                    fake_type=(row.get("fake_type") or "").strip(),
                ))
            except ValueError as e:
                raise SystemExit(f"labels.csv บรรทัด {i}: {e}") from None
    return labels


# ---------------------------------------------------------------- หารูป


def build_image_index(images: Path) -> dict[str, Path | None]:
    """หารูปทุกไฟล์ในโฟลเดอร์ รวมโฟลเดอร์ย่อย → {ชื่อไฟล์: path}

    labels_all.csv ใน drive ทีมเก็บแค่ชื่อไฟล์ แต่รูปอยู่ในโฟลเดอร์ย่อย (Real/, Fake/, train/val/test)
    ชื่อไฟล์เดียวกันอยู่หลายโฟลเดอร์ = ไม่รู้ว่าใบไหน → เก็บเป็น None แล้วรายงานว่า "ชื่อไฟล์ซ้ำ" (ไม่เดา กันวัดผิดรูป)
    """
    index: dict[str, Path | None] = {}
    for path in sorted(images.rglob("*")):
        if path.is_file():
            index[path.name] = None if path.name in index else path
    return index


def find_image(images: Path, file: str, index: dict[str, Path | None]) -> tuple[Path | None, str]:
    """คืน (path, error): ลอง <images>/<file> ตรงๆ ก่อน ไม่เจอค่อยหาจากชื่อไฟล์ในโฟลเดอร์ย่อย"""
    direct = images / file
    if direct.is_file():
        return direct, ""
    name = Path(file).name
    if name not in index:
        return None, "ไม่พบไฟล์"
    if index[name] is None:
        return None, "ชื่อไฟล์ซ้ำหลายโฟลเดอร์ (ใส่ path ย่อยในช่อง file เช่น Real/a.jpg)"
    return index[name], ""


# ---------------------------------------------------------------- run


@dataclass
class Row:
    label: Label
    error: str = ""
    l1_reason: str = ""
    qr_status: str = ""
    qr_ref: str = ""
    qr_bank: str = ""
    ocr_status: str = ""
    ocr_amount: Decimal | None = None
    ocr_when: datetime | None = None
    ocr_bank: str = ""
    l1_ms: float = 0.0
    l2_ms: float = 0.0
    l3_ms: float = 0.0
    checks: dict[str, bool | None] = field(default_factory=dict)


def evaluate_one(label: Label, images: Path, index: dict[str, Path | None] | None = None) -> Row:
    row = Row(label)
    path, row.error = find_image(images, label.file, index or {})
    if path is None:
        return row
    data = path.read_bytes()

    t = time.perf_counter()
    l1 = precheck(data)
    row.l1_ms = 1000 * (time.perf_counter() - t)
    row.l1_reason = l1.reason
    t = time.perf_counter()
    qr = read_slip_qr(data)
    row.l2_ms = 1000 * (time.perf_counter() - t)
    t = time.perf_counter()
    oc = read_slip_text(data)
    row.l3_ms = 1000 * (time.perf_counter() - t)
    if oc.status is OCRStatus.ENGINE_ERROR:
        raise SystemExit(f"OCR ใช้งานไม่ได้: {oc.text}\nรันใน docker หรือติดตั้ง tesseract + ภาษาไทยก่อน")

    row.qr_status = qr.status.value
    row.qr_ref = qr.trans_ref or ""
    row.qr_bank = (qr.slip.sending_bank or qr.slip.sending_bank_code) if qr.slip else ""
    row.ocr_status = oc.status.value
    row.ocr_amount = oc.fields.amount
    row.ocr_when = oc.fields.transferred_at
    row.ocr_bank = oc.fields.bank or ""

    def check(has_truth: bool, ok: bool) -> bool | None:
        return ok if has_truth else None  # None = ไม่มีเฉลย ไม่นับ

    row.checks = {
        "l1_pass": l1.passed,  # สลิปจริงที่ไม่ผ่าน = L1 เตือนผิด (ใช้จูน threshold บน train/val)
        "qr_found": qr.status not in (QRStatus.NO_QR, QRStatus.INVALID_IMAGE),
        "qr_ref": check(bool(label.trans_ref), qr.ok and row.qr_ref == label.trans_ref),
        "qr_bank": check(bool(label.bank), row.qr_bank == label.bank),
        "ocr_amount": check(label.amount is not None, row.ocr_amount == label.amount),
        "ocr_datetime": check(label.when is not None, row.ocr_when is not None
                              and row.ocr_when.replace(second=0) == label.when),
        "ocr_bank": check(bool(label.bank), row.ocr_bank == label.bank),
    }
    return row


METRICS = [
    ("l1_pass", "L1 ผ่าน"),
    ("qr_found", "เจอ QR"),
    ("qr_ref", "QR เลขอ้างอิงถูก"),
    ("qr_bank", "QR ธนาคารถูก"),
    ("ocr_amount", "OCR ยอดเงินถูก"),
    ("ocr_datetime", "OCR วันเวลาถูก"),
    ("ocr_bank", "OCR ธนาคารถูก"),
]


def tally(rows: list[Row], metric: str) -> tuple[int, int]:
    vals = [r.checks.get(metric) for r in rows if not r.error]
    vals = [v for v in vals if v is not None]
    return sum(vals), len(vals)


def build_summary(rows: list[Row], split: str) -> str:
    real = [r for r in rows if not r.label.is_fake]
    fake = [r for r in rows if r.label.is_fake]
    errors = [r for r in rows if r.error]

    out = [f"# ผลวัด L1 เช็กรูป / L2 QR / L3 OCR — split: {split}", ""]
    out.append(f"สลิปจริง {len(real)} รูป · สลิปปลอม {len(fake)} รูป · เปิดไม่ได้ {len(errors)} รูป  ")
    out.append("รูปแบบ: ถูก/ทั้งหมด = % [ช่วงความเชื่อมั่น 95% แบบ Wilson] — ธนาคารที่ n < 10 ช่วงจะกว้างมาก อย่าสรุปจากตัวเลขเดียว")
    out.append("")

    out.append("## สลิปจริง แยกตามธนาคาร")
    out.append("")
    out.append("| ธนาคาร | n | " + " | ".join(name for _, name in METRICS) + " |")
    out.append("|---|---|" + "---|" * len(METRICS))
    by_bank: dict[str, list[Row]] = defaultdict(list)
    for r in real:
        by_bank[r.label.bank or "?"].append(r)
    for bank in sorted(by_bank, key=lambda b: (-len(by_bank[b]), b)):
        group = by_bank[bank]
        cells = [fmt_rate(*tally(group, m)) for m, _ in METRICS]
        out.append(f"| {bank} | {len(group)} | " + " | ".join(cells) + " |")
    cells = [fmt_rate(*tally(real, m)) for m, _ in METRICS]
    out.append(f"| **รวม** | {len(real)} | " + " | ".join(cells) + " |")
    out.append("")

    if fake:
        out.append("## สลิปปลอม: ผลของ L2 แยกตามวิธีปลอม")
        out.append("")
        statuses = [s.value for s in QRStatus]
        out.append("| วิธีปลอม | n | " + " | ".join(statuses) + " |")
        out.append("|---|---|" + "---|" * len(statuses))
        by_type: dict[str, list[Row]] = defaultdict(list)
        for r in fake:
            by_type[r.label.fake_type or "?"].append(r)
        for ft in sorted(by_type):
            group = [r for r in by_type[ft] if not r.error]
            counts = [sum(r.qr_status == s for r in group) for s in statuses]
            out.append(f"| {ft} | {len(group)} | " + " | ".join(str(c) for c in counts) + " |")
        out.append("")
        out.append("หมายเหตุ: L2 จับได้เฉพาะสลิปที่ QR ถูกแก้ (`bad_checksum`) สลิปที่แก้แค่ตัวหนังสือ QR ยังถูกต้อง → เป็นหน้าที่ L5/L6")
        out.append("")

    ok_rows = [r for r in rows if not r.error]
    out.append("## เวลาต่อรูป (ms) — ส่งให้ A6")
    out.append("")
    out.append("| ชั้น | p50 | p95 | max |")
    out.append("|---|---|---|---|")
    for name, vals in (
        ("L1 เช็กรูป", [r.l1_ms for r in ok_rows]),
        ("L2 QR", [r.l2_ms for r in ok_rows]),
        ("L3 OCR", [r.l3_ms for r in ok_rows]),
        ("L1+L2+L3", [r.l1_ms + r.l2_ms + r.l3_ms for r in ok_rows]),
    ):
        if vals:
            out.append(f"| {name} | {percentile(vals, 50):.0f} | {percentile(vals, 95):.0f} | {max(vals):.0f} |")
    out.append("")
    if errors:
        out.append("## เปิดไม่ได้")
        out.extend(f"- `{r.label.file}`: {r.error}" for r in errors)
        out.append("")
    return "\n".join(out)


def write_per_image(rows: list[Row], path: Path) -> None:
    cols = ["file", "split", "bank", "is_fake", "fake_type", "error", "l1_reason",
            "qr_status", "qr_ref", "qr_bank", "ocr_status", "ocr_amount", "ocr_datetime", "ocr_bank",
            *[f"ok_{m}" for m, _ in METRICS], "l1_ms", "l2_ms", "l3_ms"]  # ok_* = 1 ถูก / 0 ผิด / ว่าง ไม่มีเฉลย
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            lb = r.label
            w.writerow([
                lb.file, lb.split, lb.bank, int(lb.is_fake), lb.fake_type, r.error, r.l1_reason,
                r.qr_status, r.qr_ref, r.qr_bank, r.ocr_status,
                r.ocr_amount if r.ocr_amount is not None else "",
                r.ocr_when.strftime("%Y-%m-%d %H:%M") if r.ocr_when else "", r.ocr_bank,
                *["" if r.checks.get(m) is None else int(r.checks[m]) for m, _ in METRICS],
                f"{r.l1_ms:.1f}", f"{r.l2_ms:.1f}", f"{r.l3_ms:.1f}",
            ])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--labels", type=Path, required=True)
    ap.add_argument("--images", type=Path, required=True)
    ap.add_argument("--split", default="val", choices=["train", "val", "test", "all"])
    ap.add_argument("--final", action="store_true", help="ยืนยันว่าเป็นการวัดครั้งสุดท้ายบน test (ห้ามปรับโค้ดหลังจากนี้)")
    ap.add_argument("--out", type=Path, default=Path("eval_out"))
    args = ap.parse_args(argv)

    if args.split in PROTECTED_SPLITS and not args.final:
        ap.error(f"--split {args.split} ต้องใส่ --final ด้วย (กัน leakage: ห้ามดูผล test ระหว่างปรับกฎ)")

    labels = load_labels(args.labels)
    unknown = sorted({lb.bank for lb in labels if lb.bank and lb.bank not in BANK_CODES.values()})
    if unknown:
        print(f"คำเตือน: ชื่อธนาคารไม่ตรงกับ BANK_CODES: {', '.join(unknown)}", file=sys.stderr)
    chosen = [lb for lb in labels if args.split == "all" or lb.split == args.split]
    if not chosen:
        raise SystemExit(f"ไม่มีรูปใน split '{args.split}'")

    index = build_image_index(args.images)  # รูปอยู่ในโฟลเดอร์ย่อยก็หาเจอ (เช่น Real/, Fake/)
    rows = []
    for i, lb in enumerate(chosen, 1):
        rows.append(evaluate_one(lb, args.images, index))
        print(f"\r{i}/{len(chosen)}", end="", file=sys.stderr, flush=True)
    print(file=sys.stderr)

    args.out.mkdir(parents=True, exist_ok=True)
    summary = build_summary(rows, args.split)
    (args.out / "summary.md").write_text(summary, encoding="utf-8")
    write_per_image(rows, args.out / "per_image.csv")
    print(summary)
    print(f"\nบันทึกแล้ว: {args.out / 'summary.md'}, {args.out / 'per_image.csv'} (ห้าม commit)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
