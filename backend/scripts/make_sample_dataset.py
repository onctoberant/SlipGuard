"""สร้าง "ชุดสลิปจำลอง" + labels.csv ไว้ลองรัน eval_vision.py ก่อนมีสลิปจริง

⚠️ ตัวเลขที่วัดได้จากชุดนี้ห้ามใส่รายงาน A4 — สลิปจำลองสะอาดกว่าของจริงมาก
   (พื้นขาว ฟอนต์เดียว ไม่มีแสงสะท้อน) ใช้แค่เช็กว่าระบบ/สคริปต์ทำงานครบวง

วิธีรัน (จากโฟลเดอร์ backend/ หรือใน docker):

    python scripts/make_sample_dataset.py
    python scripts/eval_vision.py --labels eval_out/sample_dataset/labels.csv --images eval_out/sample_dataset/images

สิ่งที่ได้ต่อธนาคาร: สลิปจริงจำลอง N ใบ (หลายรูปแบบวันที่/คำว่ายอดเงิน, บางใบไม่มี QR, บางใบ JPEG แย่)
+ สลิปปลอม 2 แบบจากบางใบ: qr_edit (แก้เลขใน QR) และ amount_edit (แก้ยอดบนรูป QR ยังเดิม)
split แบ่งตามใบต้นฉบับ (สลิปปลอมอยู่ split เดียวกับใบที่มันลอกมา) เหมือนที่ชุดจริงต้องทำ
"""

from __future__ import annotations

import argparse
import csv
import glob
import random
import string
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ให้ import app.* ได้

from app.vision.qr import BANK_CODES, build_slip_payload  # noqa: E402

TH_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


@dataclass(frozen=True)
class BankStyle:
    name: str           # ชื่อย่อ ตรงกับ BANK_CODES
    thai: str           # ชื่อที่พิมพ์บนสลิป
    color: tuple        # สีแถบหัว (RGB)
    date_style: str     # th2 / th4 / en / num
    amount_word: str


BANKS = [
    BankStyle("KBANK", "ธ.กสิกรไทย", (0, 160, 80), "th2", "จำนวน:"),
    BankStyle("SCB", "ธ.ไทยพาณิชย์", (80, 40, 130), "th4", "จำนวนเงิน"),
    BankStyle("BBL", "ธ.กรุงเทพ", (30, 60, 150), "en", "Amount"),
    BankStyle("KTB", "ธ.กรุงไทย", (0, 160, 220), "num", "จำนวนเงิน"),
    BankStyle("BAY", "ธ.กรุงศรีอยุธยา", (250, 200, 0), "th2", "จำนวนเงิน"),
    BankStyle("TTB", "ธ.ทหารไทยธนชาต", (0, 40, 100), "th4", "จำนวน"),
]
CODE_OF = {name: code for code, name in BANK_CODES.items()}
FIRST = ["สมชาย", "สมหญิง", "วิชัย", "มาลี", "ประยุทธ", "กมลา", "อนันต์", "ปิยะ"]
LAST = ["ใจดี", "รักดี", "มีสุข", "ศรีสวัสดิ์", "ทองคำ", "บุญมา"]


def font_path() -> str:
    for pattern in ("/usr/share/fonts/**/Loma*.[ot]tf", "/usr/share/fonts/**/Garuda*.[ot]tf",
                    "/usr/share/fonts/**/NotoSansThai-Regular.ttf", "C:/Windows/Fonts/tahoma.ttf"):
        hits = glob.glob(pattern, recursive=True)
        if hits:
            return hits[0]
    raise SystemExit("ไม่มีฟอนต์ไทย — รันใน docker (ติดตั้ง fonts-thai-tlwg แล้ว)")


def fmt_date(when: datetime, style: str) -> str:
    be = when.year + 543
    if style == "th2":
        return f"{when.day} {TH_MONTHS[when.month - 1]} {be % 100:02d} {when:%H:%M} น."
    if style == "th4":
        return f"{when.day} {TH_MONTHS[when.month - 1]} {be} - {when:%H:%M}"
    if style == "en":
        return f"{when.day} {EN_MONTHS[when.month - 1]} {when.year}, {when:%H:%M}"
    return f"{when.day:02d}/{when.month:02d}/{be} {when:%H:%M}"


