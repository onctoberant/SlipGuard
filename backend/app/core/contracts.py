"""Type ที่ทุกคนใช้ร่วมกัน ทุกส่วนต้องรับ/ส่งข้อมูลตามนี้

แก้ไฟล์นี้ต้องบอกคน A ก่อน เพราะกระทบทุกคน
"""

from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, Field


class Verdict(str, Enum):
    PASSED = "passed"          # ✅ ผ่าน
    SUSPICIOUS = "suspicious"  # ⚠️ น่าสงสัย รอแม่ค้าตรวจ
    FAILED = "failed"          # ❌ ไม่ผ่าน


class LayerResult(BaseModel):
    """ผลตรวจของแต่ละชั้น L1–L7"""

    layer: str                       # เช่น "L1_precheck", "L6_transaction"
    passed: bool
    risk: int = Field(0, ge=0, le=100)  # 0 = ปลอดภัย, 100 = ปลอมแน่นอน
    reason: str = ""                 # เหตุผลสั้น ๆ ภาษาไทย


class SlipData(BaseModel):
    """ข้อมูลที่อ่านได้จากสลิป (คน C ส่งให้คน D)"""

    trans_ref: str | None = None
    bank: str | None = None
    amount: Decimal | None = None


class CheckResult(BaseModel):
    """ผลตัดสินสุดท้าย (คน D ส่งให้คน B เอาไปตอบลูกค้า)"""

    verdict: Verdict
    fraud_score: int = Field(ge=0, le=100)
    reasons: list[str] = []
    layers: list[LayerResult] = []
