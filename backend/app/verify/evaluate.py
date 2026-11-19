"""วัดผลทั้งระบบ end-to-end (A4) + ablation ตัด L5 / ตัด L6 + รายการเคสพัง (A5) —

รัน (ใน docker เพราะ L3 ต้องใช้ tesseract) — ใส่โฟลเดอร์สลิปจาก drive ทีมเข้าไปที่ /data:
    docker compose run --rm -v "C:/path/to/slips:/data" api python -m app.verify.evaluate --labels /data/labels.csv --images /data --split val
test ครั้งเดียว (จันทร์เช้า หลัง code freeze):
    ... --split test --final

ผลลัพธ์ (ห้าม commit — มีเลขอ้างอิงของสลิปจริง):
    backend/eval_out/system_summary.md     ตาราง confusion matrix + ablation + ตามวิธีปลอม + เวลา + เคสพัง
    backend/eval_out/system_per_image.csv  ผลรายรูป

วิธีวัด (เขียนใน A4/A5 ด้วย):
- แต่ละรูป: รัน pipeline ภาพ (L1–L5) → L6 → L7 สลิปเก่า → decide() แบบเดียวกับ verify_slip()
- L6 ใช้ "ธนาคารจำลองจาก label" (LabelBankVerifier) ไม่ใช้ API จริง เพราะโควตาฟรีน้อยและสลิปปลอมส่งไปก็เปลือง
  ธนาคารจำลองรู้จักเฉพาะสลิปจริงใน labels.csv → สลิปปลอมที่ QR เดิมยังอยู่ ธนาคารจะตอบยอดของสลิปต้นฉบับ
- ไม่วัด L7 สลิปซ้ำ / บัญชีผู้รับ ในชุดนี้ (ชุดข้อมูลไม่มีสลิปซ้ำ และสลิปจริงแต่ละใบโอนเข้าคนละบัญชี)
  → สองชั้นนี้พิสูจน์ด้วยเทสต์ใน tests/test_verify_service.py แทน
- เวลารับสลิป = เวลาในสลิป + 5 นาที (จำลองว่าลูกค้าส่งทันทีหลังโอน ไม่ให้สลิปเก่าใน dataset โดน ⚠️ ทุกใบ)
"""

import argparse
import csv
import math
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.core.contracts import CheckResult, LayerResult, SlipData, Verdict
from app.verify.age import BANGKOK, check_slip_age
from app.verify.bank import LAYER_NAME as BANK_LAYER
from app.verify.bank import BankNotFound, BankRecord, check_bank
from app.verify.duplicate import normalize_ref
from app.verify.scoring import decide

L5_LAYER = "L5_tamper"
REQUIRED_COLUMNS = ["file", "bank", "trans_ref", "amount", "datetime", "split",
                    "is_fake", "fake_type", "source_file"]
SEND_DELAY = timedelta(minutes=5)

# ชุดการทดลอง: ระบบเต็ม เทียบกับตัดทีละชั้น (ablation) เพื่อดูว่าแต่ละชั้นช่วยจริงไหม
CONFIGS = {
    "full": "ระบบเต็ม",
    "no_L5": "ตัด L5 (ร่องรอยตัดต่อ)",
    "no_L6": "ตัด L6 (ธนาคาร)",
}
VERDICTS = [Verdict.PASSED.value, Verdict.SUSPICIOUS.value, Verdict.FAILED.value]
ICON = {"passed": "✅", "suspicious": "⚠️", "failed": "❌"}


# ---------- อ่าน labels.csv ----------

@dataclass
class LabelRow:
    file: str
    bank: str
    trans_ref: str
    amount: Decimal | None
    sent_at: datetime | None       # วันเวลาในสลิป (เวลาไทย)
    split: str
    is_fake: bool
    fake_type: str
    source_file: str


def _parse_amount(text: str) -> Decimal | None:
    text = text.replace(",", "").strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _parse_datetime(text: str) -> datetime | None:
    """'2026-11-18 14:32' → datetime เวลาไทย · ว่าง/ผิดรูปแบบ = None"""
    text = text.strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=BANGKOK)
    except ValueError:
        return None


def load_labels(path: Path) -> list[LabelRow]:
    # utf-8-sig = อ่านไฟล์ที่เซฟจาก Excel ได้ (Excel ใส่ตัวอักษรพิเศษไว้หน้าไฟล์)
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"labels.csv ขาดคอลัมน์: {', '.join(missing)}")
        rows = []
        for raw in reader:
            rows.append(LabelRow(
                file=raw["file"].strip(),
                bank=raw["bank"].strip(),
                trans_ref=raw["trans_ref"].strip(),
                amount=_parse_amount(raw["amount"]),
                sent_at=_parse_datetime(raw["datetime"]),
                split=raw["split"].strip().lower(),
                is_fake=raw["is_fake"].strip().lower() in {"1", "true", "yes", "y"},
                fake_type=raw["fake_type"].strip(),
                source_file=raw["source_file"].strip(),
            ))
    return rows


