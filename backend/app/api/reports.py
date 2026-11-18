"""API สรุปรายรับสำหรับหลังบ้าน (คน D)

TODO คน D:
- ดึงยอดจริงจาก DB แยกร้าน
- โหมด daily / monthly / yearly / custom
- แยกตามธนาคาร, export CSV/Excel
"""

from typing import Literal

from fastapi import APIRouter

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


@router.get("/summary")
def summary(mode: Literal["daily", "monthly", "yearly", "custom"] = "daily"):
    # TODO: แทนที่ด้วยข้อมูลจริง (frontend ใช้รูปแบบนี้ไปก่อนได้)
    return {
        "mode": mode,
        "total_amount": "0.00",
        "slip_count": 0,
        "status_counts": {"passed": 0, "suspicious": 0, "failed": 0},
        "series": [],
    }
