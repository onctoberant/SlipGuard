#Codeที่เอาไว้ตรวจcodeของเราเองแบบอัตโนมัติ โดยไม่ต้องลองกดเอง
from decimal import Decimal

import pytest # เครื่องมือรันเทส
from sqlalchemy import create_engine # ฟังก์ชันสร้างการเชื่อมต่อฐานข้อมูล
from sqlalchemy.exc import IntegrityError # error ที่ฐานข้อมูลโยนออกมา เมื่อเราทำผิดกฎ
from sqlalchemy.orm import Session # ตัวกลางสำหรับเพิ่ม/อ่านข้อมูลในฐานข้อมูล

from app.verify.db import to_sqlalchemy_url # ฟังก์ชันใน db.py ที่จะทดสอบ
from app.verify.models import Base, Slip  # ตารางใน models.py ที่จะทดสอบ


@pytest.fixture                          # บอก pytest ว่านี่คือ "ของที่ต้องเตรียมไว้ให้" ไม่ใช่เทสต์
def session():
    engine = create_engine("sqlite://")  # สร้างฐานข้อมูล SQLite ในหน่วยความจำ (ไม่มีไฟล์ ไม่ต้องใช้ Docker)
    Base.metadata.create_all(engine)     # สร้างตาราง slips ตามที่เขียนไว้ใน models.py
    with Session(engine) as s:           # เปิด session สำหรับคุยกับฐานข้อมูล
        yield s                          # ส่ง session ให้เทสต์ใช้ พอเทสต์จบ จะกลับมาที่นี่แล้วปิด session ให้เอง


def make(**kw) -> Slip:                  # **kw = รับค่าอะไรก็ได้ในรูป ชื่อ=ค่า เช่น make(verdict="failed")
    data = dict(                         # ค่าตั้งต้นของสลิปตัวอย่าง ครบทุกช่องที่ห้ามว่าง
        shop_id="S1", line_user_id="U1", line_message_id="M1",
        trans_ref="REF001", bank="KBANK", amount=Decimal("350.00"),
        verdict="passed", fraud_score=0, reasons=[],
    )
    data.update(kw)                      # เอาค่าที่ส่งเข้ามาไปทับค่าตั้งต้น
    return Slip(**data)                  # สร้างสลิป 1 แถวจากค่าทั้งหมด (ยังไม่ได้บันทึก)

#บันทึกแล้วอ่านกลับได้
def test_save_and_read_back(session):
    slip = make()                          # สร้างสลิปตัวอย่าง
    session.add(slip)
    session.flush()                        # บันทึก ฐานข้อมูลจะใส่ id ให้
    got = session.get(Slip, slip.id)       # อ่านสลิปกลับมาด้วย id
    assert got.amount == Decimal("350.00") # ยอดเงินต้องไม่เพี้ยน
    assert got.received_at is not None     # ต้องมีเวลารับสลิป ที่ฐานข้อมูลใส่ให้เอง

#เลขอ้างอิงเดียวกันใช้ซ้ำไม่ได้
def test_same_trans_ref_cannot_be_used_twice(session):
    session.add(make(line_message_id="M1", verdict="passed"))       # ใบแรก REF001 ผ่าน
    session.flush()
    session.add(make(line_message_id="M2", line_user_id="U2", verdict="suspicious"))  # อีกคนส่ง REF001 มา
    with pytest.raises(IntegrityError):                              # ฐานข้อมูลต้องไม่ยอม
        session.flush()

#สลิปที่ไม่ผ่านไม่กันใบอื่น
def test_failed_slips_do_not_block_trans_ref(session):
    session.add_all([                                     # เพิ่ม 3 ใบพร้อมกัน เลขอ้างอิง REF001 ทั้งหมด
        make(line_message_id="M1", verdict="failed"),     # ใบแรกไม่ผ่าน (เช่นรูปเบลอ)
        make(line_message_id="M2", verdict="passed"),     # ส่งรูปชัดมาใหม่ ผ่าน
        make(line_message_id="M3", verdict="failed"),     # มีคนเอามาใช้ซ้ำ ไม่ผ่าน
    ])
    session.flush()  # ต้องไม่ error

#ข้อความ LINE เดียวกันบันทึกได้ครั้งเดียว
def test_same_line_message_is_saved_once(session):
    session.add(make(line_message_id="M1", trans_ref=None, verdict="failed"))  # ข้อความ M1
    session.flush()
    session.add(make(line_message_id="M1", trans_ref=None, verdict="failed"))  # LINE ส่ง M1 มาซ้ำ
    with pytest.raises(IntegrityError):                                         # ต้องไม่ยอม
        session.flush()

#แปลงที่อยู่ฐานข้อมูลถูกต้อง
def test_database_url_uses_psycopg_driver():
    assert to_sqlalchemy_url("postgresql://u:p@db:5432/x") == "postgresql+psycopg://u:p@db:5432/x"  # ต้องเติม +psycopg
    assert to_sqlalchemy_url("sqlite://") == "sqlite://"                                            # ของอื่นต้องไม่ถูกแก้