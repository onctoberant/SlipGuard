"""เทสต์ LINE webhook (แพรว)

แทนของจริงทุกอย่างด้วยของปลอม (ฐานข้อมูล, pipeline, verify_slip, LINE API)
→ ไม่ต้องมี .env, ไม่ต่อเน็ต, ไม่ต้องมีฐานข้อมูล · เช็กแค่ว่า webhook เรียกถูกลำดับและตอบถูก
"""
import base64
import hashlib
import hmac
import json
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from app.line import webhook

SECRET = "test-secret"
TOKEN = "test-token"
SHOP_DESTINATION = "Ushop"
MERCHANT = "Umerchant0001"
CUSTOMER = "Ucustomer9999"


def sign(body: bytes, secret: str = SECRET) -> str:
    """สร้าง signature แบบเดียวกับที่ LINE ทำ"""
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def image_event(message_id: str = "m1") -> dict:
    return {"type": "message", "replyToken": "r1", "source": {"userId": CUSTOMER},
            "message": {"type": "image", "id": message_id}}


def text_event(text: str, user_id: str = MERCHANT) -> dict:
    return {"type": "message", "replyToken": "r2", "source": {"userId": user_id},
            "message": {"type": "text", "id": "t1", "text": text}}


@pytest.fixture
def fake(monkeypatch):
    """แทนของจริงด้วยของปลอม แล้วจดว่าถูกเรียกอะไรบ้าง · ปรับพฤติกรรมผ่าน fake.state"""
    calls = SimpleNamespace(replies=[], pushes=[], downloads=[], verify=[])
    state = SimpleNamespace(
        shop=SimpleNamespace(id="shop-1", merchant_user_id=MERCHANT),
        processed=False, verdict="passed", reasons=[], session_open=False,
        download_error=False, pipeline_error=None, verify_error=None,
    )
    monkeypatch.setattr(webhook, "settings", SimpleNamespace(
        line_channel_secret=SECRET, line_channel_access_token=TOKEN))

    @contextmanager
    def fake_open_session():
        state.session_open = True
        try:
            yield "SESSION"
        finally:
            state.session_open = False

    def fake_download(message_id, token):
        calls.downloads.append((message_id, token))
        if state.download_error:
            raise httpx.HTTPError("boom")
        return b"image-bytes"

    def fake_pipeline(image):
        if state.pipeline_error:
            raise state.pipeline_error
        return SimpleNamespace(amount=Decimal("1250.00"), trans_ref="REF123"), ["L1", "L2"]

    def fake_verify(session, **kwargs):
        calls.verify.append(kwargs)
        if state.verify_error:
            raise state.verify_error
        return SimpleNamespace(verdict=SimpleNamespace(value=state.verdict), reasons=state.reasons)

    monkeypatch.setattr(webhook, "open_session", fake_open_session)
    monkeypatch.setattr(webhook, "find_shop_by_destination",
                        lambda session, d: state.shop if d == SHOP_DESTINATION else None)
    monkeypatch.setattr(webhook, "is_already_processed", lambda session, mid: state.processed)
    monkeypatch.setattr(webhook, "download_image", fake_download)
    monkeypatch.setattr(webhook, "run_pipeline", fake_pipeline)
    monkeypatch.setattr(webhook, "verify_slip", fake_verify)
    monkeypatch.setattr(webhook, "reply_message",
                        lambda token, text: calls.replies.append((token, text)) or True)
    monkeypatch.setattr(webhook, "push_message",
                        lambda to, text: calls.pushes.append((to, text)) or True)
    return SimpleNamespace(calls=calls, state=state)


@pytest.fixture
def client(fake):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(webhook.router)
    return TestClient(app)


def post(client, payload: dict, secret: str = SECRET, signature: str | None = None):
    body = json.dumps(payload).encode()
    headers = {} if signature == "" else {"X-Line-Signature": signature or sign(body, secret)}
    return client.post("/webhooks/line", content=body, headers=headers)


