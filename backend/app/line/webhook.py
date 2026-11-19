"""LINE webhook (แพรว)

Sprint 1: ตรวจ X-Line-Signature + รับรูปสลิป
ถัดไป: หาร้านจาก destination (หลัง PR #9), ส่งรูปให้ pipeline, ตอบการ์ด ✅⚠️❌
"""

import base64
import hashlib
import hmac
import json
import logging

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from app.core.config import settings

logger = logging.getLogger("uvicorn.error")  # ใช้ logger ของ uvicorn จะได้เห็นใน docker logs
router = APIRouter(tags=["line"])

LINE_CONTENT_URL = "https://api-data.line.me/v2/bot/message/{message_id}/content"


def verify_signature(body: bytes, signature: str, channel_secret: str) -> bool:
    """เช็กว่า request มาจาก LINE จริง: เอา body ดิบไปทำ HMAC-SHA256 ด้วย secret แล้วแปลงเป็น base64 ต้องตรงกับ header"""
    if not signature or not channel_secret:
        return False
    digest = hmac.new(channel_secret.encode("utf-8"), body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(expected, signature)


def download_image(message_id: str, access_token: str) -> bytes:
    """ดาวน์โหลดรูปที่ลูกค้าส่งมาจาก LINE"""
    url = LINE_CONTENT_URL.format(message_id=message_id)
    resp = httpx.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=10)
    resp.raise_for_status()
    return resp.content


def handle_image(event: dict, destination: str) -> None:
    """ทำงานหลังตอบ LINE ไปแล้ว: ดาวน์โหลดรูป → (Sprint ถัดไป) ส่งให้ pipeline"""
    message_id = event["message"]["id"]
    try:
        image = download_image(message_id, settings.line_channel_access_token)
    except httpx.HTTPError:
        logger.exception("download image failed: message_id=%s", message_id)
        return
    logger.info("got image: message_id=%s bytes=%d destination=%s", message_id, len(image), destination)
    # TODO: find_shop_by_destination → pipeline → verify_slip → ตอบการ์ด


@router.post("/webhooks/line")
async def line_webhook(request: Request, background: BackgroundTasks):
    body = await request.body()  # ต้องใช้ body ดิบ ห้ามใช้ request.json() ก่อนตรวจ signature
    signature = request.headers.get("X-Line-Signature", "")
    if not verify_signature(body, signature, settings.line_channel_secret):
        raise HTTPException(status_code=400, detail="invalid signature")

    payload = json.loads(body)
    destination = payload.get("destination", "")
    for event in payload.get("events", []):
        if event.get("type") == "message" and event.get("message", {}).get("type") == "image":
            background.add_task(handle_image, event, destination)  # ตอบ LINE ก่อน แล้วค่อยดาวน์โหลด
    return {"ok": True}