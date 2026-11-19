"""L3: อ่านตัวหนังสือบนสลิป (OCR) → ยอดเงิน, วันเวลาโอน, ธนาคารผู้โอน

ใช้ Tesseract (ภาษา tha+eng) อ่านทั้งรูปเป็นข้อความ แล้วใช้กฎ (regex + คำสำคัญ)
ดึงค่าที่ต้องการออกมา แยกเป็น 2 ส่วนเพื่อให้ทดสอบง่าย:
- `ocr_text(image)`      รูป → ข้อความ (ต้องมี tesseract ในเครื่อง / ใน docker)
- `parse_slip_text(text)` ข้อความ → OCRFields (เป็นฟังก์ชันล้วน ไม่ต้องใช้ tesseract)

ฟังก์ชันที่ส่วนอื่นเรียกใช้:
- `check_ocr(image)` → (LayerResult "L3_ocr", SlipData) ตาม contracts.py
- `read_slip_text(image)` → OCRResult รายละเอียดเต็ม (ไม่ throw)

วันเวลาโอนส่งต่อใน `SlipData.transferred_at` (ไม่มีเขตเวลา = เวลาไทย) ให้ L7 เช็กสลิปเก่า
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import Enum

import cv2
import numpy as np

from app.core.contracts import LayerResult, SlipData
from app.vision.precheck import ImageInput, load_image

TESSERACT_LANG = "tha+eng"
TESSERACT_CONFIG = "--psm 4"  # คอลัมน์เดียว ขนาดตัวอักษรหลายขนาด (แบบหน้าสลิป)
MIN_TEXT_CHARS = 15            # อ่านได้น้อยกว่านี้ถือว่าอ่านไม่ออก


class OCRStatus(str, Enum):
    OK = "ok"                    # อ่านยอดเงินได้
    NO_AMOUNT = "no_amount"      # อ่านตัวหนังสือได้ แต่หายอดเงินไม่เจอ
    NO_TEXT = "no_text"          # แทบอ่านอะไรไม่ได้ (รูปเบลอ / ไม่ใช่สลิป)
    INVALID_IMAGE = "invalid_image"
    ENGINE_ERROR = "engine_error"  # ไม่มี tesseract หรือ tesseract พัง


@dataclass(frozen=True)
class OCRFields:
    amount: Decimal | None = None
    transferred_at: datetime | None = None
    bank: str | None = None      # ชื่อย่อแบบเดียวกับ qr.BANK_CODES เช่น "KBANK"


@dataclass(frozen=True)
class OCRResult:
    status: OCRStatus
    fields: OCRFields = field(default_factory=OCRFields)
    text: str = ""
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status is OCRStatus.OK


# ---------------------------------------------------------------- text normalize


def normalize(text: str) -> str:
    """แก้รูปแบบที่ OCR ภาษาไทยชอบให้ผิด ก่อนเอาไปจับ regex"""
    text = text.replace("ํา", "ำ")  # ํ + า → ำ  (จํานวน → จำนวน)
    text = text.replace(" ", " ")
    # "1, 250.00" / "1 ,250. 00" → "1,250.00"
    text = re.sub(r"(?<=\d)\s*([,.])\s*(?=\d)", r"\1", text)
    return text


# ---------------------------------------------------------------- amount

_MONEY = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)\.(\d{2})(?![\d])")
_AMOUNT_KEYWORDS = re.compile(r"จำนวน|ยอดเงิน|ยอดโอน|amount", re.IGNORECASE)
_FEE_KEYWORDS = re.compile(r"ค่าธรรมเนียม|fee", re.IGNORECASE)
_CURRENCY = re.compile(r"บาท|THB|฿", re.IGNORECASE)


def _money_in(line: str) -> Decimal | None:
    m = _MONEY.search(line)
    if not m:
        return None
    try:
        return Decimal(m.group(1).replace(",", "") + "." + m.group(2))
    except InvalidOperation:
        return None


def parse_amount(text: str) -> Decimal | None:
    """หายอดโอน: 1) บรรทัดที่มีคำว่า จำนวน/Amount (หรือบรรทัดถัดไป)
    2) ถ้าไม่เจอ ใช้ตัวเลขทศนิยม 2 ตำแหน่งที่ตามด้วย บาท/THB ตัวแรก
    ข้ามบรรทัดค่าธรรมเนียมเสมอ"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for i, ln in enumerate(lines):
        if _AMOUNT_KEYWORDS.search(ln) and not _FEE_KEYWORDS.search(ln):
            for j in range(i, min(i + 3, len(lines))):  # เลขอยู่บรรทัดเดียวกันหรือ 1–2 บรรทัดถัดไป
                if j > i and _FEE_KEYWORDS.search(lines[j]):
                    break  # เลยไปถึงบรรทัดค่าธรรมเนียมแล้ว
                value = _money_in(lines[j])
                if value is not None:
                    return value
    for i, ln in enumerate(lines):
        if _FEE_KEYWORDS.search(ln) or (i > 0 and _FEE_KEYWORDS.search(lines[i - 1])):
            continue
        if _CURRENCY.search(ln):
            value = _money_in(ln)
            if value is not None:
                return value
    return None


