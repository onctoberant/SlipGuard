"""API สรุปรายรับสำหรับหน้าเว็บของแม่ค้า (แอ๊น)

GET /api/v1/reports/summary
    ?mode=daily                       ยอดวันนี้ (แยกรายชั่วโมง)
    ?mode=monthly                     ยอดเดือนนี้ (แยกรายวัน)
    ?mode=yearly                      ยอดปีนี้ (แยกรายเดือน)
    ?mode=custom&start=...&end=...    ช่วงที่เลือก (แยกรายวัน, ไม่เกิน 366 วัน)
    &date=YYYY-MM-DD                  ดูวัน/เดือน/ปีอื่น (ค่าเริ่มต้น = วันนี้ตามเวลาไทย)
    &shop_id=shop-1                   ร้านไหน (ค่าเริ่มต้น = SHOP_ID ใน .env)

แหล่งข้อมูล: ตาราง slips ในฐานข้อมูล
ถ้าอยากดูหน้าเว็บด้วยข้อมูลตัวอย่าง ตั้ง REPORTS_SOURCE=sample ใน .env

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

from app.api.sample_data import sample_slips
from app.api.store import load_slips
from app.api.summary import BKK, Mode, SlipRecord, build_summary, period_range
from app.verify.db import get_engine

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])

# แหล่งข้อมูล = ฟังก์ชันที่รับ (shop_id, วันเริ่ม, วันถัดจากวันสุดท้าย) แล้วคืนรายการสลิป
SlipSource = Callable[[str, date, date], list[SlipRecord]]


@lru_cache
def _engine() -> Engine:
    """สร้างการเชื่อมต่อฐานข้อมูลครั้งเดียวแล้วใช้ซ้ำ"""
    return get_engine()


def db_source(shop_id: str, start: date, end: date) -> list[SlipRecord]:
    with Session(_engine()) as session:
        return load_slips(session, shop_id, start, end)


def sample_source(shop_id: str, start: date, end: date) -> list[SlipRecord]:
    return sample_slips()


def get_source() -> SlipSource:
    return sample_source if os.getenv("REPORTS_SOURCE") == "sample" else db_source


@router.get("/summary")
def summary(
    mode: Mode = "daily",
    ref: date | None = Query(None, alias="date"),
    start: date | None = None,
    end: date | None = None,
    shop_id: str | None = None,
    source: SlipSource = Depends(get_source),
):
    ref = ref or datetime.now(BKK).date()
    shop_id = shop_id or os.getenv("SHOP_ID", "shop-1")
    try:
        period_start, period_end = period_range(mode, ref, start, end)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    try:
        slips = source(shop_id, period_start, period_end)
    except (SQLAlchemyError, RuntimeError) as e:
        raise HTTPException(
            status_code=503,
            detail="อ่านฐานข้อมูลไม่ได้ (สร้างตารางแล้วหรือยัง? "
            "docker compose run --rm api python -m app.verify.db)",
        ) from e

    return build_summary(slips, mode, period_start, period_end)
