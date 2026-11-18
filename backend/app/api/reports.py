"""API สรุปรายรับสำหรับหลังบ้านและ LIFF (แอ๊น)

GET /api/v1/reports/summary
    ?mode=daily                       ยอดวันนี้ (แยกรายชั่วโมง)
    ?mode=monthly                     ยอดเดือนนี้ (แยกรายวัน)
    ?mode=yearly                      ยอดปีนี้ (แยกรายเดือน)
    ?mode=custom&start=...&end=...    ช่วงที่เลือก (แยกรายวัน, ไม่เกิน 366 วัน)
    &date=YYYY-MM-DD                  ดูวัน/เดือน/ปีอื่น (ค่าเริ่มต้น = วันนี้ตามเวลาไทย)

TODO แอ๊น:
- เปลี่ยน get_slips() ให้อ่านจาก DB เมื่อ models.py ของวีพร้อม และกรองตามร้าน
- คิวรอตรวจ (สลิป ⚠️) สำหรับหน้า LIFF
"""

from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Query

from app.api.sample_data import BKK, SlipRecord, sample_slips
from app.api.summary import Mode, period_range, summarize

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


def get_slips() -> list[SlipRecord]:
    """แหล่งข้อมูลสลิป ตอนนี้ใช้ข้อมูลตัวอย่าง แก้ที่นี่ที่เดียวเมื่อมี DB"""
    return sample_slips()


@router.get("/summary")
def summary(
    mode: Mode = "daily",
    ref: date | None = Query(None, alias="date"),
    start: date | None = None,
    end: date | None = None,
):
    ref = ref or datetime.now(BKK).date()
    try:
        period_start, period_end = period_range(mode, ref, start, end)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return summarize(get_slips(), mode, period_start, period_end)