# ---------- ธนาคารจำลอง ----------

class LabelBankVerifier:
    """ธนาคารจำลอง: รู้จักเฉพาะรายการโอนของ "สลิปจริง" ใน labels.csv

    verify(qr_payload) หาว่าเลขอ้างอิงของสลิปจริงใบไหนอยู่ในข้อความ QR → คืนยอด/เวลาตาม label
    ไม่เจอ = BankNotFound (เหมือนธนาคารตอบว่าไม่มีรายการนี้)
    """

    def __init__(self, rows: list[LabelRow]):
        self.records: dict[str, BankRecord] = {}
        for row in rows:
            key = normalize_ref(row.trans_ref)
            if row.is_fake or not key or row.amount is None:
                continue
            self.records[key] = BankRecord(trans_ref=row.trans_ref, amount=row.amount,
                                           transferred_at=row.sent_at)

    def verify(self, qr_payload: str) -> BankRecord:
        text = normalize_ref(qr_payload)
        for key, record in self.records.items():
            if key in text:
                return record
        raise BankNotFound(qr_payload)


# ---------- ตัดสิน 1 รูป ตามชุดการทดลอง ----------

def judge(vision_layers: list[LayerResult], slip_data: SlipData, verifier, now: datetime,
          config: str) -> CheckResult:
    """ทำแบบเดียวกับ verify_slip() (ไม่รวมสลิปซ้ำ/บัญชีผู้รับ) แต่ตัดชั้นตาม config"""
    layers = [layer for layer in vision_layers
              if not (config == "no_L5" and layer.layer == L5_LAYER)]

    if config == "no_L6":
        # เหมือนไม่มี API ตรวจสลิป: L6 ไม่ผ่าน risk 0 → decide() ไม่ให้ ✅
        bank_layer, record = LayerResult(layer=BANK_LAYER, passed=False, risk=0), None
    else:
        bank_layer, record = check_bank(verifier, slip_data.qr_payload, slip_data.amount)

    if record is not None and record.transferred_at is not None:
        transferred_at = record.transferred_at
    else:
        transferred_at = slip_data.transferred_at

    layers += [bank_layer, check_slip_age(transferred_at, now)]
    return decide(layers)


def received_time(row: LabelRow, by_file: dict[str, LabelRow]) -> datetime:
    """เวลารับสลิป = เวลาในสลิป + 5 นาที (สลิปปลอมไม่มีเวลา ใช้เวลาของสลิปต้นฉบับ)"""
    sent_at = row.sent_at
    if sent_at is None and row.source_file in by_file:
        sent_at = by_file[row.source_file].sent_at
    if sent_at is None:
        return datetime.now(BANGKOK)
    return sent_at + SEND_DELAY


# ---------- สถิติ ----------

def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """ช่วงความเชื่อมั่น 95% ของสัดส่วน k/n (Wilson) — ใช้ได้ดีตอน n น้อย หรือได้ 0%/100%"""
    if n == 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def rate(k: int, n: int) -> str:
    """'18/20 = 90.0% [69.9–97.2]'"""
    ci = wilson(k, n)
    if ci is None:
        return "– (n=0)"
    return f"{k}/{n} = {100 * k / n:.1f}% [{100 * ci[0]:.1f}–{100 * ci[1]:.1f}]"


def percentile(values: list[float], q: float) -> float:
    """ค่าที่ q% ของข้อมูลน้อยกว่าหรือเท่า (nearest-rank) เช่น q=95 → p95"""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(q / 100 * len(ordered)) - 1)
    return ordered[index]


@dataclass
class ImageResult:
    row: LabelRow
    results: dict[str, CheckResult] = field(default_factory=dict)
    vision_ms: float = 0.0
    decide_ms: float = 0.0


def confusion(items: list[ImageResult], config: str) -> Counter:
    """นับ (สลิปจริงหรือปลอม, ผลตัดสิน) เช่น {("fake","failed"): 12, ("real","passed"): 30}"""
    return Counter(("fake" if it.row.is_fake else "real", it.results[config].verdict.value)
                   for it in items)


# ---------- รายงาน ----------

