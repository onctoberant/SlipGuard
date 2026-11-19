"""เทสต์ L3 OCR

- ส่วน parse_* ทดสอบกับข้อความล้วน รันได้ทุกที่ (รวม CI)
- ส่วนอ่านจากรูปต้องมี tesseract + ภาษาไทย (มีใน docker) ไม่มีจะ skip
"""

from datetime import datetime
from decimal import Decimal

import numpy as np
import pytest

from app.core.contracts import LayerResult, Verdict
from app.verify.scoring import decide
from app.vision import ocr
from app.vision.ocr import OCRStatus, check_ocr, normalize, parse_amount, parse_bank, parse_datetime, read_slip_text
from slip_fixtures import KBANK_LINES, render_slip, tesseract_thai_ready, to_jpeg

needs_tesseract = pytest.mark.skipif(not tesseract_thai_ready(), reason="ไม่มี tesseract ภาษาไทย (รันใน docker)")


# ------------------------------------------------------------ ยอดเงิน


@pytest.mark.parametrize(
    "text, expected",
    [
        ("จำนวน:\n1,250.00 บาท\nค่าธรรมเนียม:\n0.00 บาท", "1250.00"),
        ("จํานวน: 99.50 บาท", "99.50"),                      # ำ แบบแยกตัวที่ OCR ชอบให้
        ("จำนวนเงิน\n\n12,345,678.90", "12345678.90"),        # เลขอยู่ถัดไป 1 บรรทัด
        ("ค่าธรรมเนียม 10.00 บาท\nยอดโอน 500.00 บาท", "500.00"),  # ไม่เอาค่าธรรมเนียม
        ("Amount 1, 250. 00 THB", "1250.00"),                 # OCR ใส่ช่องว่างกลางตัวเลข
        ("โอนเงินสำเร็จ\n3,000.00 บาท", "3000.00"),           # ไม่มีคำว่าจำนวน → ใช้ตัวที่มี "บาท"
    ],
)
def test_parse_amount(text, expected):
    assert parse_amount(normalize(text)) == Decimal(expected)


@pytest.mark.parametrize(
    "text",
    [
        "จำนวน:\nค่าธรรมเนียม:\n0.00 บาท",   # มีแต่ค่าธรรมเนียม
        "เลขที่รายการ 016322143215",          # เลขไม่มีทศนิยม
        "",
    ],
)
def test_parse_amount_none(text):
    assert parse_amount(normalize(text)) is None


# ------------------------------------------------------------ วันเวลา


@pytest.mark.parametrize(
    "text, expected",
    [
        ("18 พ.ย. 69 14:32 น.", datetime(2026, 11, 18, 14, 32)),
        ("18 พ. ย. 2569 - 14:32:05", datetime(2026, 11, 18, 14, 32, 5)),
        ("1 มกราคม 2570 เวลา 09.05", datetime(2027, 1, 1, 9, 5)),
        ("18 Nov 2026, 14:32", datetime(2026, 11, 18, 14, 32)),
        ("18 Nov 26 14:32", datetime(2026, 11, 18, 14, 32)),
        ("18/11/2569 14:32", datetime(2026, 11, 18, 14, 32)),
    ],
)
def test_parse_datetime(text, expected):
    assert parse_datetime(normalize(text)) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("5 พ.ุย. 2569 - 09:31", datetime(2026, 11, 5, 9, 31)),   # OCR แทรกสระอุเกิน (เจอจากชุดจำลอง)
        ("7 มี.ค. 69 10:00", datetime(2026, 3, 7, 10, 0)),        # มี.ค. ยังเป็นมีนาคม
        ("7 ม.ค. 69 10:00", datetime(2026, 1, 7, 10, 0)),         # ม.ค. ยังเป็นมกราคม
    ],
)
def test_parse_datetime_tolerates_extra_marks(text, expected):
    assert parse_datetime(normalize(text)) == expected


def test_parse_datetime_does_not_guess_ambiguous_month():
    # "ม.ุค." ตัดสระแล้วเป็นได้ทั้ง ม.ค. และ มี.ค. → ไม่เดา
    assert parse_datetime("7 ม.ุค. 69 10:00") is None


def test_parse_datetime_skips_impossible_date():
    assert parse_datetime("31 ก.พ. 69 10:00") is None


# ------------------------------------------------------------ ธนาคาร


@pytest.mark.parametrize(
    "text, expected",
    [
        ("นาย ก\nธ.กสิกรไทย\nนาง ข\nธ.ไทยพาณิชย์", "KBANK"),   # เอาธนาคารที่เจอก่อน (ผู้โอน)
        ("SCB EASY\nโอนเงินสำเร็จ", "SCB"),
        ("Krungthai NEXT", "KTB"),
        ("ไม่มีชื่อธนาคาร", None),
    ],
)
def test_parse_bank(text, expected):
    assert parse_bank(text) == expected


# ------------------------------------------------------------ contracts (ไม่ต้องมี tesseract)


def test_engine_error_is_suspicious_not_crash(monkeypatch):
    def boom(_img):
        raise RuntimeError("tesseract not found")

    monkeypatch.setattr(ocr, "ocr_text", boom)
    res = read_slip_text(np.full((100, 100, 3), 255, np.uint8))
    assert res.status is OCRStatus.ENGINE_ERROR
    layer, data = check_ocr(np.full((100, 100, 3), 255, np.uint8))
    assert layer.layer == "L3_ocr" and not layer.passed and layer.risk == 30
    assert data.amount is None


def test_invalid_image():
    assert read_slip_text(b"not an image").status is OCRStatus.INVALID_IMAGE


@pytest.mark.parametrize("status", [s for s in OCRStatus if s is not OCRStatus.OK])
def test_failed_ocr_never_fails_by_itself(status):
    layer, _ = ocr.to_contract(ocr.OCRResult(status))
    # L3 อ่านไม่ได้ = ⚠️ เสมอ ไม่ใช่ ❌ แม้ L6 ยืนยันแล้วก็ยังไม่ให้ ✅
    l6 = LayerResult(layer="L6_transaction", passed=True)
    assert decide([layer, l6]).verdict is Verdict.SUSPICIOUS


# ------------------------------------------------------------ อ่านจากรูปจริงด้วย tesseract


@needs_tesseract
def test_read_rendered_kbank_slip():
    res = read_slip_text(to_jpeg(render_slip(KBANK_LINES)))
    assert res.status is OCRStatus.OK, res.text
    assert res.fields.amount == Decimal("1250.00")
    assert res.fields.transferred_at == datetime(2026, 11, 18, 14, 32)
    assert res.fields.bank == "KBANK"


@needs_tesseract
def test_check_ocr_fills_slip_data():
    layer, data = check_ocr(to_jpeg(render_slip(KBANK_LINES)))
    assert layer.passed and layer.risk == 0
    assert data.amount == Decimal("1250.00") and data.bank == "KBANK"
    assert data.transferred_at == datetime(2026, 11, 18, 14, 32)  # ส่งต่อให้ L7 สลิปเก่า


@needs_tesseract
def test_blank_image_is_no_text():
    res = read_slip_text(np.full((800, 600, 3), 255, np.uint8))
    assert res.status is OCRStatus.NO_TEXT
