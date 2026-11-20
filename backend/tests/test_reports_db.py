"""เทสต์ summarize() / load_recent() / seed_demo ที่อ่านเขียนตาราง slips จริง (แอ๊น)

ใช้ SQLite ในหน่วยความจำ ("sqlite://") แทน Postgres → ไม่ต้องเปิด docker ก็รันได้ และ CI รันได้
ข้อควรระวัง: SQLite เก็บเวลาแบบไม่มี timezone จึงใส่เวลาเป็น UTC ทุกครั้งในเทสต์นี้
"""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.api.seed_demo import DEMO_PREFIX, seed
from app.api.store import load_recent, summarize
from app.verify.models import Base, Slip

UTC = timezone.utc
DAY = date(2026, 11, 18)


@pytest.fixture
def session():
    """ฐานข้อมูลใหม่เอี่ยมทุกเทสต์ (สร้างตารางตาม models.py ของวี) แล้วทิ้งเมื่อเทสต์จบ"""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


_counter = 0  # ใช้สร้าง line_message_id / trans_ref ไม่ซ้ำกัน (ทั้งสองคอลัมน์มี unique)


def add(session, *, amount="100.00", verdict="passed", at, shop_id="shop-1", merchant_verdict=None,
        reasons=None):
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
            reasons=reasons or [],
            received_at=at,
            merchant_verdict=merchant_verdict,
        )
    )
    session.flush()  # ส่งเข้าฐานข้อมูลทันที (ยังไม่ commit) query ถัดไปจะเห็นแถวนี้


def test_day_counts_only_passed_slips_of_this_shop(session):
    add(session, amount="100.00", at=datetime(2026, 11, 18, 3, 0, tzinfo=UTC))  # 10:00 ไทย
    add(session, amount="250.00", at=datetime(2026, 11, 18, 5, 0, tzinfo=UTC))
    add(session, amount="999.00", verdict="suspicious", at=datetime(2026, 11, 18, 6, 0, tzinfo=UTC))
    add(session, amount="500.00", shop_id="shop-2", at=datetime(2026, 11, 18, 6, 0, tzinfo=UTC))  # ร้านอื่น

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
    add(session, amount="800.00", at=datetime(2025, 12, 31, 3, 0, tzinfo=UTC))  # ปีก่อน ไม่นับ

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
    # OCR อ่านยอดไม่ได้ (NULL) แต่ผ่าน → นับเป็น 1 ใบ ยอด 0
    add(session, amount=None, at=datetime(2026, 11, 18, 3, 0, tzinfo=UTC))

    r = summarize(session, "shop-1", "day", today=DAY)
    assert r["slip_count"] == 1
    assert r["total_amount"] == "0.00"


def test_empty_shop_gives_zero(session):
    # ร้านยังไม่มีสลิปเลย → ยอด 0 แต่กราฟยังมีครบ 24 ช่อง
    r = summarize(session, "shop-1", "day", today=DAY)
    assert r["total_amount"] == "0.00"
    assert r["slip_count"] == 0
    assert len(r["series"]) == 24


def test_load_recent_newest_first_thai_time_and_shop_only(session):
    add(session, amount="100.00", at=datetime(2026, 11, 18, 3, 0, tzinfo=UTC))
    add(session, amount="250.00", verdict="failed", reasons=["สลิปนี้ถูกใช้ไปแล้ว"],
        at=datetime(2026, 11, 18, 5, 0, tzinfo=UTC))
    add(session, amount="999.00", shop_id="shop-2", at=datetime(2026, 11, 18, 6, 0, tzinfo=UTC))

    items = load_recent(session, "shop-1", limit=10)
    assert [i["amount"] for i in items] == ["250.00", "100.00"]  # ใหม่ก่อน, ไม่มีของร้านอื่น
    assert items[0]["received_at"] == "2026-11-18T12:00+07:00"   # 05:00 UTC = 12:00 ไทย
    assert items[0]["verdict"] == "failed"
    assert items[0]["reasons"] == ["สลิปนี้ถูกใช้ไปแล้ว"]
    assert load_recent(session, "shop-1", limit=1)[0]["amount"] == "250.00"  # limit ใช้ได้


def test_load_recent_uses_merchant_verdict(session):
    add(session, verdict="suspicious", merchant_verdict="passed", at=datetime(2026, 11, 18, 3, 0, tzinfo=UTC))
    item = load_recent(session, "shop-1")[0]
    assert item["verdict"] == "passed"
    assert item["reviewed"] is True


def _count(session):
    """นับแถวทั้งหมดในตาราง slips"""
    return session.scalar(select(func.count()).select_from(Slip))


def test_seed_demo_is_repeatable_and_keeps_real_slips(session):
    # สลิปจริง 1 ใบ (line_message_id ไม่ได้ขึ้นต้นด้วย DEMO-) ต้องไม่โดนลบ
    add(session, at=datetime(2026, 11, 18, 3, 0, tzinfo=UTC))

    _, added = seed(session, "shop-1", days=10)
    assert added > 0
    assert _count(session) == added + 1

    # รันซ้ำ: ลบของเก่าก่อนใส่ใหม่ → จำนวนเท่าเดิม ไม่ซ้ำ
    removed, added_again = seed(session, "shop-1", days=10)
    assert removed == added
    assert _count(session) == added_again + 1

    # --clear: เหลือแค่สลิปจริง
    seed(session, "shop-1", days=10, clear_only=True)
    assert _count(session) == 1
    assert not session.scalar(select(Slip).where(Slip.line_message_id.like(f"{DEMO_PREFIX}%")))


def test_line_summary_command_reads_real_db(session):
    """คำสั่ง "ยอดวันนี้" ใน LINE (webhook.summary_text ของแพรว) ต้องเรียก summarize() ของแอ๊นได้จริง

    กันพังซ้ำแบบเดิม: webhook เคย import summarize จาก app.api.summary (ไฟล์ผิด)
    → except กลืน error เงียบ → แม่ค้าได้ "ยังดูยอดไม่ได้" ทุกครั้ง
    เทสต์ของ webhook ใช้ summary_text ปลอม จึงจับไม่ได้ เทสต์นี้ใช้ตาราง slips จริง (SQLite)
    """
    from app.line import webhook  # import ในเทสต์ จะได้ไม่โหลด LINE/vision ตอนเทสต์อื่นในไฟล์นี้

    add(session, amount="350.00", at=datetime.now(UTC))  # สลิปผ่าน 1 ใบ เวลาตอนนี้ (= วันนี้)

    text = webhook.summary_text(session, "shop-1", "day")
    assert "ยังดูยอดไม่ได้" not in text  # ไม่ตกไปทาง except
    assert "฿350.00 จาก 1 สลิปที่ผ่าน" in text
