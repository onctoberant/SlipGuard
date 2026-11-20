"""ข้อมูลสลิปตัวอย่าง (สุ่ม) สำหรับเทสต์และทดสอบบนเครื่องตัวเอง (แอ๊น)

API ไม่ได้อ่านจากไฟล์นี้ (API อ่านตาราง slips ของวีเท่านั้น)
ใช้แค่ 2 ที่: เทสต์ และ seed_demo.py (ใส่แถว DEMO- ลงตารางตอนระบบของเพื่อนยังไม่ต่อครบ)

สุ่มแบบกำหนด seed ทุกครั้งจึงได้ข้อมูลชุดเดิมสำหรับวันเดียวกัน (เทสต์ซ้ำได้ผลเดิม)
"""

import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache

from app.api.summary import BKK, SlipRecord
from app.core.contracts import Verdict

# ชื่อย่อธนาคารแบบเดียวกับที่ทีมใช้ใน labels.csv
BANKS = ["KBANK", "SCB", "BBL", "KTB", "BAY", "TTB"]
# ราคาสินค้าที่พบบ่อยในร้านออนไลน์ (บาท)
AMOUNTS = [59, 89, 120, 150, 199, 250, 299, 350, 490, 590, 890, 1200, 1590]

# เหตุผลตัวอย่างของแต่ละผล (ข้อความเดียวกับที่ชั้นตรวจจริงใช้ จะได้เห็นหน้าตาตอน demo)
SAMPLE_REASONS = {
    Verdict.PASSED: [],
    Verdict.SUSPICIOUS: ["ยังยืนยันกับธนาคารไม่ได้ ให้ร้านเช็กในแอปธนาคาร"],
    Verdict.FAILED: ["สลิปนี้ถูกใช้ไปแล้ว"],
}
# คะแนนเสี่ยงตัวอย่าง (ตามเกณฑ์ decide(): <30 ผ่าน, 30–69 รอตรวจ, ≥70 ไม่ผ่าน)
SAMPLE_SCORES = {Verdict.PASSED: 0, Verdict.SUSPICIOUS: 40, Verdict.FAILED: 100}


def sample_slips(today: date | None = None, days: int = 400) -> list[SlipRecord]:
    """สลิปตัวอย่างย้อนหลัง `days` วันนับจาก `today` (ค่าเริ่มต้น = วันนี้ตามเวลาไทย)

    400 วัน = มากกว่า 1 ปีนิดหน่อย โหมดรายปีจะได้มีข้อมูลครบทุกเดือน
    """
    if today is None:
        today = datetime.now(BKK).date()
    return list(_generate(today, days))


@lru_cache(maxsize=4)
def _generate(today: date, days: int) -> tuple[SlipRecord, ...]:
    """สร้างสลิปตัวอย่างจริงๆ (เก็บผลไว้ใน cache เพราะหน้าเว็บเรียกบ่อย)

    คืน tuple ไม่ใช่ list เพราะ lru_cache ต้องคืนค่าที่แก้ไม่ได้ กันคนเรียกเผลอแก้ข้อมูลใน cache
    """
    rng = random.Random(463)  # seed คงที่ (เลขรหัสวิชา) → สุ่มได้ชุดเดิมทุกครั้ง
    slips: list[SlipRecord] = []
    for back in range(days, -1, -1):  # ไล่จากวันเก่าสุดมาถึงวันนี้
        day = today - timedelta(days=back)
        # วันนี้ให้มีอย่างน้อย 3 ใบ หน้าจอจะได้ไม่ว่างตอนเดโม (วันอื่นมี 0–8 ใบ)
        for _ in range(rng.randint(3, 8) if back == 0 else rng.randint(0, 8)):
            # เวลาร้านเปิด 08:00–22:59
            created = datetime.combine(day, time(rng.randint(8, 22), rng.randint(0, 59)), BKK)
            # สัดส่วนผล: ผ่าน 85% / รอตรวจ 10% / ไม่ผ่าน 5%
            verdict = rng.choices(
                [Verdict.PASSED, Verdict.SUSPICIOUS, Verdict.FAILED], weights=[85, 10, 5]
            )[0]
            slips.append(
                SlipRecord(
                    trans_ref=f"SAMPLE{len(slips):06d}",  # เลขไม่ซ้ำกัน ขึ้นต้น SAMPLE ให้รู้ว่าไม่ใช่ของจริง
                    bank=rng.choice(BANKS),
                    amount=Decimal(rng.choice(AMOUNTS)),
                    verdict=verdict,
                    created_at=created,
                )
            )
    return tuple(slips)
