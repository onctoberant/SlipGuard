"""คำนวณยอดสรุป วัน/เดือน/ปี/ช่วงที่เลือก (แอ๊น)

ไฟล์นี้เป็น "ฟังก์ชันล้วน" (pure function) คือรับข้อมูลเข้า คืนผลออก ไม่แตะฐานข้อมูล
→ เทสต์ได้ง่าย ไม่ต้องเปิด docker (ดู tests/test_reports.py)
ส่วนที่อ่านจากฐานข้อมูลอยู่ใน store.py แล้วส่งรายการสลิปมาให้ไฟล์นี้คำนวณ

กติกา:
- total_amount และ slip_count นับเฉพาะสลิปที่ผ่าน (✅) เพราะเป็นเงินที่ร้านได้รับจริง
- status_counts นับทุกสถานะในช่วงนั้น (✅ ⚠️ ❌) ให้แม่ค้าเห็นว่ามีสลิปรอตรวจกี่ใบ
- ตัดวันตามเวลาไทย (+07:00) ไม่ใช่ UTC  ไม่งั้นสลิปตอนตี 0–7 จะไปอยู่ผิดวัน
- series มีทุกช่อง แม้ช่องนั้นยอดเป็น 0  กราฟจะได้ไม่ขาดช่วง
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from app.core.contracts import Verdict

# เวลาไทย: ไทยไม่มี daylight saving จึงใช้ +07:00 คงที่ได้ตลอดปี (ไม่ต้องลงไลบรารี timezone เพิ่ม)
BKK = timezone(timedelta(hours=7))

# โหมดที่ API รับ: daily = วัน, monthly = เดือน, yearly = ปี, custom = เลือกช่วงเอง
Mode = Literal["daily", "monthly", "yearly", "custom"]

# จำกัดช่วง custom ไม่เกิน 1 ปี (366 วันเผื่อปีอธิกสุรทิน) กันคนขอข้อมูลยาวจน API ช้า
MAX_CUSTOM_DAYS = 366


@dataclass(frozen=True)
class SlipRecord:
    """สลิปหนึ่งใบในรูปที่การสรุปยอดต้องใช้ (มาจากตาราง slips หรือข้อมูลตัวอย่าง)

    frozen=True = แก้ค่าหลังสร้างไม่ได้ กันโค้ดส่วนอื่นเผลอแก้ข้อมูลระหว่างคำนวณ
    """

    trans_ref: str       # เลขอ้างอิงรายการ (ไม่ได้ใช้คำนวณ เก็บไว้ debug)
    bank: str            # ธนาคารผู้โอน เช่น KBANK
    amount: Decimal      # ยอดเงิน ใช้ Decimal ไม่ใช้ float เพราะ float ปัดเศษสตางค์เพี้ยน
    verdict: Verdict     # ผลตัดสิน passed / suspicious / failed
    created_at: datetime  # เวลาที่ระบบได้รับสลิป ต้องมี timezone เสมอ (ไม่งั้นแปลงเป็นเวลาไทยไม่ได้)


def period_range(
    mode: Mode, ref: date, start: date | None = None, end: date | None = None
) -> tuple[date, date]:
    """คืน (วันเริ่ม, วันถัดจากวันสุดท้าย) ของช่วงที่ต้องสรุป

    ใช้แบบ "ครึ่งเปิด" [start, end) คือรวมวันเริ่ม ไม่รวมวัน end
    ข้อดี: ไม่ต้องคิดว่าเดือนนี้มี 28/30/31 วัน แค่ใช้วันที่ 1 ของเดือนถัดไปเป็น end

    ref = วันอ้างอิง เช่น ขอ monthly + ref 18 พ.ย. → ได้ 1 พ.ย. ถึง 1 ธ.ค.
    """
    if mode == "daily":
        # วันเดียว: ตั้งแต่ ref ถึงก่อนวันพรุ่งนี้
        return ref, ref + timedelta(days=1)
    if mode == "monthly":
        first = ref.replace(day=1)  # วันที่ 1 ของเดือนนั้น
        # เดือนธันวาคม เดือนถัดไปคือมกราคมของปีหน้า (replace(month=13) จะ error)
        nxt = date(first.year + 1, 1, 1) if first.month == 12 else first.replace(month=first.month + 1)
        return first, nxt
    if mode == "yearly":
        # 1 ม.ค. ปีนี้ ถึงก่อน 1 ม.ค. ปีหน้า
        return date(ref.year, 1, 1), date(ref.year + 1, 1, 1)

    # mode == "custom": ผู้ใช้เลือกช่วงเอง ต้องตรวจค่าที่ส่งมาก่อน
    if start is None or end is None:
        raise ValueError("โหมด custom ต้องส่ง start และ end (YYYY-MM-DD)")
    if start > end:
        raise ValueError("start ต้องไม่เกิน end")
    if (end - start).days + 1 > MAX_CUSTOM_DAYS:  # +1 เพราะนับรวมวันสุดท้ายด้วย
        raise ValueError(f"เลือกช่วงได้ไม่เกิน {MAX_CUSTOM_DAYS} วัน")
    # end ที่ผู้ใช้ส่งมา "รวม" วันนั้น จึง +1 วันให้เป็นแบบครึ่งเปิดเหมือนโหมดอื่น
    return start, end + timedelta(days=1)


def bucket_labels(mode: Mode, start: date, end: date) -> list[str]:
    """ชื่อช่องของกราฟ: รายวัน = ชั่วโมง, รายเดือน/ช่วง = วัน, รายปี = เดือน"""
    if mode == "daily":
        return [f"{h:02d}:00" for h in range(24)]  # "00:00" ... "23:00"
    if mode == "yearly":
        return [f"{start.year}-{m:02d}" for m in range(1, 13)]  # "2026-01" ... "2026-12"
    # monthly / custom: หนึ่งช่องต่อหนึ่งวัน รูปแบบ "2026-11-18"
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days)]


def bucket_of(mode: Mode, slip: SlipRecord) -> str:
    """สลิปใบนี้ตกอยู่ช่องไหนของกราฟ (ต้องคืนชื่อแบบเดียวกับ bucket_labels)"""
    local = slip.created_at.astimezone(BKK)  # แปลงเป็นเวลาไทยก่อนเสมอ
    if mode == "daily":
        return f"{local.hour:02d}:00"
    if mode == "yearly":
        return f"{local.year}-{local.month:02d}"
    return local.date().isoformat()


def build_summary(slips: Iterable[SlipRecord], mode: Mode, start: date, end: date) -> dict:
    """รวมยอดสลิปในช่วง [start, end) แล้วคืน dict ที่ API ส่งให้หน้าเว็บ

    รูปแบบที่คืน (หน้าเว็บและ summary_message ใช้รูปแบบนี้):
        {
          "mode": "daily",
          "start": "2026-11-18", "end": "2026-11-18",   # end = วันสุดท้าย (รวมวันนั้น)
          "total_amount": "350.00",                      # เป็นข้อความ กัน JSON ปัดเศษ
          "slip_count": 2,                               # สลิปที่ผ่าน
          "status_counts": {"passed": 2, "suspicious": 1, "failed": 1},
          "series": [{"label": "09:00", "amount": "350.00", "slip_count": 2}, ...]
        }
    """
    labels = bucket_labels(mode, start, end)
    # เตรียมทุกช่องไว้เป็น 0 ก่อน ช่องที่ไม่มีสลิปจะได้แสดง 0 ไม่หายไปจากกราฟ
    amounts = {label: Decimal("0") for label in labels}
    counts = {label: 0 for label in labels}
    status_counts = {v.value: 0 for v in Verdict}  # {"passed": 0, "suspicious": 0, "failed": 0}
    total = Decimal("0")
    passed = 0

    for slip in slips:
        # กันข้อมูลนอกช่วงหลุดเข้ามา (เช่น ข้อมูลตัวอย่างที่คืนมาทั้งก้อน) ตัดด้วยวันตามเวลาไทย
        local_day = slip.created_at.astimezone(BKK).date()
        if not (start <= local_day < end):
            continue
        status_counts[slip.verdict.value] += 1  # นับทุกสถานะ
        if slip.verdict != Verdict.PASSED:
            continue  # ⚠️ / ❌ ไม่นับเป็นเงินที่ได้รับ
        label = bucket_of(mode, slip)
        amounts[label] += slip.amount
        counts[label] += 1
        total += slip.amount
        passed += 1

    return {
        "mode": mode,
        "start": start.isoformat(),
        "end": (end - timedelta(days=1)).isoformat(),  # แปลงกลับเป็นวันสุดท้าย (รวมวันนั้น) ให้คนอ่านง่าย
        "total_amount": f"{total:.2f}",  # ทศนิยม 2 ตำแหน่งเสมอ เช่น "350.00"
        "slip_count": passed,
        "status_counts": status_counts,
        "series": [
            {"label": label, "amount": f"{amounts[label]:.2f}", "slip_count": counts[label]}
            for label in labels
        ],
    }


def _thai_date(d: date) -> str:
    """วันที่แบบไทย พ.ศ. เช่น 18/11/2569 (พ.ศ. = ค.ศ. + 543)"""
    return f"{d.day}/{d.month}/{d.year + 543}"


def summary_message(summary: dict) -> str:
    """ข้อความสรุปยอดสำหรับตอบแม่ค้าใน LINE (แพรวเรียกใช้หลัง summarize())

    ตัวอย่างผลลัพธ์:
        📊 ยอดวันที่ 18/11/2569
        ฿350.00 จาก 2 สลิปที่ผ่าน
        ⚠️ รอตรวจ 1 ใบ · ❌ ไม่ผ่าน 1 ใบ
    """
    start = date.fromisoformat(summary["start"])
    mode = summary["mode"]
    # หัวข้อเปลี่ยนตามโหมด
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
        # :,.2f = ใส่ลูกน้ำหลักพัน + ทศนิยม 2 ตำแหน่ง เช่น 12,500.00
        f"฿{Decimal(summary['total_amount']):,.2f} จาก {summary['slip_count']} สลิปที่ผ่าน\n"
        f"⚠️ รอตรวจ {counts['suspicious']} ใบ · ❌ ไม่ผ่าน {counts['failed']} ใบ"
    )
