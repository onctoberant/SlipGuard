"""LINE webhook (แพรว)

ขาเข้า : ตรวจ X-Line-Signature → ตอบ LINE 200 ทันที → งานที่เหลือทำใน background
รูปสลิป : หาร้าน → เช็กส่งซ้ำ → ดาวน์โหลดรูป → run_pipeline (บีม/ชิชา) → verify_slip (วี)
          → ตอบลูกค้า ✅⚠️❌ (reply ไม่กินโควตา) → ถ้า ⚠️/❌ แจ้งแม่ค้า (push กินโควตา)
ข้อความ : "ยอดวันนี้ / ยอดเดือนนี้ / ยอดปีนี้" จากแม่ค้า → ตอบยอดสรุป (ฟังก์ชันของแอ๊น)

กติกาความปลอดภัย:
- เชื่อ destination / ข้อมูลใน body ได้ หลังตรวจ signature ผ่านแล้วเท่านั้น
- ระบบพังกลางทาง = ตอบ ⚠️ ให้ร้านตรวจเอง ห้ามตอบ ✅
- คำสั่งดูยอดตอบเฉพาะแม่ค้าของร้าน (merchant_user_id) คนอื่นดูยอดร้านไม่ได้
"""

import base64
import hashlib
import hmac
import json
import logging
import time

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from app.core.config import settings
from app.verify.db import open_session
from app.verify.receiver import find_shop_by_destination
from app.verify.save import AlreadyProcessed
from app.verify.service import is_already_processed, verify_slip
from app.vision.pipeline import run_pipeline

logger = logging.getLogger("uvicorn.error")  # ใช้ logger ของ uvicorn จะได้เห็นใน docker logs
router = APIRouter(tags=["line"])

LINE_CONTENT_URL = "https://api-data.line.me/v2/bot/message/{message_id}/content"
LINE_REPLY_URL = "https://api.line.me/v2/bot/message/reply"
LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"

# คำสั่งดูยอด (ปุ่ม Rich Menu ส่งข้อความเหล่านี้) → period ที่ส่งให้ฟังก์ชันของแอ๊น
PERIOD_COMMANDS = {"ยอดวันนี้": "day", "ยอดเดือนนี้": "month", "ยอดปีนี้": "year"}

# ข้อความตอบลูกค้า
DOWNLOAD_FAILED_TEXT = "รับรูปไม่ได้ค่ะ 🙏 รบกวนส่งรูปสลิปใหม่อีกครั้งนะคะ"
SYSTEM_ERROR_TEXT = "⚠️ ได้รับสลิปแล้วค่ะ แต่ระบบตรวจอัตโนมัติไม่ได้ตอนนี้ ร้านจะตรวจสอบให้อีกครั้งนะคะ"
MERCHANT_ONLY_TEXT = "คำสั่งนี้ใช้ได้เฉพาะเจ้าของร้านค่ะ"
MAX_REASONS = 3  # เหตุผลที่โชว์ลูกค้าสูงสุดกี่ข้อ (ข้อความยาวไปอ่านยาก)


# ---------------------------------------------------------------- คุยกับ LINE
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


def _post_line(url: str, payload: dict) -> bool:
    """ส่งคำขอไป LINE · พลาดแค่ log ไม่ทำให้ระบบล่ม (คืน False)"""
    headers = {"Authorization": f"Bearer {settings.line_channel_access_token}"}
    try:
        resp = httpx.post(url, json=payload, headers=headers, timeout=10)
        resp.raise_for_status()
    except httpx.HTTPError:
        logger.exception("LINE API failed: %s", url)
        return False
    return True


def reply_message(reply_token: str, text: str) -> bool:
    """ตอบกลับข้อความที่ลูกค้าส่งมา · reply ไม่กินโควตา แต่ใช้ reply_token ได้ครั้งเดียว และหมดอายุเร็ว"""
    if not reply_token:
        return False
    return _post_line(LINE_REPLY_URL, {
        "replyToken": reply_token,
        "messages": [{"type": "text", "text": text}],
    })


