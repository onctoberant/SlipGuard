"""API สรุปรายรับสำหรับหน้าเว็บของแม่ค้า (แอ๊น)

GET /api/v1/reports/summary
    ?mode=daily                       ยอดวันนี้ (แยกรายชั่วโมง)
    ?mode=monthly                     ยอดเดือนนี้ (แยกรายวัน)
    ?mode=yearly                      ยอดปีนี้ (แยกรายเดือน)
    ?mode=custom&start=...&end=...    ช่วงที่เลือก (แยกรายวัน, ไม่เกิน 366 วัน)
    &date=YYYY-MM-DD                  ดูวัน/เดือน/ปีอื่น (ค่าเริ่มต้น = วันนี้ตามเวลาไทย)
    &shop_id=shop-1                   ร้านไหน (ค่าเริ่มต้น = SHOP_ID ใน .env)

GET /api/v1/reports/recent
    ?limit=10                         สลิปล่าสุดกี่ใบ (1–50) ใช้ทำตาราง "สลิปล่าสุด" บนหน้าเว็บ
    &shop_id=shop-1

แหล่งข้อมูล: ตาราง slips ของวีเท่านั้น (สลิปที่ verify_slip() บันทึกหลังลูกค้าส่งใน LINE)
ไม่มีโหมดข้อมูลปลอมใน API → ยอดบนเว็บคือยอดจากระบบของทีมจริงเสมอ
(ทดสอบบนเครื่องตัวเองก่อนต่อระบบครบ: python -m app.api.seed_demo ใส่แถว DEMO- ลงตาราง แล้ว --clear ก่อน demo)

ข้อจำกัด: ยังไม่มีระบบล็อกอิน ใครเปิด URL นี้ได้ก็เห็นยอดร้าน ใช้แค่ในเครื่อง/ตอน demo
"""

import os
from collections.abc import Callable
from datetime import date, datetime
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.store import load_recent, load_slips
from app.api.summary import BKK, Mode, SlipRecord, build_summary, period_range
from app.verify.db import get_engine

# prefix = ทุก endpoint ในไฟล์นี้ขึ้นต้นด้วย /api/v1/reports · tags ใช้จัดกลุ่มในหน้า /docs
router = APIRouter(prefix="/api/v1/reports", tags=["reports"])

# แหล่งข้อมูล = ฟังก์ชันที่รับ (shop_id, วันเริ่ม, วันถัดจากวันสุดท้าย) แล้วคืนรายการสลิป
# แยกเป็นฟังก์ชัน เพื่อให้เทสต์สลับเป็นของปลอมได้ (ตอนใช้งานจริงอ่านจากตาราง slips เสมอ)
SlipSource = Callable[[str, date, date], list[SlipRecord]]
# แหล่งข้อมูลของตารางสลิปล่าสุด: รับ (shop_id, limit) คืน list ของ dict
RecentSource = Callable[[str, int], list[dict]]

# ข้อความที่ตอบเมื่ออ่านฐานข้อมูลไม่ได้ บอกวิธีแก้ไปด้วยเลย (ปัญหาที่เจอบ่อยที่สุดคือยังไม่ได้สร้างตาราง)
DB_ERROR_DETAIL = (
    "อ่านฐานข้อมูลไม่ได้ (สร้างตารางแล้วหรือยัง? "
    "docker compose run --rm api python -m app.verify.db "
    "หรือใส่ข้อมูลตัวอย่าง: docker compose run --rm api python -m app.api.seed_demo)"
)


@lru_cache
def _engine() -> Engine:
    """สร้างการเชื่อมต่อฐานข้อมูลครั้งเดียวแล้วใช้ซ้ำ

    lru_cache ทำให้เรียกครั้งที่ 2 เป็นต้นไปได้ engine ตัวเดิม (engine มี connection pool ในตัว
    ถ้าสร้างใหม่ทุก request จะเปิด connection ใหม่เรื่อยๆ จนฐานข้อมูลเต็ม)
    """
    return get_engine()