# ---------------------------------------------------------------- datetime

_TH_MONTHS = {
    "มค": 1, "มกราคม": 1, "กพ": 2, "กุมภาพันธ์": 2, "มีค": 3, "มีนาคม": 3,
    "เมย": 4, "เมษายน": 4, "พค": 5, "พฤษภาคม": 5, "มิย": 6, "มิถุนายน": 6,
    "กค": 7, "กรกฎาคม": 7, "สค": 8, "สิงหาคม": 8, "กย": 9, "กันยายน": 9,
    "ตค": 10, "ตุลาคม": 10, "พย": 11, "พฤศจิกายน": 11, "ธค": 12, "ธันวาคม": 12,
}
_EN_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

_TIME = r"[\s,\-–]*(?:เวลา\s*)?(?P<H>\d{1,2})[:.](?P<M>\d{2})(?::(?P<S>\d{2}))?"
# 18 พ.ย. 69 14:32 / 18 พ. ย. 2569 - 14:32 / 18 Nov 2026, 14:32
_DATE_TIME = re.compile(
    r"(?P<d>\d{1,2})\s*(?P<m>[ก-๙.](?:[ก-๙.]|\s(?=[ก-๙.])){1,13}|[A-Za-z]{3,9})\.?\s*"
    r"(?P<y>\d{4}|\d{2})(?!\d)" + _TIME
)
# 18/11/2569 14:32 / 18-11-26 14:32
_NUM_DATE_TIME = re.compile(r"(?P<d>\d{1,2})[/\-](?P<mo>\d{1,2})[/\-](?P<y>\d{4}|\d{2})(?!\d)" + _TIME)


# OCR ภาษาไทยชอบแทรกสระ/วรรณยุกต์เกิน เช่น "พ.ย." → "พ.ุย." จึงเทียบแบบตัดสระบน-ล่าง/วรรณยุกต์ออกด้วย
# แต่ "ม.ค." กับ "มี.ค." ตัดแล้วเหลือ "มค" เหมือนกัน → แบบนี้ไม่เดา (เก็บเป็น None)
_TH_MARKS = re.compile("[ัิ-ฺ็-๎]")
_TH_SKELETON: dict[str, int | None] = {}
for _name, _num in _TH_MONTHS.items():
    _sk = _TH_MARKS.sub("", _name)
    _TH_SKELETON[_sk] = _num if _TH_SKELETON.get(_sk, _num) == _num else None


def _month(token: str) -> tuple[int, bool] | None:
    """คืน (เดือน, เป็นเดือนภาษาไทยไหม)"""
    th = token.replace(".", "").replace(" ", "")
    if th in _TH_MONTHS:
        return _TH_MONTHS[th], True
    skeleton = _TH_SKELETON.get(_TH_MARKS.sub("", th))
    if skeleton is not None:
        return skeleton, True
    en = token[:3].lower()
    if en in _EN_MONTHS:
        return _EN_MONTHS[en], False
    return None


def _year(raw: str, thai: bool) -> int:
    y = int(raw)
    if len(raw) == 2:
        # สลิปไทยใช้ พ.ศ. 2 หลัก (69 = 2569), สลิปอังกฤษใช้ ค.ศ. 2 หลัก (26 = 2026)
        # ปี 2 หลัก ≥ 60 ถือเป็น พ.ศ. เสมอ (ค.ศ. 2060 ยังไม่มีสลิป)
        return 2500 + y - 543 if (thai or y >= 60) else 2000 + y
    return y - 543 if y > 2400 else y


def _build(year: int, month: int, m: re.Match) -> datetime | None:
    try:
        return datetime(year, month, int(m.group("d")), int(m.group("H")), int(m.group("M")), int(m.group("S") or 0))
    except ValueError:  # วันที่เป็นไปไม่ได้ เช่น 31 ก.พ. (OCR อ่านผิด)
        return None


def parse_datetime(text: str) -> datetime | None:
    for m in _DATE_TIME.finditer(text):
        month = _month(m.group("m"))
        if month and (dt := _build(_year(m.group("y"), month[1]), month[0], m)):
            return dt
    for m in _NUM_DATE_TIME.finditer(text):
        if dt := _build(_year(m.group("y"), thai=False), int(m.group("mo")), m):
            return dt
    return None


# ---------------------------------------------------------------- bank