def build_summary(items: list[ImageResult], split: str, errors: list[str]) -> str:
    n_real = sum(1 for it in items if not it.row.is_fake)
    n_fake = len(items) - n_real
    lines = [
        f"# SlipGuard วัดผลทั้งระบบ — split `{split}`",
        "",
        f"สลิปจริง {n_real} ใบ · สลิปปลอม {n_fake} ใบ · วัดเมื่อ {datetime.now(BANGKOK):%Y-%m-%d %H:%M}",
        "",
        "> L6 ใช้ธนาคารจำลองจาก label (ไม่ใช่ API จริง) · ไม่รวม L7 สลิปซ้ำ/บัญชีผู้รับ (พิสูจน์ด้วยเทสต์) · "
        "[..–..] = ช่วงความเชื่อมั่น 95% (Wilson)",
        "",
        "## Confusion matrix + ablation",
        "",
        "| ชุด | จริง ✅/⚠️/❌ | ปลอม ✅/⚠️/❌ | ปลอมไม่หลุด ✅ (เป้า ≥95%) | ปลอมโดน ❌ | "
        "จริงโดน ❌ ผิด (เป้า ≤3%) | จริงได้ ✅ |",
        "|---|---|---|---|---|---|---|",
    ]
    for config, label in CONFIGS.items():
        c = confusion(items, config)
        real = "/".join(str(c[("real", v)]) for v in VERDICTS)
        fake = "/".join(str(c[("fake", v)]) for v in VERDICTS)
        fake_not_passed = c[("fake", "suspicious")] + c[("fake", "failed")]
        lines.append(
            f"| {label} | {real} | {fake} | {rate(fake_not_passed, n_fake)} | "
            f"{rate(c[('fake', 'failed')], n_fake)} | {rate(c[('real', 'failed')], n_real)} | "
            f"{rate(c[('real', 'passed')], n_real)} |"
        )

    lines += ["", "## สลิปปลอมแยกตามวิธีปลอม (ระบบเต็ม)", "",
              "| fake_type | n | ✅ หลุด | ⚠️ | ❌ |", "|---|---|---|---|---|"]
    by_type: dict[str, Counter] = {}
    for it in items:
        if it.row.is_fake:
            by_type.setdefault(it.row.fake_type or "(ไม่ระบุ)", Counter())[it.results["full"].verdict.value] += 1
    for fake_type, c in sorted(by_type.items()):
        lines.append(f"| {fake_type} | {sum(c.values())} | {c['passed']} | {c['suspicious']} | {c['failed']} |")

    vision = [it.vision_ms for it in items]
    deciding = [it.decide_ms for it in items]
    lines += ["", "## เวลา (ms ต่อรูป) → ส่งแอ๊น (A6)", "",
              "| ส่วน | p50 | p95 |", "|---|---|---|",
              f"| ภาพ L1–L5 (pipeline) | {percentile(vision, 50):.0f} | {percentile(vision, 95):.0f} |",
              f"| ตัดสิน L6(จำลอง)+L7+decide | {percentile(deciding, 50):.1f} | {percentile(deciding, 95):.1f} |",
              "", "> เวลา L6 จริง (เรียก API ผ่านเน็ต) ไม่อยู่ในตารางนี้ — วัดแยกตอนลอง API จริง"]

    lines += ["", "## เคสพัง (ระบบเต็ม) → ใช้ทำ error analysis A5", ""]
    dangerous = [it for it in items if it.row.is_fake and it.results["full"].verdict == Verdict.PASSED]
    wrong_fail = [it for it in items if not it.row.is_fake and it.results["full"].verdict == Verdict.FAILED]
    lines.append(f"**สลิปปลอมที่ได้ ✅ (อันตรายที่สุด): {len(dangerous)} ใบ**")
    for it in dangerous:
        lines.append(f"- `{it.row.file}` ({it.row.fake_type}) score {it.results['full'].fraud_score}")
    lines.append("")
    lines.append(f"**สลิปจริงที่โดน ❌ (ลูกค้าจริงเสียความรู้สึก): {len(wrong_fail)} ใบ**")
    for it in wrong_fail:
        reasons = "; ".join(it.results["full"].reasons) or "-"
        lines.append(f"- `{it.row.file}` ({it.row.bank}) score {it.results['full'].fraud_score}: {reasons}")

    if errors:
        lines += ["", f"## รูปที่รันไม่ได้ ({len(errors)})", ""] + [f"- {e}" for e in errors]
    return "\n".join(lines) + "\n"


def write_per_image(items: list[ImageResult], path: Path) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        header = ["file", "bank", "split", "is_fake", "fake_type", "vision_ms"]
        for config in CONFIGS:
            header += [f"verdict_{config}", f"score_{config}"]
        header.append("reasons_full")
        writer.writerow(header)
        for it in items:
            row = [it.row.file, it.row.bank, it.row.split, int(it.row.is_fake), it.row.fake_type,
                   f"{it.vision_ms:.0f}"]
            for config in CONFIGS:
                row += [it.results[config].verdict.value, it.results[config].fraud_score]
            row.append("; ".join(it.results["full"].reasons))
            writer.writerow(row)


