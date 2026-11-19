#อธิบาย: เทสต์ใช้ SQLite ในหน่วยความจำกับค่าปลอมทั้งหมด จึงไม่ยุ่งกับ .env จริง ทั้ง 7 ตัวเช็กเรื่องต่อไปนี้
#เพิ่มร้านใหม่ได้ รันซ้ำแล้วยังมีแถวเดียวและชื่อถูกอัปเดต ค่าว่างกลายเป็น None ตัดช่องว่างหัวท้าย
#ขาดค่าที่บังคับแล้ว error เอา Channel ID มาใส่ผิดช่องแล้ว errorseed ซ้ำแล้วข้อมูลแม่ค้าไม่หาย

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.verify.models import Shop
from app.verify.seed_shop import SeedConfigError, read_shop_env, upsert_shop

FAKE_DEST = "U" + "0" * 32  # ค่าปลอม รูปแบบเดียวกับของจริง


def fake_env(**overrides):
    env = {
        "SHOP_ID": "shop-1",
        "SHOP_NAME": "ร้านทดสอบ",
        "SHOP_LINE_DESTINATION": FAKE_DEST,
        "SHOP_RECEIVER_NAME": "นาย ทดสอบ",
        "SHOP_RECEIVER_ACCOUNT": "1234567890",
        "SHOP_PROMPTPAY_ID": "0812345678",
    }
    env.update(overrides)
    return env


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Shop.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_insert_new_shop(session):
    shop, created = upsert_shop(session, read_shop_env(fake_env()))
    assert created is True
    assert shop.name == "ร้านทดสอบ"
    assert shop.receiver_account == "1234567890"


def test_run_twice_keeps_one_row_and_updates(session):
    upsert_shop(session, read_shop_env(fake_env()))
    shop, created = upsert_shop(session, read_shop_env(fake_env(SHOP_NAME="ชื่อใหม่")))
    assert created is False
    assert shop.name == "ชื่อใหม่"
    assert session.scalar(select(func.count()).select_from(Shop)) == 1


def test_empty_optional_becomes_none(session):
    values = read_shop_env(fake_env(SHOP_RECEIVER_ACCOUNT="", SHOP_PROMPTPAY_ID="  "))
    shop, _ = upsert_shop(session, values)
    assert shop.receiver_account is None
    assert shop.promptpay_id is None


def test_strips_spaces():
    values = read_shop_env(fake_env(SHOP_NAME="  ร้านทดสอบ  "))
    assert values["SHOP_NAME"] == "ร้านทดสอบ"


def test_missing_required_raises():
    with pytest.raises(SeedConfigError, match="SHOP_NAME"):
        read_shop_env(fake_env(SHOP_NAME=""))


def test_channel_id_instead_of_destination_raises():
    with pytest.raises(SeedConfigError):
        read_shop_env(fake_env(SHOP_LINE_DESTINATION="2001234567"))


def test_reseed_does_not_touch_merchant_user_id(session):
    shop, _ = upsert_shop(session, read_shop_env(fake_env()))
    shop.merchant_user_id = "U" + "1" * 32  # สมมติแม่ค้าลงทะเบียนแล้ว
    session.flush()
    shop, _ = upsert_shop(session, read_shop_env(fake_env(SHOP_NAME="ชื่อใหม่")))
    assert shop.merchant_user_id == "U" + "1" * 32