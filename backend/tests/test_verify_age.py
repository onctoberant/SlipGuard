from datetime import datetime, timedelta

from app.verify.age import BANGKOK, check_slip_age

NOW = datetime(2026, 11, 20, 14, 0, tzinfo=BANGKOK)

#สลิปเพิ่งโอน 3 นาทีผ่าน
def test_fresh_slip_passes():
    result = check_slip_age(NOW - timedelta(minutes=3), NOW)
    assert result.passed is True and result.risk == 0

#ครบ 24 ชั่วโมงพอดียังผ่าน
def test_exactly_24_hours_still_passes():
    assert check_slip_age(NOW - timedelta(hours=24), NOW).passed is True

#25 ชั่วโมงได้ ⚠️ พร้อมเหตุผลถูกต้อง
def test_older_than_24_hours_needs_review():
    result = check_slip_age(NOW - timedelta(hours=25), NOW)
    assert result.risk == 40
    assert result.reason == "สลิปเก่าเกิน 24 ชั่วโมง"

#อ่านเวลาไม่ได้ ไม่ลงโทษ เพราะลงโทษที่ L3 OCR แล้ว
def test_unreadable_time_is_not_punished_here():
    assert check_slip_age(None, NOW).risk == 0


def test_time_in_the_future_is_suspicious():
    result = check_slip_age(NOW + timedelta(hours=1), NOW)
    assert result.risk == 60
    assert result.reason == "เวลาในสลิปอยู่ในอนาคต"


# เวลาในสลิปอยู่ในอนาคต (แม้จะล่วงหน้าแค่ 5 นาที) จะได้ ⚠️ Risk 60 เพื่อให้รอแม่ค้าตรวจสอบ
def test_future_slip_needs_review():
    result = check_slip_age(NOW + timedelta(minutes=5), NOW)
    assert result.passed is False
    assert result.risk == 60
    assert result.reason == "เวลาในสลิปอยู่ในอนาคต"


def test_time_without_timezone_is_treated_as_thai_time():
    slip_time = datetime(2026, 11, 20, 13, 55)  # ไม่มีเขตเวลา (อ่านจากสลิป)
    assert check_slip_age(slip_time, NOW).passed is True


def test_max_age_can_be_changed():
    result = check_slip_age(NOW - timedelta(hours=3), NOW, max_age=timedelta(hours=2))
    assert result.reason == "สลิปเก่าเกิน 2 ชั่วโมง"