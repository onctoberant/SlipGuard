"""อ่านสลิปจากตาราง slips (ของวี) มาสรุปยอด (แอ๊น)

summarize() คือฟังก์ชันที่แพรวเรียกตอนแม่ค้ากด "ยอดวันนี้ / ยอดเดือนนี้ / ยอดปีนี้" ใน LINE:

    with Session(get_engine()) as session:
        result = summarize(session, shop.id, "day")
    reply(summary_message(result))

กติกาที่ต่างจากข้อมูลตัวอย่าง:
- ถ้าแม่ค้ากดตรวจเองแล้ว (merchant_verdict) ใช้ผลของแม่ค้าแทนผลของระบบ
- สลิปที่อ่านยอดไม่ได้ (amount เป็น NULL) นับจำนวนสลิป แต่ยอดเงินนับเป็น 0
- เวลาใช้ received_at (เวลาที่ระบบได้รับสลิป) ไม่ใช่เวลาโอนในสลิป
"""

from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.summary import BKK, SlipRecord, build_summary, period_range
from app.core.contracts import Verdict
from app.verify.models import Slip

Period = Literal["day", "month", "year"]
PERIOD_TO_MODE = {"day": "daily", "month": "monthly", "year": "yearly"}


def _utc_midnight(day: date) -> datetime:
    """เที่ยงคืนเวลาไทยของวันนั้น แปลงเป็น UTC (ฐานข้อมูลเทียบเวลาแบบ UTC)"""
    return datetime.combine(day, time.min, BKK).astimezone(timezone.utc)


def to_record(slip: Slip) -> SlipRecord:
    received = slip.received_at
    if received.tzinfo is None:  # SQLite (ในเทสต์) คืนเวลาแบบไม่มี timezone ซึ่งเป็น UTC
        received = received.replace(tzinfo=timezone.utc)
    return SlipRecord(
        trans_ref=slip.trans_ref or "",
        bank=slip.bank or "",
        amount=slip.amount if slip.amount is not None else Decimal("0"),
        verdict=Verdict(slip.merchant_verdict or slip.verdict),
        created_at=received,
    )


def load_slips(session: Session, shop_id: str, start: date, end: date) -> list[SlipRecord]:
    """สลิปของร้านนี้ที่ได้รับตั้งแต่ start ถึงก่อน end (ตัดวันตามเวลาไทย)"""
    rows = session.scalars(
        select(Slip).where(
            Slip.shop_id == shop_id,
            Slip.received_at >= _utc_midnight(start),
            Slip.received_at < _utc_midnight(end),
        )
    )
    return [to_record(row) for row in rows]


def summarize(session: Session, shop_id: str, period: Period, today: date | None = None) -> dict:
    """ยอดวันนี้ / เดือนนี้ / ปีนี้ ของร้าน

    คืน dict เดียวกับ API: total_amount (ข้อความ เช่น "3098.00"), slip_count (สลิปที่ผ่าน),
    status_counts, series · today ใส่ได้ตอนเทสต์ ไม่ใส่ = วันนี้ตามเวลาไทย
    """
    mode = PERIOD_TO_MODE[period]
    ref = today or datetime.now(BKK).date()
    start, end = period_range(mode, ref)
    return build_summary(load_slips(session, shop_id, start, end), mode, start, end)
