"""ตารางเก็บสลิป 

เก็บสลิปทุกใบ รวมใบที่ไม่ผ่าน เพื่อใช้เช็กสลิปซ้ำ สรุปยอด ทำคิวรอตรวจ และวิเคราะห์ว่าระบบผิดตรงไหน
ค่า verdict ใช้ตาม Verdict ใน app/core/contracts.py: passed / suspicious / failed
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, DateTime, Index, Numeric, SmallInteger, String, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# สลิปที่ผ่านแล้ว หรือรอแม่ค้าตรวจ ถือว่าเลขอ้างอิงนั้นถูกใช้ไปแล้ว
ACTIVE = "verdict IN ('passed', 'suspicious')"


class Base(DeclarativeBase):
    pass


class Slip(Base):
    __tablename__ = "slips"

    id: Mapped[int] = mapped_column(primary_key=True)

    # มาจาก LINE
    shop_id: Mapped[str] = mapped_column(String(64))
    line_user_id: Mapped[str] = mapped_column(String(64))
    line_message_id: Mapped[str] = mapped_column(String(64), unique=True)  # กัน LINE ส่ง webhook ซ้ำ
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # มาจาก SlipData (อ่านไม่ได้ = NULL)
    trans_ref: Mapped[str | None] = mapped_column(String(64))
    bank: Mapped[str | None] = mapped_column(String(32))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))

    # มาจาก CheckResult
    verdict: Mapped[str] = mapped_column(String(16))
    fraud_score: Mapped[int] = mapped_column(SmallInteger)
    reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    layers: Mapped[list[dict]] = mapped_column(JSON, default=list)  # ผลแต่ละชั้น L1–L7 ไว้ทำ error analysis

    # แม่ค้ากดตรวจเองจากคิว
    merchant_verdict: Mapped[str | None] = mapped_column(String(16))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_slips_shop_received", "shop_id", "received_at"),  # สรุปยอดรายวัน/เดือน/ปี
        Index("ix_slips_trans_ref", "trans_ref"),                   # หาสลิปซ้ำ
        # กันสลิปซ้ำชั้นสุดท้าย: เลขอ้างอิงเดียวกันจะ "ผ่าน/รอตรวจ" ได้แค่ใบเดียว
        Index(
            "uq_slips_active_trans_ref",
            "trans_ref",
            unique=True,
            postgresql_where=text(ACTIVE),
            sqlite_where=text(ACTIVE),
        ),
    )