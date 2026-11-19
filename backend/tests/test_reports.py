from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.api.sample_data import sample_slips
from app.api.summary import BKK, SlipRecord, build_summary, period_range, summary_message
from app.core.contracts import Verdict


def slip(amount, verdict, when):
    return SlipRecord(
        trans_ref=f"T{amount}{when:%H%M}",
        bank="KBANK",
        amount=Decimal(amount),
        verdict=verdict,
        created_at=when,
    )


DAY = date(2026, 11, 18)
SLIPS = [
    slip(100, Verdict.PASSED, datetime(2026, 11, 18, 9, 15, tzinfo=BKK)),
    slip(250, Verdict.PASSED, datetime(2026, 11, 18, 9, 40, tzinfo=BKK)),
    slip(999, Verdict.SUSPICIOUS, datetime(2026, 11, 18, 12, 0, tzinfo=BKK)),
    slip(500, Verdict.FAILED, datetime(2026, 11, 18, 20, 0, tzinfo=BKK)),
    slip(70, Verdict.PASSED, datetime(2026, 11, 3, 10, 0, tzinfo=BKK)),
    slip(30, Verdict.PASSED, datetime(2026, 2, 1, 10, 0, tzinfo=BKK)),
    slip(1000, Verdict.PASSED, datetime(2025, 12, 31, 23, 0, tzinfo=BKK)),
]


def run(mode, ref=DAY, start=None, end=None, slips=SLIPS):
    return build_summary(slips, mode, *period_range(mode, ref, start, end))


def test_daily_counts_only_passed_amount():
    s = run("daily")
    assert s["total_amount"] == "350.00"
    assert s["slip_count"] == 2
    assert s["status_counts"] == {"passed": 2, "suspicious": 1, "failed": 1}


def test_daily_series_by_hour():
    s = run("daily")
    assert len(s["series"]) == 24
    nine = next(b for b in s["series"] if b["label"] == "09:00")
    assert nine == {"label": "09:00", "amount": "350.00", "slip_count": 2}


def test_monthly_and_yearly():
    m = run("monthly")
    assert m["total_amount"] == "420.00"
    assert len(m["series"]) == 30
    assert (m["start"], m["end"]) == ("2026-11-01", "2026-11-30")

    y = run("yearly")
    assert y["total_amount"] == "450.00"  # ไม่รวมสลิปปี 2025
    assert [b["label"] for b in y["series"]][:2] == ["2026-01", "2026-02"]


def test_december_rolls_into_next_year():
    assert period_range("monthly", date(2026, 12, 15)) == (date(2026, 12, 1), date(2027, 1, 1))


def test_day_is_cut_by_thai_time_not_utc():
    # 17:30 UTC วันที่ 18 = 00:30 เวลาไทยวันที่ 19
    late = slip(40, Verdict.PASSED, datetime(2026, 11, 18, 17, 30, tzinfo=timezone.utc))
    assert run("daily", slips=[late])["total_amount"] == "0.00"
    assert run("daily", ref=DAY + timedelta(days=1), slips=[late])["total_amount"] == "40.00"


def test_custom_range():
    s = run("custom", start=date(2025, 12, 31), end=date(2026, 2, 1))
    assert s["total_amount"] == "1030.00"
    assert len(s["series"]) == 33


@pytest.mark.parametrize(
    "start,end",
    [(None, None), (date(2026, 2, 1), date(2026, 1, 1)), (date(2025, 1, 1), date(2026, 6, 1))],
)
def test_custom_range_rejects_bad_input(start, end):
    with pytest.raises(ValueError):
        period_range("custom", DAY, start, end)


def test_sample_data_is_repeatable_and_has_today():
    a = sample_slips(DAY)
    assert a == sample_slips(DAY)
    assert any(s.created_at.date() == DAY for s in a)
    assert all(s.created_at.tzinfo is not None for s in a)


def test_summary_message_for_line():
    text = summary_message(run("daily"))
    assert "18/11/2569" in text
    assert "฿350.00 จาก 2 สลิปที่ผ่าน" in text
    assert "รอตรวจ 1 ใบ" in text and "ไม่ผ่าน 1 ใบ" in text
    assert "ยอดเดือน 11/2569" in summary_message(run("monthly"))


def test_summary_message_uses_thousands_separator():
    big = [slip(12500, Verdict.PASSED, datetime(2026, 11, 18, 9, 0, tzinfo=BKK))]
    assert "฿12,500.00" in summary_message(run("daily", slips=big))


def test_summary_endpoint():
    from fastapi.testclient import TestClient

    from app.api.reports import get_source
    from app.main import app

    seen = {}

    def fake_source(shop_id, start, end):
        seen["shop_id"] = shop_id
        return SLIPS

    app.dependency_overrides[get_source] = lambda: fake_source
    try:
        client = TestClient(app)
        r = client.get(
            "/api/v1/reports/summary", params={"mode": "monthly", "date": "2026-11-18", "shop_id": "shop-9"}
        )
        assert r.status_code == 200
        body = r.json()
        assert body["start"] == "2026-11-01"
        assert body["total_amount"] == "420.00"
        assert seen["shop_id"] == "shop-9"

        assert client.get("/api/v1/reports/summary", params={"mode": "custom"}).status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_summary_endpoint_reports_database_error():
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import OperationalError

    from app.api.reports import get_source
    from app.main import app

    def broken_source(shop_id, start, end):
        raise OperationalError("SELECT", {}, Exception("no such table: slips"))

    app.dependency_overrides[get_source] = lambda: broken_source
    try:
        r = TestClient(app).get("/api/v1/reports/summary")
        assert r.status_code == 503
        assert "app.verify.db" in r.json()["detail"]
    finally:
        app.dependency_overrides.clear()
