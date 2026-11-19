"""ใส่สลิปตัวอย่างลงตาราง slips ในฐานข้อมูลจริง เพื่อดูหน้าเว็บสรุปยอด (แอ๊น)

ทำไมต้องมี: ตอนยังไม่ได้ต่อ LINE ครบวง ตาราง slips ยังว่าง หน้าเว็บจะขึ้นยอด 0 ทุกช่อง
สคริปต์นี้สร้างตาราง (ถ้ายังไม่มี) แล้วใส่สลิปตัวอย่าง → หน้าเว็บอ่านจากฐานข้อมูลจริงได้ทันที

วิธีใช้ (รันใน docker ตอน docker compose up อยู่):
    docker compose run --rm api python -m app.api.seed_demo            ใส่ข้อมูลตัวอย่าง 120 วันย้อนหลัง
    docker compose run --rm api python -m app.api.seed_demo --days 30  ใส่ 30 วัน
    docker compose run --rm api python -m app.api.seed_demo --clear    ลบข้อมูลตัวอย่างออกอย่างเดียว

ปลอดภัยกับข้อมูลจริง:
- ทุกแถวที่สคริปต์ใส่มี line_message_id ขึ้นต้นด้วย "DEMO-" และลบเฉพาะแถวแบบนี้เท่านั้น
- รันซ้ำได้ ไม่เกิดแถวซ้ำ (ลบของเก่าก่อนใส่ใหม่ทุกครั้ง)
- **ก่อน demo จริงวันอังคาร ให้รัน --clear** ยอดบนเว็บจะได้เป็นสลิปที่ส่งผ่าน LINE จริงเท่านั้น
"""

import argparse
import os
from datetime import timezone

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.api.sample_data import SAMPLE_REASONS, SAMPLE_SCORES, sample_slips
from app.verify.db import create_tables, get_engine
from app.verify.models import Slip

# ป้ายที่ใช้แยกข้อมูลตัวอย่างออกจากสลิปจริง
DEMO_PREFIX = "DEMO-"


def seed(session: Session, shop_id: str, days: int, clear_only: bool = False) -> tuple[int, int]:
    """ลบข้อมูลตัวอย่างเก่า แล้วใส่ใหม่ (ถ้าไม่ใช่ clear_only)

    คืน (จำนวนแถวที่ลบ, จำนวนแถวที่ใส่) · ไม่ commit เอง ให้คนเรียกเป็นคน commit
    (แบบเดียวกับ save_slip() ของวี) เทสต์จะได้ rollback ได้
    """
    # 1) ลบเฉพาะแถวที่ line_message_id ขึ้นต้นด้วย DEMO- (สลิปจริงจาก LINE ไม่โดนลบ)
    removed = session.execute(
        delete(Slip).where(Slip.line_message_id.like(f"{DEMO_PREFIX}%"))
    ).rowcount or 0
    if clear_only:
        return removed, 0

    # 2) แปลงสลิปตัวอย่าง (SlipRecord) เป็นแถวในตาราง slips ทีละใบ
    records = sample_slips(days=days)
    for rec in records:
        session.add(
            Slip(
                shop_id=shop_id,
                line_user_id="DEMO-CUSTOMER",  # ไม่ใช่ userId ของ LINE จริง
                line_message_id=f"{DEMO_PREFIX}{rec.trans_ref}",
                # ใส่เวลาเองแทน server_default เพื่อกระจายย้อนหลังหลายวัน
                # แปลงเป็น UTC ก่อน: Postgres แปลงให้เองได้ แต่ SQLite (ในเทสต์) จะเก็บตัวเลขเวลาไทยไปตรงๆ
                received_at=rec.created_at.astimezone(timezone.utc),
                trans_ref=rec.trans_ref,  # ขึ้นต้น SAMPLE ไม่ชนกับเลขอ้างอิงจริงของธนาคาร
                bank=rec.bank,
                amount=rec.amount,
                verdict=rec.verdict.value,
                fraud_score=SAMPLE_SCORES[rec.verdict],
                reasons=list(SAMPLE_REASONS[rec.verdict]),
                layers=[],  # ข้อมูลตัวอย่างไม่มีผลรายชั้น
            )
        )
    session.flush()  # ส่ง INSERT ไปฐานข้อมูล (ยังไม่ commit) ถ้ามี error จะเห็นตรงนี้
    return removed, len(records)


def main(argv: list[str] | None = None) -> None:
    """อ่านคำสั่งจาก command line แล้วรัน seed()"""
    parser = argparse.ArgumentParser(description="ใส่/ลบสลิปตัวอย่างในตาราง slips")
    parser.add_argument("--shop", default=os.getenv("SHOP_ID", "shop-1"), help="shop_id (ค่าเริ่มต้น SHOP_ID ใน .env)")
    parser.add_argument("--days", type=int, default=120, help="ย้อนหลังกี่วัน (ค่าเริ่มต้น 120)")
    parser.add_argument("--clear", action="store_true", help="ลบข้อมูลตัวอย่างอย่างเดียว ไม่ใส่ใหม่")
    args = parser.parse_args(argv)

    engine = get_engine()
    create_tables(engine)  # สร้างตาราง slips/shops ถ้ายังไม่มี (มีแล้วไม่ทำอะไร)
    with Session(engine) as session:
        removed, added = seed(session, args.shop, args.days, clear_only=args.clear)
        session.commit()  # บันทึกจริงทีเดียวตอนจบ ถ้าพังกลางทางจะไม่มีข้อมูลครึ่งๆ กลางๆ
    print(f"ลบข้อมูลตัวอย่างเดิม {removed} แถว · ใส่ใหม่ {added} แถว (ร้าน {args.shop})")


# รันด้วย python -m app.api.seed_demo จะเข้าเงื่อนไขนี้ (import จากไฟล์อื่นจะไม่รัน)
if __name__ == "__main__":
    main()
