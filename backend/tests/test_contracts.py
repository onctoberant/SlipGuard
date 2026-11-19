from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.core.contracts import SlipData

BKK = timezone(timedelta(hours=7))


def test_old_code_still_works():
    # โค้ดเดิมที่ส่งแค่ 3 ช่อง ต้องใช้ได้เหมือนเดิม
    slip = SlipData(trans_ref="REF001", bank="KBANK", amount=Decimal("350.00"))
    assert slip.amount == Decimal("350.00")


def test_new_fields_default_to_none():
    slip = SlipData(trans_ref="REF001")
    assert slip.transferred_at is None
    assert slip.qr_payload is None


def test_new_fields_can_be_set():
    slip = SlipData(
        trans_ref="REF001",
        transferred_at=datetime(2026, 11, 20, 14, 5, tzinfo=BKK),
        qr_payload="004100060000010103004022501571234",
    )
    assert slip.transferred_at.hour == 14
    assert slip.qr_payload.startswith("0041")

#ส่งวันเวลามาเป็นข้อความ (เช่นได้มาจาก API) pydantic แปลงเป็นวันเวลาให้เอง
def test_transferred_at_accepts_iso_text():
    slip = SlipData(transferred_at="2026-11-20T14:05:00+07:00")
    assert slip.transferred_at == datetime(2026, 11, 20, 14, 5, tzinfo=BKK)