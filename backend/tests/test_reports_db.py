"""เทสต์ summarize() ที่อ่านจากตาราง slips จริง (ใช้ SQLite ในหน่วยความจำ ไม่ต้องใช้ docker)"""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.store import summarize
from app.verify.models import Base, Slip

UTC = timezone.utc
DAY = date(2026, 11, 18)


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


_counter = 0


def add(session, *, amount="100.00", verdict="passed", at, shop_id="shop-1", merchant_verdict=None):
    """เพิ่มสลิป 1 ใบ · at = เวลาแบบ UTC"""
    global _counter
    _counter += 1
    session.add(
        Slip(
            shop_id=shop_id,
            line_user_id="U1",
            line_message_id=f"M{_counter}",
            trans_ref=f"REF{_counter}",
            bank="KBANK",
            amount=Decimal(amount) if amount is not None else None,
            verdict=verdict,
            fraud_score=0,
            received_at=at,
            merchant_verdict=merchant_verdict,
        )
    )
    session.flush()


def test_day_counts_only_passed_slips_of_this_shop(session):
    add(session, amount="100.00", at=datetime(2026, 11, 18, 3, 0, tzinfo=UTC))  # 10:00 ไทย
    add(session, amount="250.00", at=datetime(2026, 11, 18, 5, 0, tzinfo=UTC))
    add(session, amount="999.00", verdict="suspicious", at=datetime(2026, 11, 18, 6, 0, tzinfo=UTC))
    add(session, amount="500.00", shop_id="shop-2", at=datetime(2026, 11, 18, 6, 0, tzinfo=UTC))

    r = summarize(session, "shop-1", "day", today=DAY)
    assert r["total_amount"] == "350.00"
    assert r["slip_count"] == 2
    assert r["status_counts"] == {"passed": 2, "suspicious": 1, "failed": 0}


def test_day_is_cut_by_thai_time(session):
    # 17:30 UTC วันที่ 17 = 00:30 ไทยวันที่ 18 → นับเป็นวันที่ 18
    add(session, amount="40.00", at=datetime(2026, 11, 17, 17, 30, tzinfo=UTC))
    # 16:59 UTC วันที่ 17 = 23:59 ไทยวันที่ 17 → ไม่นับ
    add(session, amount="60.00", at=datetime(2026, 11, 17, 16, 59, tzinfo=UTC))

    assert summarize(session, "shop-1", "day", today=DAY)["total_amount"] == "40.00"


def test_month_and_year(session):
    add(session, amount="100.00", at=datetime(2026, 11, 1, 3, 0, tzinfo=UTC))
    add(session, amount="200.00", at=datetime(2026, 11, 30, 3, 0, tzinfo=UTC))
    add(session, amount="400.00", at=datetime(2026, 2, 1, 3, 0, tzinfo=UTC))
    add(session, amount="800.00", at=datetime(2025, 12, 31, 3, 0, tzinfo=UTC))

    assert summarize(session, "shop-1", "month", today=DAY)["total_amount"] == "300.00"
    assert summarize(session, "shop-1", "year", today=DAY)["total_amount"] == "700.00"


def test_merchant_review_overrides_system_verdict(session):
    # ระบบให้ ⚠️ แต่แม่ค้าเช็กแอปธนาคารแล้วกดว่าผ่าน → นับยอด
    add(session, amount="300.00", verdict="suspicious", merchant_verdict="passed",
        at=datetime(2026, 11, 18, 3, 0, tzinfo=UTC))
    # ระบบให้ผ่าน แต่แม่ค้ากดว่าไม่ผ่าน → ไม่นับยอด
    add(session, amount="700.00", verdict="passed", merchant_verdict="failed",
        at=datetime(2026, 11, 18, 4, 0, tzinfo=UTC))

    r = summarize(session, "shop-1", "day", today=DAY)
    assert r["total_amount"] == "300.00"
    assert r["status_counts"] == {"passed": 1, "suspicious": 0, "failed": 1}


def test_passed_slip_without_amount_counts_as_zero(session):
    add(session, amount=None, at=datetime(2026, 11, 18, 3, 0, tzinfo=UTC))

    r = summarize(session, "shop-1", "day", today=DAY)
    assert r["slip_count"] == 1
    assert r["total_amount"] == "0.00"


def test_empty_shop_gives_zero(session):
    r = summarize(session, "shop-1", "day", today=DAY)
    assert r["total_amount"] == "0.00"
    assert r["slip_count"] == 0
    assert len(r["series"]) == 24