# ---------- เรียก pipeline ภาพของบีม ----------

def run_vision(image: bytes) -> tuple[SlipData, list[LayerResult]]:
    """ใช้ run_pipeline() ของบีม (ตกลงชื่อกันในแผนเร่ง) ถ้ายังไม่มี ใช้ check_image() ตัวเดิมไปก่อน"""
    from app.vision import pipeline

    if hasattr(pipeline, "run_pipeline"):
        return pipeline.run_pipeline(image)
    layers, data = pipeline.check_image(image)
    return data, layers

#--fix--
def build_image_index(images_dir: Path) -> dict[str, Path]:
    """หารูปทุกไฟล์ในโฟลเดอร์ รวมโฟลเดอร์ย่อย (เช่น Real/ กับ Fake/) → {ชื่อไฟล์: path เต็ม}

    labels_all.csv ของชิชาเก็บแค่ชื่อไฟล์ แต่รูปอยู่ในโฟลเดอร์ย่อย จึงต้องหาให้ก่อน
    rglob("*") = ค้นทุกไฟล์ทุกชั้นของโฟลเดอร์ · ชื่อซ้ำกัน ใช้ไฟล์แรกที่เจอ
    """
    index: dict[str, Path] = {}
    for path in images_dir.rglob("*"):
        if path.is_file():
            index.setdefault(path.name, path)
    return index


def find_image(images_dir: Path, file: str, index: dict[str, Path]) -> Path:
    """หา path ของรูป: ลองตรงๆ ก่อน (images/file) ไม่เจอค่อยหาจากชื่อไฟล์ในโฟลเดอร์ย่อย
    ไม่เจอเลย = คืน path ตรงๆ → อ่านไฟล์แล้ว error FileNotFound → ถูกจดในหัวข้อ "รูปที่รันไม่ได้" ในรายงาน
    """
    direct = images_dir / file
    if direct.is_file():
        return direct
    return index.get(Path(file).name, direct)


# ---------- main ----------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="วัดผล SlipGuard ทั้งระบบ")
    parser.add_argument("--labels", required=True, type=Path, help="path ของ labels.csv")
    parser.add_argument("--images", required=True, type=Path, help="โฟลเดอร์รูปสลิป")
    parser.add_argument("--split", default="val", choices=["train", "val", "test", "all"])
    parser.add_argument("--final", action="store_true", help="ต้องใส่เมื่อใช้ --split test/all")
    parser.add_argument("--out", default=Path("eval_out"), type=Path)
    args = parser.parse_args(argv)

    # กัน leakage: ห้ามเผลอดูผล test ระหว่างปรับระบบ
    if args.split in {"test", "all"} and not args.final:
        print("❌ --split test/all ต้องใส่ --final (รัน test ครั้งเดียวหลัง code freeze)", file=sys.stderr)
        return 1

    rows = load_labels(args.labels)
    by_file = {row.file: row for row in rows}
    verifier = LabelBankVerifier(rows)   # รู้จักสลิปจริงทุก split (ธนาคารจริงก็รู้จักทุกรายการ)
    chosen = [row for row in rows if args.split == "all" or row.split == args.split]
    if not chosen:
        print(f"❌ ไม่มีรูปใน split {args.split}", file=sys.stderr)
        return 1

    image_index = build_image_index(args.images)   # หารูปในโฟลเดอร์ย่อยครั้งเดียว ใช้ทั้งรอบ
    items: list[ImageResult] = []
    errors: list[str] = []
    for i, row in enumerate(chosen, start=1):
        path = find_image(args.images, row.file, image_index)
        try:
            image = path.read_bytes()
            started = time.perf_counter()
            slip_data, vision_layers = run_vision(image)
            vision_ms = (time.perf_counter() - started) * 1000
        except Exception as exc:  # รูปหาย/รูปพัง ไม่ให้ทั้งรอบล่ม จดไว้ในรายงาน
            errors.append(f"`{row.file}`: {type(exc).__name__}: {exc}")
            continue

        item = ImageResult(row=row, vision_ms=vision_ms)
        now = received_time(row, by_file)
        started = time.perf_counter()
        for config in CONFIGS:
            item.results[config] = judge(vision_layers, slip_data, verifier, now, config)
        item.decide_ms = (time.perf_counter() - started) * 1000 / len(CONFIGS)
        items.append(item)
        print(f"[{i}/{len(chosen)}] {row.file}: {ICON[item.results['full'].verdict.value]}")

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "system_summary.md").write_text(build_summary(items, args.split, errors), encoding="utf-8")
    write_per_image(items, args.out / "system_per_image.csv")
    print(f"✅ เสร็จ {len(items)} รูป (รันไม่ได้ {len(errors)}) → {args.out / 'system_summary.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())