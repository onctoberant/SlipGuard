import base64
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.line import webhook
from app.main import app

SECRET = "test-secret"


def sign(body: bytes, secret: str = SECRET) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


@pytest.fixture
def client(monkeypatch):
    # ใช้ secret/token ปลอมในเทสต์ ไม่อ่านจาก .env
    monkeypatch.setattr(
        webhook, "settings",
        Settings(line_channel_secret=SECRET, line_channel_access_token="test-token"),
    )
    return TestClient(app)


def post(client, payload, signature=None):
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    headers["X-Line-Signature"] = sign(body) if signature is None else signature
    return client.post("/webhooks/line", content=body, headers=headers)


def image_event(message_id="111"):
    return {
        "type": "message",
        "message": {"id": message_id, "type": "image"},
        "source": {"type": "user", "userId": "Ucustomer"},
        "replyToken": "reply-token",
        "webhookEventId": "evt-1",
    }


# ---------- verify_signature ----------

def test_signature_correct():
    body = b'{"events":[]}'
    assert webhook.verify_signature(body, sign(body), SECRET)


def test_signature_wrong_secret():
    body = b'{"events":[]}'
    assert not webhook.verify_signature(body, sign(body, "other-secret"), SECRET)


def test_signature_body_changed():
    signature = sign(b'{"events":[]}')
    assert not webhook.verify_signature(b'{"events":[1]}', signature, SECRET)


def test_signature_empty_secret_rejected():
    body = b"{}"
    assert not webhook.verify_signature(body, sign(body, ""), "")


# ---------- endpoint ----------

def test_bad_signature_400(client):
    r = post(client, {"destination": "Ubot", "events": []}, signature="wrong")
    assert r.status_code == 400


def test_missing_signature_400(client):
    r = client.post("/webhooks/line", content=b'{"events":[]}')
    assert r.status_code == 400


def test_verify_button_empty_events_200(client):
    # ปุ่ม Verify ใน LINE Developers ส่ง events ว่างมา ต้องตอบ 200
    r = post(client, {"destination": "Ubot", "events": []})
    assert r.status_code == 200


def test_image_event_downloads_image(client, monkeypatch):
    calls = []

    def fake_download(message_id, access_token):
        calls.append((message_id, access_token))
        return b"fake-image"

    monkeypatch.setattr(webhook, "download_image", fake_download)
    r = post(client, {"destination": "Ubot", "events": [image_event("468789577898262530")]})
    assert r.status_code == 200
    assert calls == [("468789577898262530", "test-token")]


def test_text_event_ignored(client, monkeypatch):
    calls = []
    monkeypatch.setattr(webhook, "download_image", lambda *a: calls.append(a) or b"")
    text_event = {"type": "message", "message": {"id": "1", "type": "text", "text": "สวัสดี"}}
    r = post(client, {"destination": "Ubot", "events": [text_event]})
    assert r.status_code == 200
    assert calls == []