# ---------------------------------------------------------------- signature
def test_signature_correct():
    assert webhook.verify_signature(b'{"a":1}', sign(b'{"a":1}'), SECRET)


def test_signature_wrong_secret():
    assert not webhook.verify_signature(b'{"a":1}', sign(b'{"a":1}', "other"), SECRET)


def test_signature_body_tampered():
    assert not webhook.verify_signature(b'{"a":2}', sign(b'{"a":1}'), SECRET)


def test_signature_empty_secret_fails_closed():
    assert not webhook.verify_signature(b"x", sign(b"x", ""), "")


# ---------------------------------------------------------------- endpoint
def test_endpoint_bad_signature_400(client):
    assert post(client, {"events": []}, secret="wrong").status_code == 400


def test_endpoint_missing_header_400(client):
    assert post(client, {"events": []}, signature="").status_code == 400


def test_endpoint_verify_button_empty_events_200(client, fake):
    assert post(client, {"destination": SHOP_DESTINATION, "events": []}).status_code == 200
    assert fake.calls.downloads == []


def test_endpoint_image_runs_full_flow(client, fake):
    resp = post(client, {"destination": SHOP_DESTINATION, "events": [image_event("m42")]})
    assert resp.status_code == 200
    assert fake.calls.downloads == [("m42", TOKEN)]
    assert fake.calls.replies and fake.calls.replies[0][1].startswith("✅")


def test_endpoint_sticker_ignored(client, fake):
    sticker = {"type": "message", "replyToken": "r", "message": {"type": "sticker", "id": "s"}}
    assert post(client, {"destination": SHOP_DESTINATION, "events": [sticker]}).status_code == 200
    assert fake.calls.downloads == [] and fake.calls.replies == []


# ---------------------------------------------------------------- รูปสลิป
def test_passed_replies_check_and_no_push(fake):
    webhook.handle_image(image_event(), SHOP_DESTINATION)
    assert fake.calls.replies == [("r1", "✅ สลิปผ่านการตรวจค่ะ\nยอด 1,250.00 บาท\nขอบคุณที่อุดหนุนนะคะ 🙏")]
    assert fake.calls.pushes == []


def test_failed_replies_cross_and_pushes_merchant(fake):
    fake.state.verdict, fake.state.reasons = "failed", ["สลิปนี้ถูกใช้ไปแล้ว"]
    webhook.handle_image(image_event(), SHOP_DESTINATION)
    assert fake.calls.replies[0][1].startswith("❌")
    assert "สลิปนี้ถูกใช้ไปแล้ว" in fake.calls.replies[0][1]
    to, text = fake.calls.pushes[0]
    assert to == MERCHANT and "❌" in text and "REF123" in text
    assert CUSTOMER not in text and "9999" in text       # โชว์แค่ท้าย userId ลูกค้า


def test_suspicious_replies_warning_and_pushes_merchant(fake):
    fake.state.verdict, fake.state.reasons = "suspicious", ["ยังยืนยันกับธนาคารไม่ได้"]
    webhook.handle_image(image_event(), SHOP_DESTINATION)
    assert fake.calls.replies[0][1].startswith("⚠️")
    assert fake.calls.pushes and fake.calls.pushes[0][0] == MERCHANT


def test_verify_slip_gets_correct_arguments(fake):
    webhook.handle_image(image_event("m7"), SHOP_DESTINATION)
    kwargs = fake.calls.verify[0]
    assert kwargs["shop"] is fake.state.shop
    assert kwargs["line_user_id"] == CUSTOMER and kwargs["line_message_id"] == "m7"
    assert kwargs["vision_layers"] == ["L1", "L2"]


def test_already_processed_does_nothing(fake):
    fake.state.processed = True
    webhook.handle_image(image_event(), SHOP_DESTINATION)
    assert fake.calls.downloads == [] and fake.calls.replies == [] and fake.calls.verify == []