def render(bank: BankStyle, to_bank: BankStyle, amount: Decimal, when: datetime, sender: str,
           receiver: str, qr_text: str | None, font: str) -> np.ndarray:
    w, h, fs = 720, 1280, 34
    img = Image.new("RGB", (w, h), (250, 250, 248))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, 140], fill=bank.color)
    head_fill = "black" if sum(bank.color) > 500 else "white"
    d.text((40, 40), "โอนเงินสำเร็จ", font=ImageFont.truetype(font, fs + 8), fill=head_fill)
    body = ImageFont.truetype(font, fs)
    lines = [fmt_date(when, bank.date_style), sender, bank.thai, "xxx-x-x1234-x", receiver, to_bank.thai,
             "xxx-x-x5678-x", bank.amount_word, f"{amount:,.2f} บาท", "ค่าธรรมเนียม:", "0.00 บาท"]
    y = 190
    for line in lines:
        d.text((40, y), line, font=body, fill=(30, 30, 30))
        y += fs + 26
    bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    if qr_text:
        qr = cv2.QRCodeEncoder.create().encode(qr_text)
        qr = cv2.resize(qr, None, fx=5, fy=5, interpolation=cv2.INTER_NEAREST)
        qr = cv2.cvtColor(cv2.copyMakeBorder(qr, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=255), cv2.COLOR_GRAY2BGR)
        qh, qw = qr.shape[:2]
        bgr[h - qh - 30 : h - 30, w - qw - 30 : w - 30] = qr
    return bgr


def save_jpeg(img: np.ndarray, path: Path, quality: int) -> None:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    path.write_bytes(buf.tobytes())


def make(out: Path, per_bank: int, seed: int) -> int:
    rng = random.Random(seed)
    font = font_path()
    images = out / "images"
    images.mkdir(parents=True, exist_ok=True)
    rows: list[list[str]] = []
    start = datetime(2026, 11, 1, 8, 0)

    for bank in BANKS:
        for i in range(per_bank):
            to_bank = rng.choice([b for b in BANKS if b is not bank])
            amount = Decimal(rng.choice([rng.randint(20, 999), rng.randint(1000, 99999)])) + Decimal(rng.choice([0, 50, 25])) / 100
            when = start + timedelta(minutes=rng.randint(0, 60 * 24 * 20))
            ref = "".join(rng.choices(string.digits, k=12)) + "".join(rng.choices(string.ascii_uppercase + string.digits, k=rng.randint(8, 13)))
            sender = f"นาย {rng.choice(FIRST)} {rng.choice(LAST)}"
            receiver = f"นาง {rng.choice(FIRST)} {rng.choice(LAST)}"
            split = rng.choices(["train", "val", "test"], weights=[60, 20, 20])[0]
            payload = build_slip_payload(ref, bank_code=CODE_OF[bank.name])
            has_qr = i != 0                       # ใบแรกของทุกธนาคาร: ไม่มี QR (เหมือนครอปออก)
            quality = 45 if i == 1 else 85        # ใบที่สอง: JPEG คุณภาพต่ำ
            name = f"{bank.name.lower()}_{i:03d}.jpg"
            save_jpeg(render(bank, to_bank, amount, when, sender, receiver, payload if has_qr else None, font),
                      images / name, quality)
            label = [bank.name, ref, f"{amount:.2f}", when.strftime("%Y-%m-%d %H:%M"), split]
            rows.append([name, *label, "0", "", ""])

            if has_qr and i % 2 == 0:  # บางใบมีสลิปปลอม 2 แบบ
                bad = ref[:-1] + ("0" if ref[-1] != "0" else "1")
                tampered = payload.replace(ref, bad)  # แก้เลขใน QR แต่ไม่คำนวณ CRC ใหม่
                fake = f"{bank.name.lower()}_{i:03d}_qr_edit.jpg"
                save_jpeg(render(bank, to_bank, amount, when, sender, receiver, tampered, font), images / fake, 85)
                rows.append([fake, *label, "1", "qr_edit", name])

                fake = f"{bank.name.lower()}_{i:03d}_amount_edit.jpg"
                save_jpeg(render(bank, to_bank, amount * 10, when, sender, receiver, payload, font), images / fake, 85)
                rows.append([fake, *label, "1", "amount_edit", name])

    with open(out / "labels.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "bank", "trans_ref", "amount", "datetime", "split", "is_fake", "fake_type", "source_file"])
        w.writerows(rows)
    (out / "README.txt").write_text(
        "ชุดสลิปจำลอง (SYNTHETIC) สร้างโดย scripts/make_sample_dataset.py\n"
        "ใช้ลองระบบเท่านั้น ห้ามใช้ตัวเลขจากชุดนี้ในรายงานผล\n", encoding="utf-8")
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="สร้างชุดสลิปจำลองสำหรับลอง eval_vision.py")
    ap.add_argument("--out", type=Path, default=Path("eval_out/sample_dataset"))
    ap.add_argument("--per-bank", type=int, default=6, help="สลิปจริงจำลองต่อธนาคาร (ค่าเริ่มต้น 6)")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)
    n = make(args.out, args.per_bank, args.seed)
    print(f"สร้าง {n} รูปที่ {args.out} (ชุดจำลอง ห้ามใช้ตัวเลขในรายงาน)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
