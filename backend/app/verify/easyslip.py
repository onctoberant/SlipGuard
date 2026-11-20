""" ถามธนาคารผ่าน EasySlip API v2 

ส่งข้อความใน QR ของสลิป (qr_payload) ไปให้ EasySlip → ได้ข้อมูลจริงจากธนาคารกลับมา
แปลงคำตอบเป็น BankRecord หน้าตาเดียวกับ FakeSlipVerifier → check_bank() ใช้ได้ทันทีไม่ต้องแก้

เอกสาร API: https://document.easyslip.com/en/v2/verify/bank/payload
    POST https://api.easyslip.com/v2/verify/bank
    header  Authorization: Bearer <SLIP_API_KEY>
    body    {"payload": "<ข้อความใน QR>"}

กติกาแปลงคำตอบ (ไม่ลงโทษลูกค้าเพราะระบบเราเอง/API มีปัญหา):
    200 + success          → BankRecord (ตรวจผ่าน)
    404 SLIP_NOT_FOUND     → BankNotFound     → L6 risk 100 ❌ (ธนาคารไม่มีรายการนี้)
    อย่างอื่นทั้งหมด        → BankUnavailable  → L6 risk 0 แต่ไม่ผ่าน → สูงสุด ⚠️
      (เน็ตล่ม, key ผิด 401, หมดโควตา, SLIP_PENDING ของ BBL ที่เพิ่งโอน < 5 นาที, คำตอบหน้าตาแปลก)
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.verify.bank import BankNotFound, BankRecord, BankUnavailable

DEFAULT_URL = "https://api.easyslip.com/v2/verify/bank"
TIMEOUT_SECONDS = 10  # รอนานกว่านี้ถือว่าล่ม (เป้าตอบลูกค้า ≤ 5 วินาที จึงไม่ควรรอนาน)

# ฟังก์ชันส่ง POST: รับ (url, headers, body) คืน (status code, JSON ที่ตอบกลับ)
# แยกออกมาเป็นพารามิเตอร์ เพื่อให้เทสต์ส่งตัวปลอมเข้าไปได้ ไม่ต้องต่อเน็ตจริง ไม่เปลืองโควตา
HttpPost = Callable[[str, dict[str, str], dict[str, Any]], tuple[int, dict[str, Any]]]


def _httpx_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """ตัวส่งจริงด้วย httpx (import ข้างในฟังก์ชัน เพราะเทสต์ไม่ได้ใช้ตัวนี้)"""
    import httpx

    try:
        response = httpx.post(url, headers=headers, json=body, timeout=TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:  # ต่อไม่ติด / รอนานเกิน
        raise BankUnavailable(f"ต่อ API ตรวจสลิปไม่ได้: {exc}") from exc
    try:
        data = response.json()
    except ValueError:  # ตอบกลับมาไม่ใช่ JSON (เช่นหน้า error HTML)
        data = {}
    return response.status_code, data if isinstance(data, dict) else {}


class EasySlipVerifier:
    """ตัวถามธนาคารตัวจริง มีฟังก์ชัน verify() เหมือน FakeSlipVerifier (ตาม SlipVerifier Protocol)"""

    def __init__(self, api_key: str, url: str | None = None, http_post: HttpPost | None = None):
        self.api_key = api_key
        self.url = url or DEFAULT_URL
        self.http_post = http_post or _httpx_post

    def verify(self, qr_payload: str) -> BankRecord:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        status, data = self.http_post(self.url, headers, {"payload": qr_payload})

        if status == 200 and data.get("success"):
            raw_slip = (data.get("data") or {}).get("rawSlip") or {}
            return parse_raw_slip(raw_slip)

        code = (data.get("error") or {}).get("code", "")
        if code == "SLIP_NOT_FOUND":
            raise BankNotFound(qr_payload)
        raise BankUnavailable(f"EasySlip ตอบ {status} {code}".strip())


def parse_raw_slip(raw: dict[str, Any]) -> BankRecord:
    """แปลง data.rawSlip ของ EasySlip เป็น BankRecord"""
    try:
        trans_ref = str(raw["transRef"])
        # API ส่งยอดเป็นตัวเลขทศนิยม (float) → แปลงผ่าน str ก่อน กันเศษเพี้ยน เช่น 0.1 + 0.2
        amount = Decimal(str(raw["amount"]["amount"]))
    except (KeyError, TypeError, InvalidOperation) as exc:
        # คำตอบไม่มีช่องที่ต้องใช้ = เราตรวจไม่ได้ ไม่ใช่ความผิดของลูกค้า → ไม่ลงโทษ
        raise BankUnavailable("คำตอบจาก API ตรวจสลิปไม่มีข้อมูลที่ต้องใช้") from exc

    account = (raw.get("receiver") or {}).get("account") or {}
    # บัญชีผู้รับ: โอนเข้าบัญชีธนาคารอยู่ที่ account.bank.account (ปิดบางหลัก เช่น "xxx-x-x5678-x")
    # โอนเข้าพร้อมเพย์บางเจ้าอยู่ที่ account.proxy.account → ลองทั้งสองที่
    receiver_account = (account.get("bank") or {}).get("account") or (account.get("proxy") or {}).get("account")

    return BankRecord(
        trans_ref=trans_ref,
        amount=amount,
        transferred_at=_parse_date(raw.get("date")),
        receiver_account=receiver_account,
        receiver_name=(account.get("name") or {}).get("th"),
    )


def _parse_date(value: Any) -> datetime | None:
    """'2024-01-15T14:30:00+07:00' → datetime ที่มีเขตเวลา · อ่านไม่ได้ = None (check_slip_age จะไปใช้เวลาจาก OCR แทน)"""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None