def _shop_id(shop_id: str | None) -> str:
    """ร้านที่จะดู: ส่งมาใน URL ก่อน ไม่ส่งใช้ SHOP_ID จาก .env (ค่าเดียวกับที่วี seed ร้าน)"""
    return shop_id or os.getenv("SHOP_ID", "shop-1")


def db_source(shop_id: str, start: date, end: date) -> list[SlipRecord]:
    """อ่านสลิปจากตาราง slips (เปิด session ใหม่ทุก request แล้วปิดเมื่อจบ with)"""
    with Session(_engine()) as session:
        return load_slips(session, shop_id, start, end)


def get_source() -> SlipSource:
    """แหล่งข้อมูลของ /summary = ตาราง slips

    ใช้ผ่าน Depends() ของ FastAPI → ในเทสต์สลับเป็นของปลอมได้ด้วย app.dependency_overrides
    """
    return db_source


def db_recent_source(shop_id: str, limit: int) -> list[dict]:
    """สลิปล่าสุดจากตาราง slips"""
    with Session(_engine()) as session:
        return load_recent(session, shop_id, limit)


def get_recent_source() -> RecentSource:
    """แหล่งข้อมูลของ /recent = ตาราง slips (หลักเดียวกับ get_source)"""
    return db_recent_source


@router.get("/summary")
def summary(
    mode: Mode = "daily",
    # ชื่อพารามิเตอร์ใน URL คือ date แต่ในโค้ดชื่อ ref เพราะ date ชนกับชื่อ type date ของ Python
    ref: date | None = Query(None, alias="date"),
    start: date | None = None,
    end: date | None = None,
    shop_id: str | None = None,
    source: SlipSource = Depends(get_source),
):
    """ยอดรวม + จำนวนสลิปแต่ละสถานะ + ข้อมูลกราฟ ของช่วงที่เลือก"""
    ref = ref or datetime.now(BKK).date()  # ไม่ส่ง date มา = วันนี้ตามเวลาไทย
    shop_id = _shop_id(shop_id)

    # 1) หาช่วงวัน ถ้าค่าที่ส่งมาผิด (เช่น custom ไม่มี start) ตอบ 422 พร้อมเหตุผล
    try:
        period_start, period_end = period_range(mode, ref, start, end)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    # 2) อ่านสลิป ถ้าฐานข้อมูลมีปัญหา ตอบ 503 (service ยังไม่พร้อม) พร้อมวิธีแก้
    #    RuntimeError = ยังไม่ได้ตั้ง DATABASE_URL (มาจาก get_engine ของวี)
    try:
        slips = source(shop_id, period_start, period_end)
    except (SQLAlchemyError, RuntimeError) as e:
        raise HTTPException(status_code=503, detail=DB_ERROR_DETAIL) from e

    # 3) คำนวณยอด (ฟังก์ชันล้วนใน summary.py)
    return build_summary(slips, mode, period_start, period_end)


@router.get("/recent")
def recent(
    # ge/le = ตรวจค่าให้อยู่ระหว่าง 1–50 อัตโนมัติ เกินช่วง FastAPI ตอบ 422 เอง
    limit: int = Query(10, ge=1, le=50),
    shop_id: str | None = None,
    source: RecentSource = Depends(get_recent_source),
):
    """สลิปล่าสุดของร้าน เรียงใหม่ → เก่า พร้อมผลตรวจและเหตุผล"""
    try:
        items = source(_shop_id(shop_id), limit)
    except (SQLAlchemyError, RuntimeError) as e:
        raise HTTPException(status_code=503, detail=DB_ERROR_DETAIL) from e
    # ห่อด้วย {"items": ...} ไม่คืน list ตรงๆ เผื่ออนาคตเพิ่มข้อมูลอื่น (เช่นจำนวนทั้งหมด) ได้โดยไม่พังหน้าเว็บ
    return {"items": items}
