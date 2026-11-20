"""เทสต์ EasySlipVerifier โดยไม่ต่อเน็ต: ส่งฟังก์ชัน POST ปลอมเข้าไปแทน

รูปแบบคำตอบลอกจากเอกสาร EasySlip v2 (https://document.easyslip.com/en/v2/verify/bank/payload)
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.verify.bank import BankNotFound, BankUnavailable, check_bank
from app.verify.easyslip import DEFAULT_URL, EasySlipVerifier

OK_RESPONSE = {
    "success": True,
    "data": {
        "isDuplicate": False,
        "rawSlip": {
            "payload": "0041000600000101030040220014242082547BPM049885102TH9104CF62",
            "transRef": "68370160657749I376388B35",
            "date": "2024-01-15T14:30:00+07:00",
            "amount": {"amount": 1500.00, "local": {"amount": 1500.00, "currency": "THB"}},
            "receiver": {
                "bank": {"id": "014", "short": "SCB"},
                "account": {
                    "name": {"th": "นาย รับเงิน ทดสอบ"},
                    "bank": {"type": "BANKAC", "account": "xxx-x-x5678-x"},
                },
            },
        },
    },
}


class FakePost:
    """ฟังก์ชัน POST ปลอม: จดว่าถูกเรียกด้วยอะไร แล้วคืนคำตอบที่ตั้งไว้"""

    def __init__(self, status=200, data=None, error=None):
        self.status, self.data, self.error = status, data, error
        self.calls = []

    def __call__(self, url, headers, body):
        self.calls.append((url, headers, body))
        if self.error:
            raise self.error
        return self.status, self.data


def error(status, code):
    return FakePost(status, {"success": False, "error": {"code": code, "message": "..."}})


def test_success_is_converted_to_bank_record():
    record = EasySlipVerifier("KEY", http_post=FakePost(200, OK_RESPONSE)).verify("QR")
    assert record.trans_ref == "68370160657749I376388B35"
    assert record.amount == Decimal("1500.00")
    assert record.receiver_account == "xxx-x-x5678-x"
    assert record.receiver_name == "นาย รับเงิน ทดสอบ"
    assert record.transferred_at == datetime(2024, 1, 15, 14, 30, tzinfo=timezone(timedelta(hours=7)))


def test_sends_key_and_payload_to_default_url():
    post = FakePost(200, OK_RESPONSE)
    EasySlipVerifier("KEY", http_post=post).verify("QR-TEXT")
    url, headers, body = post.calls[0]
    assert url == DEFAULT_URL
    assert headers["Authorization"] == "Bearer KEY"
    assert body == {"payload": "QR-TEXT"}


def test_slip_not_found_raises_bank_not_found():
    with pytest.raises(BankNotFound):
        EasySlipVerifier("KEY", http_post=error(404, "SLIP_NOT_FOUND")).verify("QR")


@pytest.mark.parametrize("status,code", [(404, "SLIP_PENDING"), (401, "UNAUTHORIZED"),
                                         (429, "QUOTA_EXCEEDED"), (500, "")])
def test_other_errors_mean_unavailable(status, code):
    with pytest.raises(BankUnavailable):
        EasySlipVerifier("KEY", http_post=error(status, code)).verify("QR")


def test_strange_success_response_means_unavailable():
    post = FakePost(200, {"success": True, "data": {}})
    with pytest.raises(BankUnavailable):
        EasySlipVerifier("KEY", http_post=post).verify("QR")


def test_promptpay_account_is_read_from_proxy():
    data = {"success": True, "data": {"rawSlip": {
        "transRef": "R1", "amount": {"amount": 20},
        "receiver": {"account": {"proxy": {"type": "MSISDN", "account": "xxx-xxx-5678"}}},
    }}}
    record = EasySlipVerifier("KEY", http_post=FakePost(200, data)).verify("QR")
    assert record.receiver_account == "xxx-xxx-5678"
    assert record.transferred_at is None   # ไม่มีวันที่ → None (ไม่ล่ม)


def test_check_bank_with_easyslip_catches_edited_amount():
    verifier = EasySlipVerifier("KEY", http_post=FakePost(200, OK_RESPONSE))
    layer, record = check_bank(verifier, "QR", Decimal("15000.00"))
    assert layer.risk == 100
    assert record is not None


def test_check_bank_with_network_error_does_not_punish():
    verifier = EasySlipVerifier("KEY", http_post=FakePost(error=BankUnavailable("timeout")))
    layer, record = check_bank(verifier, "QR", Decimal("1500.00"))
    assert (layer.passed, layer.risk, record) == (False, 0, None)