"""ใส่/อัปเดตข้อมูลร้านทดสอบลงตาราง shops โดยอ่านค่าจาก environment (.env)

รัน (ที่โฟลเดอร์ที่มี docker-compose.yml):
    docker compose run --rm api python -m app.verify.seed_shop
รันซ้ำได้ ไม่สร้างแถวซ้ำ (เจอ id เดิม = อัปเดตทับ)
"""
from __future__ import annotations

import os
import sys
from collections.abc import Mapping

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.verify.db import to_sqlalchemy_url
from app.verify.models import Shop


#REQUIRED_KEYS / OPTIONAL_KEYS: ถ้าไม่มี id, ชื่อร้าน หรือ destination ระบบจะหาร้านไม่ได้เลย 
# ส่วนบัญชีกับพร้อมเพย์เว้นว่างไว้ได้ เพราะ check_receiver() จัดการกรณี "ร้านไม่ตั้งบัญชี" ไว้แล้ว (ได้ risk 30 ⚠️)
REQUIRED_KEYS = ("SHOP_ID", "SHOP_NAME", "SHOP_LINE_DESTINATION")
OPTIONAL_KEYS = (
    "SHOP_RECEIVER_NAME",
    "SHOP_RECEIVER_ACCOUNT",
    "SHOP_PROMPTPAY_ID",
    "SHOP_MERCHANT_USER_ID",
)


class SeedConfigError(ValueError):
    """ค่าใน .env ไม่ครบหรือผิดรูปแบบ"""

#ถ้าใน .env เขียน SHOP_PROMPTPAY_ID= ค่าที่อ่านได้จะเป็นข้อความว่าง "" ฟังก์ชันนี้แปลงให้เป็น None 
# เพื่อให้ฐานข้อมูลเก็บเป็น NULL และ check_receiver() รู้ว่าร้านนี้ไม่ได้ตั้งค่า นอกจากนี้ยังตัดช่องว่างที่เผลอพิมพ์ติดมาด้วย
def _clean(value: str | None) -> str | None:
    """ตัดช่องว่างหัวท้าย ถ้าว่างเปล่าให้เป็น None"""
    if value is None:
        return None
    value = value.strip()
    return value or None


def _check_line_id(key: str, value: str) -> None:
    """LINE user ID / bot user ID = ตัว U ตามด้วย 32 ตัว รวม 33 ตัว"""
    if not (value.startswith("U") and len(value) == 33):
        raise SeedConfigError(
            f"{key} ต้องขึ้นต้นด้วย U และยาว 33 ตัว (LINE user ID ไม่ใช่ Channel ID ตัวเลข)"
        )

#รับ env เป็นพารามิเตอร์ แทนที่จะไปอ่าน os.environ เองข้างใน ทำให้ตอนเทสต์ส่ง dict ค่าปลอมเข้าไปได้เลย ไม่ต้องใช้ .env จริง 
# ฟังก์ชันนี้เช็ก destination ด้วย เพราะ LINE user ID เป็น U ตามด้วย 32 ตัว รวม 33 ตัว ถ้ามีคนเผลอเอา Channel ID ที่เป็นตัวเลขมาใส่ 
# จะรู้ทันทีตอน seed แทนที่จะไปงงทีหลังว่าทำไม webhook หาร้านไม่เจอ
def read_shop_env(env: Mapping[str, str]) -> dict[str, str | None]:
    """อ่านค่า SHOP_* จาก env แล้วตรวจว่าครบและถูกรูปแบบ"""
    values = {key: _clean(env.get(key)) for key in REQUIRED_KEYS + OPTIONAL_KEYS}

    missing = [key for key in REQUIRED_KEYS if values[key] is None]
    if missing:
        raise SeedConfigError("ยังไม่ได้ตั้งค่าใน .env: " + ", ".join(missing))

    _check_line_id("SHOP_LINE_DESTINATION", values["SHOP_LINE_DESTINATION"])
    if values["SHOP_MERCHANT_USER_ID"] is not None:
        _check_line_id("SHOP_MERCHANT_USER_ID", values["SHOP_MERCHANT_USER_ID"])
    return values