def push_message(to: str, text: str) -> bool:
    """ส่งข้อความหาใครก็ได้ที่เป็นเพื่อนกับ OA · **กินโควตาข้อความ** → ใช้แค่แจ้งเตือนแม่ค้า"""
    if not to:
        return False
    return _post_line(LINE_PUSH_URL, {"to": to, "messages": [{"type": "text", "text": text}]})


# ---------------------------------------------------------------- ข้อความ
def verdict_of(result) -> str:
    """ดึงผลตัดสินเป็นข้อความ passed / suspicious / failed"""
    verdict = result.verdict
    return getattr(verdict, "value", verdict)


def format_amount(amount) -> str:
    return f"{amount:,.2f} บาท" if amount is not None else "อ่านยอดไม่ได้"


def customer_text(result, slip_data) -> str:
    """ข้อความตอบลูกค้าตามผลตัดสินของวี"""
    verdict = verdict_of(result)
    reasons = list(result.reasons or [])[:MAX_REASONS]
    reason_lines = "\n".join(f"• {r}" for r in reasons)
    amount = format_amount(getattr(slip_data, "amount", None))
    if verdict == "passed":
        return f"✅ สลิปผ่านการตรวจค่ะ\nยอด {amount}\nขอบคุณที่อุดหนุนนะคะ 🙏"
    if verdict == "failed":
        return f"❌ สลิปไม่ผ่านการตรวจค่ะ\n{reason_lines}\nหากโอนจริง กรุณาติดต่อร้านค่ะ"
    # suspicious หรือค่าอื่นที่ไม่รู้จัก → ⚠️ เสมอ (ไม่ตอบ ✅ ถ้าไม่แน่ใจ)
    return f"⚠️ ได้รับสลิปแล้วค่ะ ร้านจะตรวจสอบอีกครั้ง\n{reason_lines}"


def merchant_text(result, slip_data, customer_id: str) -> str:
    """ข้อความแจ้งแม่ค้าเมื่อเจอสลิป ⚠️/❌ · โชว์แค่ท้าย userId ลูกค้า (ไม่เปิดเผยทั้งหมด)"""
    icon = "❌" if verdict_of(result) == "failed" else "⚠️"
    reasons = "\n".join(f"• {r}" for r in list(result.reasons or [])[:MAX_REASONS])
    ref = getattr(slip_data, "trans_ref", None) or "-"
    return (
        f"🔔 แจ้งเตือนสลิป {icon}\n"
        f"ลูกค้า: …{customer_id[-4:]}\n"
        f"ยอด: {format_amount(getattr(slip_data, 'amount', None))}\n"
        f"เลขอ้างอิง: {ref}\n"
        f"{reasons}\n"
        f"กรุณาเช็กในแอปธนาคารก่อนส่งของค่ะ"
    )


def summary_text(session, shop_id: str, period: str) -> str:
    """ข้อความยอดสรุป จากฟังก์ชันของแอ๊น

    summarize() อยู่ใน app/api/store.py (อ่านตาราง slips) · summary_message() อยู่ใน app/api/summary.py (จัดข้อความ)
    period = "day" / "month" / "year" · เรียกไม่ได้ → ตอบว่ายังไม่พร้อม (ไม่ล่ม)
    """
    try:
        from app.api.store import summarize
        from app.api.summary import summary_message
        return summary_message(summarize(session, shop_id, period))
    except Exception:  # noqa: BLE001 — ส่วนนี้ห้ามทำให้ webhook ล่ม
        logger.exception("summary failed: shop=%s period=%s", shop_id, period)
        return "ยังดูยอดไม่ได้ตอนนี้ค่ะ ลองใหม่อีกครั้งภายหลังนะคะ"