def test_unknown_shop_does_nothing(fake):
    webhook.handle_image(image_event(), "Unot-our-shop")
    assert fake.calls.downloads == [] and fake.calls.replies == []


def test_download_failed_asks_to_resend(fake):
    fake.state.download_error = True
    webhook.handle_image(image_event(), SHOP_DESTINATION)
    assert fake.calls.replies == [("r1", webhook.DOWNLOAD_FAILED_TEXT)]
    assert fake.calls.verify == []


def test_pipeline_crash_never_replies_check(fake):
    fake.state.pipeline_error = RuntimeError("tesseract died")
    webhook.handle_image(image_event(), SHOP_DESTINATION)
    assert fake.calls.replies == [("r1", webhook.SYSTEM_ERROR_TEXT)]
    assert not fake.calls.replies[0][1].startswith("✅")
    assert fake.calls.pushes and fake.calls.pushes[0][0] == MERCHANT


def test_already_processed_at_save_does_not_reply_twice(fake):
    # สร้าง exception ของวีโดยไม่ต้องรู้ว่า __init__ รับอะไร
    fake.state.verify_error = webhook.AlreadyProcessed.__new__(webhook.AlreadyProcessed)
    webhook.handle_image(image_event(), SHOP_DESTINATION)
    assert fake.calls.replies == [] and fake.calls.pushes == []


def test_unknown_verdict_is_warning_not_check():
    result = SimpleNamespace(verdict="something-new", reasons=[])
    assert webhook.customer_text(result, SimpleNamespace(amount=None)).startswith("⚠️")


# ---------------------------------------------------------------- คำสั่งดูยอด
def test_summary_command_from_merchant(fake, monkeypatch):
    seen = []
    monkeypatch.setattr(webhook, "summary_text",
                        lambda session, shop_id, period: seen.append((shop_id, period)) or "ยอด 500 บาท")
    webhook.handle_text(text_event("ยอดเดือนนี้"), SHOP_DESTINATION)
    assert seen == [("shop-1", "month")]
    assert fake.calls.replies == [("r2", "ยอด 500 บาท")]


def test_summary_command_from_customer_is_refused(fake, monkeypatch):
    monkeypatch.setattr(webhook, "summary_text", lambda *a: pytest.fail("ห้ามดึงยอดให้คนอื่น"))
    webhook.handle_text(text_event("ยอดวันนี้", user_id=CUSTOMER), SHOP_DESTINATION)
    assert fake.calls.replies == [("r2", webhook.MERCHANT_ONLY_TEXT)]


def test_other_text_is_ignored(fake):
    webhook.handle_text(text_event("สวัสดีค่ะ"), SHOP_DESTINATION)
    assert fake.calls.replies == []


def test_summary_text_falls_back_when_not_ready(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_summary(name, *args, **kwargs):
        if name == "app.api.summary":
            raise ImportError("not merged yet")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_summary)
    assert "ยังดูยอดไม่ได้" in webhook.summary_text("S", "shop-1", "day")


class DbShop:
    """ร้านแบบ SQLAlchemy: อ่านค่าหลัง session ปิดแล้วจะพัง (DetachedInstanceError)"""
    def __init__(self, state):
        self._state = state
        self.id = "shop-1"

    @property
    def merchant_user_id(self):
        if not self._state.session_open:
            raise RuntimeError("DetachedInstanceError: session ปิดแล้ว")
        return MERCHANT


def test_merchant_push_after_session_closed(fake):
    # บั๊กจริงที่เจอตอนทดสอบ LINE 21 พ.ย.: อ่าน shop.merchant_user_id หลังออกจาก with
    fake.state.shop = DbShop(fake.state)
    fake.state.verdict, fake.state.reasons = "suspicious", ["ยังยืนยันกับธนาคารไม่ได้"]
    webhook.handle_image(image_event(), SHOP_DESTINATION)
    assert fake.calls.replies[0][1].startswith("⚠️")
    assert fake.calls.pushes and fake.calls.pushes[0][0] == MERCHANT
