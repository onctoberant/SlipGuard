"""LINE webhook (คน B)

TODO คน B:
- ตรวจ X-Line-Signature ด้วย LINE_CHANNEL_SECRET
- รับ event รูปภาพ → ดาวน์โหลดรูป → ส่งให้ vision/verify ตรวจ
- ตอบลูกค้าด้วย Flex Message ✅ / ⚠️ / ❌
- คำสั่ง "ยอดวันนี้" / "ยอดเดือนนี้" / "ยอดปีนี้" ของแม่ค้า
"""

from fastapi import APIRouter, Request

router = APIRouter(tags=["line"])


@router.post("/webhooks/line")
async def line_webhook(request: Request):
    body = await request.json()
    # TODO: ตรวจ signature ก่อนทำอย่างอื่น
    for event in body.get("events", []):
        print("event:", event.get("type"))
    return {"ok": True}