# ---------------------------------------------------------------- งานใน background
def handle_image(event: dict, destination: str) -> None:
    """รูปสลิป 1 ใบ: หาร้าน → เช็กส่งซ้ำ → ดาวน์โหลด → ตรวจ → ตอบลูกค้า → (⚠️/❌) แจ้งแม่ค้า"""
    started = time.perf_counter()
    message_id = event["message"]["id"]
    reply_token = event.get("replyToken", "")
    user_id = event.get("source", {}).get("userId", "")

    with open_session() as session:
        shop = find_shop_by_destination(session, destination)
        if shop is None:
            logger.warning("unknown shop: destination=%s", destination)
            return
        # จด userId แม่ค้าไว้ตอนนี้ เพราะ verify_slip() commit แล้วปิด session ไป
        # ถ้าไปอ่าน shop.merchant_user_id หลังออกจาก with จะได้ DetachedInstanceError
        merchant_id = shop.merchant_user_id
        # LINE ส่ง event เดิมซ้ำได้ → เคยตรวจแล้วจบเลย (ไม่ดึงรูป ไม่ตรวจซ้ำ ไม่ตอบซ้ำ)
        if is_already_processed(session, message_id):
            logger.info("already processed: message_id=%s", message_id)
            return

        try:
            image = download_image(message_id, settings.line_channel_access_token)
        except httpx.HTTPError:
            logger.exception("download image failed: message_id=%s", message_id)
            reply_message(reply_token, DOWNLOAD_FAILED_TEXT)
            return

        try:
            slip_data, vision_layers = run_pipeline(image)        # L1–L5 (บีม + ชิชา)
            result = verify_slip(                                 # L6–L7 + decide + บันทึก (วี)
                session, shop=shop, line_user_id=user_id, line_message_id=message_id,
                slip_data=slip_data, vision_layers=vision_layers,
            )
        except AlreadyProcessed:
            # webhook ซ้ำเข้ามาพร้อมกันเป๊ะ อีกตัวบันทึกไปแล้ว → ไม่ตอบซ้ำ
            logger.info("already processed (at save): message_id=%s", message_id)
            return
        except Exception:  # noqa: BLE001 — ห้ามล่มเงียบ: ลูกค้าต้องได้คำตอบ และห้ามได้ ✅
            logger.exception("check slip failed: message_id=%s", message_id)
            reply_message(reply_token, SYSTEM_ERROR_TEXT)
            push_message(merchant_id, "🔔 มีสลิปที่ระบบตรวจไม่ได้ กรุณาตรวจเองค่ะ")
            return

    reply_message(reply_token, customer_text(result, slip_data))
    if verdict_of(result) != "passed":
        push_message(merchant_id, merchant_text(result, slip_data, user_id))

    # เวลาตั้งแต่เริ่มทำงานจนตอบลูกค้า (ไว้คำนวณ p50/p95 ใน A6: grep "slip_timing" ใน docker logs)
    elapsed_ms = (time.perf_counter() - started) * 1000
    logger.info("slip_timing message_id=%s verdict=%s total_ms=%.0f",
                message_id, verdict_of(result), elapsed_ms)


def handle_text(event: dict, destination: str) -> None:
    """ข้อความตัวหนังสือ: ตอบเฉพาะคำสั่งดูยอด และเฉพาะแม่ค้าของร้าน · ข้อความอื่นไม่ตอบ"""
    text = event.get("message", {}).get("text", "").strip()
    period = PERIOD_COMMANDS.get(text)
    if period is None:
        return
    reply_token = event.get("replyToken", "")
    user_id = event.get("source", {}).get("userId", "")

    with open_session() as session:
        shop = find_shop_by_destination(session, destination)
        if shop is None:
            return
        if not shop.merchant_user_id or user_id != shop.merchant_user_id:
            reply_message(reply_token, MERCHANT_ONLY_TEXT)
            return
        message = summary_text(session, shop.id, period)
    reply_message(reply_token, message)


# ---------------------------------------------------------------- endpoint
@router.post("/webhooks/line")
async def line_webhook(request: Request, background: BackgroundTasks):
    body = await request.body()  # ต้องใช้ body ดิบ ห้ามใช้ request.json() ก่อนตรวจ signature
    signature = request.headers.get("X-Line-Signature", "")
    if not verify_signature(body, signature, settings.line_channel_secret):
        raise HTTPException(status_code=400, detail="invalid signature")

    payload = json.loads(body)
    destination = payload.get("destination", "")
    for event in payload.get("events", []):
        if event.get("type") != "message":
            continue
        message_type = event.get("message", {}).get("type")
        if message_type == "image":
            background.add_task(handle_image, event, destination)  # ตอบ LINE ก่อน แล้วค่อยทำงาน
        elif message_type == "text":
            background.add_task(handle_text, event, destination)
    return {"ok": True}