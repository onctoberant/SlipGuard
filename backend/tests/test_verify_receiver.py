import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.verify.models import Base, Shop
from app.verify.receiver import check_receiver, find_shop_by_destination, masked_matches


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def shop(**kw) -> Shop:
    data = dict(id="shop-1", name="ร้านทดสอบ", line_destination="U" + "a" * 32,
                receiver_name="สมหญิง ใจดี", receiver_account="123-4-56789-0",
                promptpay_id=None)
    data.update(kw)
    return Shop(**data)


# ---------- ตารางร้าน ----------
def test_find_shop_by_destination(session):
    session.add(shop())
    session.commit()
    assert find_shop_by_destination(session, "U" + "a" * 32).id == "shop-1"
    assert find_shop_by_destination(session, "U-not-exist") is None


def test_destination_must_be_unique(session):
    session.add(shop(id="shop-1"))
    session.flush()
    session.add(shop(id="shop-2"))
    with pytest.raises(IntegrityError):
        session.flush()


# ---------- เทียบเลขที่ถูกปิดบางหลัก ----------
@pytest.mark.parametrize("masked, real, expected", [
    ("xxx-x-x6789-x", "123-4-56789-0", True),    # ความยาวเท่ากัน หลักที่เห็นตรง
    ("xxx-x-x9999-x", "123-4-56789-0", False),   # หลักที่เห็นไม่ตรง
    ("x7890", "1234567890", True),                # ส่งมาแค่เลขท้าย เทียบจากขวา
    ("***-***-5678", "081-234-5678", True),       # พร้อมเพย์เบอร์โทร ปิดด้วย *
    ("xxx-x-xx89-x", "123-4-56789-0", None),      # เห็นแค่ 2 หลัก เทียบไม่ได้
    (None, "1234567890", None),                   # API ไม่ส่งบัญชีมา
    ("xxx5678", None, None),                      # ร้านไม่มีเลขนี้
])
def test_masked_matches(masked, real, expected):
    assert masked_matches(masked, real) is expected

# ตัดสินถูกทั้ง 4 กรณีในตารางข้างบน รวมกรณีโอนเข้าพร้อมเพย์
# ---------- ผลของชั้น L7 บัญชีผู้รับ ----------
def test_money_sent_to_shop_account_passes():
    result = check_receiver(shop(), "xxx-x-x6789-x")
    assert result.passed is True and result.risk == 0


def test_money_sent_to_promptpay_passes():
    result = check_receiver(shop(receiver_account=None, promptpay_id="0812345678"), "xxx-xxx-5678")
    assert result.passed is True


def test_money_sent_to_another_account_fails():
    result = check_receiver(shop(), "xxx-x-x1111-x")
    assert result.risk == 100
    assert result.reason == "โอนเข้าบัญชีอื่น ไม่ใช่บัญชีของร้าน"


def test_unreadable_receiver_needs_review():
    result = check_receiver(shop(), None)
    assert result.risk == 30
    assert result.reason == "ตรวจบัญชีผู้รับไม่ได้"


def test_shop_without_account_needs_review():
    result = check_receiver(shop(receiver_account=None, promptpay_id=None), "xxx-x-x6789-x")
    assert result.risk == 30
    assert result.reason == "ร้านยังไม่ได้ตั้งบัญชีรับเงิน"