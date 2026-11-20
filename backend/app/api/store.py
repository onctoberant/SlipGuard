"""อ่านสลิปจากตาราง slips (ของวี) มาสรุปยอด (แอ๊น)

ไฟล์นี้เป็นส่วนเดียวของ app/api/ ที่คุยกับฐานข้อมูล ส่วนการคำนวณอยู่ใน summary.py

summarize() คือฟังก์ชันที่แพรวเรียกตอนแม่ค้ากด "ยอดวันนี้ / ยอดเดือนนี้ / ยอดปีนี้" ใน LINE:

    from app.api.store import summarize
    from app.api.summary import summary_message

    with Session(get_engine()) as session:
        result = summarize(session, shop.id, "day")
    reply(summary_message(result))

กติกาที่ต่างจากข้อมูลตัวอย่าง:
- ถ้าแม่ค้ากดตรวจเองแล้ว (merchant_verdict) ใช้ผลของแม่ค้าแทนผลของระบบ
- สลิปที่อ่านยอดไม่ได้ (amount เป็น NULL) นับจำนวนสลิป แต่ยอดเงินนับเป็น 0
- เวลาใช้ received_at (เวลาที่ระบบได้รับสลิป) ไม่ใช่เวลาโอนในสลิป
  เพราะเวลาในสลิปมาจาก OCR ซึ่งอาจอ่านผิด/ถูกแก้ได้ ส่วน received_at ระบบเป็นคนใส่เอง
"""

from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.summary import BKK, SlipRecord, build_summary, period_range
from app.core.contracts import Verdict
from app.verify.models import Slip

# คำที่แพรวส่งมา ("day") แปลงเป็นโหมดของ API ("daily") จะได้ใช้ฟังก์ชันชุดเดียวกัน
Period = Literal["day", "month", "year"]
PERIOD_TO_MODE = {"day": "daily", "month": "monthly", "year": "yearly"}


def _utc_midnight(day: date) -> datetime:
    """เที่ยงคืนเวลาไทยของวันนั้น แปลงเป็น UTC (ฐานข้อมูลเทียบเวลาแบบ UTC)

    เช่น 18 พ.ย. 00:00 เวลาไทย = 17 พ.ย. 17:00 UTC
    """
    return datetime.combine(day, time.min, BKK).astimezone(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    """ใส่ timezone ให้เวลาจากฐานข้อมูล

    Postgres คืนเวลาที่มี timezone อยู่แล้ว แต่ SQLite (ใช้ในเทสต์) คืนเวลาไม่มี timezone
    ซึ่งจริงๆ เป็น UTC → ใส่ UTC ให้ ไม่งั้น astimezone() จะเข้าใจผิดว่าเป็นเวลาเครื่อง
    """
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _final_verdict(slip: Slip) -> str:
    """ผลสุดท้ายของสลิป: แม่ค้ากดตรวจเองแล้วใช้ผลของแม่ค้า ไม่งั้นใช้ผลของระบบ"""
    return slip.merchant_verdict or slip.verdict


def to_record(slip: Slip) -> SlipRecord:
    """แปลงแถวในตาราง slips → SlipRecord ที่ summary.py ใช้คำนวณ"""
    return SlipRecord(
        trans_ref=slip.trans_ref or "",  # NULL → ข้อความว่าง
        bank=slip.bank or "",
        amount=slip.amount if slip.amount is not None else Decimal("0"),  # อ่านยอดไม่ได้ = 0
        verdict=Verdict(_final_verdict(slip)),
        created_at=_as_utc(slip.received_at),
    )


def load_slips(session: Session, shop_id: str, start: date, end: date) -> list[SlipRecord]:
    """สลิปของร้านนี้ที่ได้รับตั้งแต่ start ถึงก่อน end (ตัดวันตามเวลาไทย)

    กรองในฐานข้อมูลเลย (WHERE) ไม่ดึงทั้งตารางมากรองใน Python
    และมี index ix_slips_shop_received (shop_id, received_at) ของวีช่วยให้ query เร็ว
    """
    rows = session.scalars(
        select(Slip).where(
            Slip.shop_id == shop_id,
            Slip.received_at >= _utc_midnight(start),
            Slip.received_at < _utc_midnight(end),
        )
    )
    return [to_record(row) for row in rows]


def summarize(session: Session, shop_id: str, period: Period, today: date | None = None) -> dict:
    """ยอดวันนี้ / เดือนนี้ / ปีนี้ ของร้าน (ฟังก์ชันที่ตกลงกับแพรวไว้)

    คืน dict เดียวกับ API: total_amount (ข้อความ เช่น "3098.00"), slip_count (สลิปที่ผ่าน),
    status_counts, series · today ใส่ได้ตอนเทสต์ ไม่ใส่ = วันนี้ตามเวลาไทย
    """
    mode = PERIOD_TO_MODE[period]
    ref = today or datetime.now(BKK).date()
    start, end = period_range(mode, ref)
    return build_summary(load_slips(session, shop_id, start, end), mode, start, end)


def recent_item(slip: Slip) -> dict:
    """แปลงแถวในตาราง slips → 1 แถวในตาราง "สลิปล่าสุด" บนหน้าเว็บ

    ไม่ส่ง line_user_id / เลขอ้างอิงเต็มออกไป เพราะหน้าเว็บไม่ได้ใช้ (ส่งเท่าที่จำเป็น)
    """
    return {
        # เวลาไทยแบบ ISO เช่น "2026-11-19T21:05+07:00" หน้าเว็บเอาไปจัดรูปแบบต่อ
        "received_at": _as_utc(slip.received_at).astimezone(BKK).isoformat(timespec="minutes"),
        "bank": slip.bank,  # อาจเป็น None ถ้า OCR อ่านไม่ได้
        "amount": f"{slip.amount:.2f}" if slip.amount is not None else None,
        "verdict": _final_verdict(slip),
        "fraud_score": slip.fraud_score,
        "reasons": list(slip.reasons or []),  # เหตุผลจาก CheckResult เช่น "สลิปนี้ถูกใช้ไปแล้ว"
        "reviewed": slip.merchant_verdict is not None,  # แม่ค้ากดตรวจเองแล้วหรือยัง
    }


def load_recent(session: Session, shop_id: str, limit: int = 10) -> list[dict]:
    """สลิปล่าสุดของร้าน เรียงจากใหม่ไปเก่า (ใช้ตอน demo: ส่งสลิปใน LINE แล้วเห็นขึ้นบนเว็บ)"""
    rows = session.scalars(
        select(Slip)
        .where(Slip.shop_id == shop_id)
        # id ช่วยเรียงกรณีเวลาเท่ากันเป๊ะ ผลจะได้ออกมาลำดับเดิมทุกครั้ง
        .order_by(Slip.received_at.desc(), Slip.id.desc())
        .limit(limit)
    )
    return [recent_item(row) for row in rows]