#upsert ย่อมาจาก update + insert
#ไม่แตะ merchant_user_id เพราะถ้าแม่ค้าลงทะเบียนไว้แล้วแล้วเรา seed ใหม่ ข้อมูลแม่ค้าจะไม่หาย
#ใช้ flush() ไม่ใช่ commit() หลักเดียวกับ save_slip() คือให้คนเรียกเป็นคนคุม transaction
def upsert_shop(session: Session, values: Mapping[str, str | None]) -> tuple[Shop, bool]:
    """ไม่มีร้าน id นี้ = เพิ่มใหม่ / มีแล้ว = แก้ทับ · คืน (shop, เพิ่มใหม่ไหม)
    flush อย่างเดียว ไม่ commit (คนเรียกเป็นคนตัดสินใจ)"""
    shop = session.get(Shop, values["SHOP_ID"])     #session.get(Shop, id) หาแถวด้วย primary key
    created = shop is None                          #ไม่เจอก็สร้างแถวใหม่ เจอแล้วก็เขียนทับ วิธีนี้ทำให้รันซ้ำกี่รอบก็มีแค่แถวเดียว (idempotent)
    if created:
        shop = Shop(id=values["SHOP_ID"])
        session.add(shop)

    shop.name = values["SHOP_NAME"]
    shop.line_destination = values["SHOP_LINE_DESTINATION"]
    shop.receiver_name = values["SHOP_RECEIVER_NAME"]
    shop.receiver_account = values["SHOP_RECEIVER_ACCOUNT"]
    shop.promptpay_id = values["SHOP_PROMPTPAY_ID"]
    # แม่ค้า: เขียนเฉพาะตอนมีค่าใน .env · ถ้าว่างไว้ คงค่าเดิมในฐานข้อมูล (ไม่ลบทิ้ง)
    if values["SHOP_MERCHANT_USER_ID"] is not None:
        shop.merchant_user_id = values["SHOP_MERCHANT_USER_ID"]

    session.flush()
    return shop, created

#อ่าน env ตามด้วยต่อฐานข้อมูล (to_sqlalchemy_url แปลง URL ให้เป็น psycopg) แล้ว create_all (ถ้ามีตารางแล้วจะไม่ทำอะไร) แล้ว upsert แล้ว commit
#ไม่พิมพ์เลขบัญชีออกมาทางหน้าจอ เพราะ log อาจถูกแคปไปแปะในแชตกลุ่ม
#เก็บชื่อร้านจาก values ไว้พิมพ์ ไม่ดึงจาก shop เพราะหลังปิด session แล้ว object จะอ่านค่าไม่ได้
#คืน 0 เมื่อสำเร็จ และ 1 เมื่อพัง ซึ่งเป็นรหัสมาตรฐานให้โปรแกรมอื่นรู้ว่าสคริปต์สำเร็จหรือไม่
def main() -> int:
    try:
        values = read_shop_env(os.environ)
    except SeedConfigError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("❌ ไม่มี DATABASE_URL (ให้รันผ่าน docker compose)", file=sys.stderr)
        return 1

    engine = create_engine(to_sqlalchemy_url(database_url))
    Shop.metadata.create_all(engine)  # สร้างตารางถ้ายังไม่มี (มีแล้วไม่ทำอะไร)

    with Session(engine) as session:
        _, created = upsert_shop(session, values)
        session.commit()

    action = "เพิ่ม" if created else "อัปเดต"
    print(f"✅ {action}ร้าน {values['SHOP_ID']} ({values['SHOP_NAME']}) แล้ว")
    return 0

#ส่วนนี้ทำงานเฉพาะตอนรันไฟล์ตรงๆ เวลาเทสต์ import ไฟล์นี้จะไม่ไปต่อฐานข้อมูลจริง
if __name__ == "__main__":
    raise SystemExit(main())