# คำที่บอกธนาคาร (เทียบแบบไม่สนตัวพิมพ์ ตัดช่องว่าง) ชื่อย่อตรงกับ qr.BANK_CODES
_BANK_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("KBANK", ("กสิกร", "kplus", "kbank", "kasikorn")),
    ("SCB", ("ไทยพาณิชย์", "scbeasy", "scb")),
    ("BBL", ("กรุงเทพ", "bualuang", "bangkokbank")),
    ("KTB", ("กรุงไทย", "krungthai", "ktb")),
    ("BAY", ("กรุงศรี", "krungsri")),
    ("TTB", ("ทหารไทยธนชาต", "ทีทีบี", "ttb")),
    ("GSB", ("ออมสิน", "mymo", "gsb")),
    ("BAAC", ("ธ.ก.ส", "ธกส", "baac")),
    ("KKP", ("เกียรตินาคิน", "kkp")),
    ("CIMBT", ("ซีไอเอ็มบี", "cimb")),
    ("UOBT", ("ยูโอบี", "uob")),
    ("LHB", ("แลนด์แอนด์เฮ้าส์", "lhbank")),
    ("GHB", ("อาคารสงเคราะห์", "ghbank")),
    ("TISCO", ("ทิสโก้", "tisco")),
]


def parse_bank(text: str) -> str | None:
    """ธนาคารผู้โอน = ชื่อธนาคารที่เจอ "ก่อน" ในสลิป (ผู้โอนมักอยู่บนผู้รับ)
    ข้อจำกัด: ถ้าสลิปเขียนผู้รับก่อน จะได้ธนาคารผู้รับ → วัดผลใน eval_vision"""
    flat = re.sub(r"\s+", "", text).lower()
    best: tuple[int, str] | None = None
    for bank, words in _BANK_KEYWORDS:
        for w in words:
            pos = flat.find(w)
            if pos >= 0 and (best is None or pos < best[0]):
                best = (pos, bank)
    return best[1] if best else None


def parse_slip_text(text: str) -> OCRFields:
    text = normalize(text)
    return OCRFields(
        amount=parse_amount(text),
        transferred_at=parse_datetime(text),
        bank=parse_bank(text),
    )


# ---------------------------------------------------------------- OCR engine


def _prepare(img: np.ndarray) -> np.ndarray:
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    if min(h, w) < 700:  # ตัวหนังสือเล็กเกินไป tesseract อ่านพลาดเยอะ
        gray = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    return gray


def ocr_text(img: np.ndarray) -> str:
    import pytesseract  # import ตรงนี้ ให้ส่วนอื่นของระบบรันได้แม้ไม่มี pytesseract

    return pytesseract.image_to_string(_prepare(img), lang=TESSERACT_LANG, config=TESSERACT_CONFIG)


def read_slip_text(image: ImageInput) -> OCRResult:
    """ฟังก์ชันหลักของ L3: รับรูปสลิป คืน OCRResult (ไม่ throw)"""
    img = load_image(image)
    if img is None:
        return OCRResult(OCRStatus.INVALID_IMAGE)

    start = time.perf_counter()
    try:
        text = ocr_text(img)
    except Exception as e:  # noqa: BLE001 — ไม่มี tesseract / ภาษา tha ไม่ได้ติดตั้ง / ฯลฯ
        return OCRResult(OCRStatus.ENGINE_ERROR, text=f"{type(e).__name__}: {e}")
    seconds = time.perf_counter() - start

    if len(re.sub(r"\s", "", text)) < MIN_TEXT_CHARS:
        return OCRResult(OCRStatus.NO_TEXT, text=text, seconds=seconds)
    fields = parse_slip_text(text)
    status = OCRStatus.OK if fields.amount is not None else OCRStatus.NO_AMOUNT
    return OCRResult(status, fields, text, seconds)


# ---------------------------------------------------------------- contracts

LAYER_NAME = "L3_ocr"

# L3 เป็นชั้น "อ่านข้อมูล" ไม่ใช่ชั้นจับของปลอม → ไม่มีกรณีไหนตัดสิน ❌ เอง
# อ่านยอดไม่ได้ = ⚠️ (risk 30) เพราะเทียบยอดกับธนาคาร (L6) ไม่ได้
_RISK: dict[OCRStatus, tuple[int, str]] = {
    OCRStatus.OK: (0, ""),
    OCRStatus.NO_AMOUNT: (30, "อ่านยอดเงินบนสลิปไม่ได้"),
    OCRStatus.NO_TEXT: (30, "อ่านตัวหนังสือบนสลิปไม่ได้ (รูปไม่ชัดหรือไม่ใช่สลิป)"),
    OCRStatus.INVALID_IMAGE: (30, "เปิดรูปไม่ได้"),
    OCRStatus.ENGINE_ERROR: (30, "ระบบอ่านตัวหนังสือขัดข้อง"),
}


def to_contract(result: OCRResult) -> tuple[LayerResult, SlipData]:
    risk, reason = _RISK[result.status]
    layer = LayerResult(layer=LAYER_NAME, passed=result.ok, risk=risk, reason=reason)
    f = result.fields
    # transferred_at ไม่มีเขตเวลา = เวลาไทย (verify/age.py ใส่เขตเวลาให้เอง)
    return layer, SlipData(amount=f.amount, bank=f.bank, transferred_at=f.transferred_at)


def check_ocr(image: ImageInput) -> tuple[LayerResult, SlipData]:
    """L3 สำหรับ pipeline: รับรูป คืนผลชั้น L3 + ยอดเงิน/ธนาคารที่อ่านได้"""
    return to_contract(read_slip_text(image))
