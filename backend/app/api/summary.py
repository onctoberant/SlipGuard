"""คำนวณยอดสรุป วัน/เดือน/ปี/ช่วงที่เลือก (แอ๊น)

ไฟล์นี้เป็นฟังก์ชันล้วน ไม่แตะฐานข้อมูล จึงเทสต์ได้ง่าย
ส่วนอ่านจากฐานข้อมูลอยู่ใน store.py

กติกา:
- total_amount และ slip_count นับเฉพาะสลิปที่ผ่าน (✅)
- status_counts นับทุกสถานะในช่วงนั้น
- ตัดวันตามเวลาไทย (+07:00) ไม่ใช่ UTC
- series มีทุกช่อง แม้ช่องนั้นยอดเป็น 0 กราฟจะได้ไม่ขาดช่วง
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from app.core.contracts import Verdict

BKK = timezone(timedelta(hours=7))  # ไทยไม่มี daylight saving ใช้ +07:00 ได้ตลอด

Mode = Literal["daily", "monthly", "yearly", "custom"]
MAX_CUSTOM_DAYS = 366


@dataclass(frozen=True)
class SlipRecord:
    """สลิปหนึ่งใบในรูปที่การสรุปยอดต้องใช้ (มาจากตาราง slips หรือข้อมูลตัวอย่าง)"""

    trans_ref: str
    bank: str
    amount: Decimal
    verdict: Verdict
    created_at: datetime  # ต้องมี timezone เสมอ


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


def build_summary(slips: Iterable[SlipRecord], mode: Mode, start: date, end: date) -> dict:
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


def _thai_date(d: date) -> str:
    return f"{d.day}/{d.month}/{d.year + 543}"


def summary_message(summary: dict) -> str:
    """ข้อความสรุปยอดสำหรับตอบแม่ค้าใน LINE (แพรวเรียกใช้หลัง summarize())"""
    start = date.fromisoformat(summary["start"])
    mode = summary["mode"]
    if mode == "daily":
        title = f"ยอดวันที่ {_thai_date(start)}"
    elif mode == "monthly":
        title = f"ยอดเดือน {start.month}/{start.year + 543}"
    elif mode == "yearly":
        title = f"ยอดปี {start.year + 543}"
    else:
        title = f"ยอด {_thai_date(start)} – {_thai_date(date.fromisoformat(summary['end']))}"

    counts = summary["status_counts"]
    return (
        f"📊 {title}\n"
        f"฿{Decimal(summary['total_amount']):,.2f} จาก {summary['slip_count']} สลิปที่ผ่าน\n"
        f"⚠️ รอตรวจ {counts['suspicious']} ใบ · ❌ ไม่ผ่าน {counts['failed']} ใบ"
    )
