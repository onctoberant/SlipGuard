"""คำนวณยอดสรุป วัน/เดือน/ปี/ช่วงที่เลือก (แอ๊น)

แยกออกจาก reports.py เพื่อให้เทสต์ได้โดยไม่ต้องยิง HTTP

กติกา:
- total_amount และ slip_count นับเฉพาะสลิปที่ผ่าน (✅)
- status_counts นับทุกสถานะในช่วงนั้น
- ตัดวันตามเวลาไทย (+07:00) ไม่ใช่ UTC
- series มีทุกช่อง แม้ช่องนั้นยอดเป็น 0 กราฟจะได้ไม่ขาดช่วง
"""

from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from app.api.sample_data import BKK, SlipRecord
from app.core.contracts import Verdict

Mode = Literal["daily", "monthly", "yearly", "custom"]
MAX_CUSTOM_DAYS = 366


def period_range(
    mode: Mode, ref: date, start: date | None = None, end: date | None = None
) -> tuple[date, date]:
    """คืน (วันเริ่ม, วันถัดจากวันสุดท้าย) ของช่วงที่ต้องสรุป"""
    if mode == "daily":
        return ref, ref + timedelta(days=1)
    if mode == "monthly":
        first = ref.replace(day=1)
        nxt = date(first.year + 1, 1, 1) if first.month == 12 else first.replace(month=first.month + 1)
        return first, nxt
    if mode == "yearly":
        return date(ref.year, 1, 1), date(ref.year + 1, 1, 1)

    # custom
    if start is None or end is None:
        raise ValueError("โหมด custom ต้องส่ง start และ end (YYYY-MM-DD)")
    if start > end:
        raise ValueError("start ต้องไม่เกิน end")
    if (end - start).days + 1 > MAX_CUSTOM_DAYS:
        raise ValueError(f"เลือกช่วงได้ไม่เกิน {MAX_CUSTOM_DAYS} วัน")
    return start, end + timedelta(days=1)


def bucket_labels(mode: Mode, start: date, end: date) -> list[str]:
    """ชื่อช่องของกราฟ: รายวัน = ชั่วโมง, รายเดือน/ช่วง = วัน, รายปี = เดือน"""
    if mode == "daily":
        return [f"{h:02d}:00" for h in range(24)]
    if mode == "yearly":
        return [f"{start.year}-{m:02d}" for m in range(1, 13)]
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days)]


def bucket_of(mode: Mode, slip: SlipRecord) -> str:
    local = slip.created_at.astimezone(BKK)
    if mode == "daily":
        return f"{local.hour:02d}:00"
    if mode == "yearly":
        return f"{local.year}-{local.month:02d}"
    return local.date().isoformat()


def summarize(slips: Iterable[SlipRecord], mode: Mode, start: date, end: date) -> dict:
    labels = bucket_labels(mode, start, end)
    amounts = {label: Decimal("0") for label in labels}
    counts = {label: 0 for label in labels}
    status_counts = {v.value: 0 for v in Verdict}
    total = Decimal("0")
    passed = 0

    for slip in slips:
        local_day = slip.created_at.astimezone(BKK).date()
        if not (start <= local_day < end):
            continue
        status_counts[slip.verdict.value] += 1
        if slip.verdict != Verdict.PASSED:
            continue
        label = bucket_of(mode, slip)
        amounts[label] += slip.amount
        counts[label] += 1
        total += slip.amount
        passed += 1

    return {
        "mode": mode,
        "start": start.isoformat(),
        "end": (end - timedelta(days=1)).isoformat(),  # วันสุดท้าย (รวมวันนั้น)
        "total_amount": f"{total:.2f}",
        "slip_count": passed,
        "status_counts": status_counts,
        "series": [
            {"label": label, "amount": f"{amounts[label]:.2f}", "slip_count": counts[label]}
            for label in labels
        ],
    }
