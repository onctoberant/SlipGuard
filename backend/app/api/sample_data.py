"""ข้อมูลสลิปตัวอย่างสำหรับทดสอบ API สรุปยอด (แอ๊น)

ใช้ไปก่อนจนกว่าตารางฐานข้อมูลของวี (models.py) จะพร้อม
สุ่มแบบกำหนด seed ทุกครั้งจึงได้ข้อมูลชุดเดิมสำหรับวันเดียวกัน
"""

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from functools import lru_cache

from app.core.contracts import Verdict

BKK = timezone(timedelta(hours=7))  # ไทยไม่มี daylight saving ใช้ +07:00 ได้ตลอด

BANKS = ["KBANK", "SCB", "BBL", "KTB", "BAY", "TTB"]
AMOUNTS = [59, 89, 120, 150, 199, 250, 299, 350, 490, 590, 890, 1200, 1590]


@dataclass(frozen=True)
class SlipRecord:
    """สลิปหนึ่งใบที่ตรวจแล้ว (โครงเดียวกับที่คาดว่าจะเก็บใน DB)"""

    trans_ref: str
    bank: str
    amount: Decimal
    verdict: Verdict
    created_at: datetime  # ต้องมี timezone เสมอ


def sample_slips(today: date | None = None, days: int = 400) -> list[SlipRecord]:
    """สลิปตัวอย่างย้อนหลัง `days` วันนับจาก `today` (ค่าเริ่มต้น = วันนี้ตามเวลาไทย)"""
    if today is None:
        today = datetime.now(BKK).date()
    return list(_generate(today, days))


@lru_cache(maxsize=4)
def _generate(today: date, days: int) -> tuple[SlipRecord, ...]:
    rng = random.Random(463)
    slips: list[SlipRecord] = []
    for back in range(days, -1, -1):
        day = today - timedelta(days=back)
        # วันนี้ให้มีอย่างน้อย 3 ใบ หน้าจอจะได้ไม่ว่างตอนเดโม
        for _ in range(rng.randint(3, 8) if back == 0 else rng.randint(0, 8)):
            created = datetime.combine(day, time(rng.randint(8, 22), rng.randint(0, 59)), BKK)
            verdict = rng.choices(
                [Verdict.PASSED, Verdict.SUSPICIOUS, Verdict.FAILED], weights=[85, 10, 5]
            )[0]
            slips.append(
                SlipRecord(
                    trans_ref=f"SAMPLE{len(slips):06d}",
                    bank=rng.choice(BANKS),
                    amount=Decimal(rng.choice(AMOUNTS)),
                    verdict=verdict,
                    created_at=created,
                )
            )
    return tuple(slips)
