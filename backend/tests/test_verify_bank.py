from decimal import Decimal

from app.core.contracts import LayerResult, Verdict
from app.verify.bank import BankRecord, FakeSlipVerifier, check_bank
from app.verify.scoring import decide

QR = "004100060000010103004022501571234"
REAL = BankRecord(trans_ref="01571234", amount=Decimal("350.00"),
                  receiver_account="xxx-x-x6789-x")


def bank(**kw) -> FakeSlipVerifier:
    return FakeSlipVerifier(records={QR: REAL}, **kw)


def test_real_slip_with_matching_amount_passes():
    result, record = check_bank(bank(), QR, Decimal("350.00"))
    assert result.passed is True and result.risk == 0
    assert record == REAL  # ส่งต่อให้ check_receiver / check_slip_age


def test_edited_amount_fails():
    result, record = check_bank(bank(), QR, Decimal("3500.00"))
    assert result.risk == 100
    assert result.reason == "ยอดเงินไม่ตรงกับธนาคาร (ธนาคารแจ้ง 350.00 บาท)"
    assert record == REAL

#ธนาคารไม่มีรายการนี้ ได้ risk 100
def test_transfer_not_found_fails():
    result, record = check_bank(bank(), "QR-THAT-BANK-NEVER-SAW", Decimal("350.00"))
    assert result.risk == 100
    assert result.reason == "ไม่พบรายการโอนนี้ที่ธนาคาร"
    assert record is None

#OCR อ่านยอดไม่ได้ แต่ธนาคารยืนยัน ยังผ่าน
def test_unreadable_amount_still_passes_when_bank_confirms():
    result, _ = check_bank(bank(), QR, None)
    assert result.passed is True

#ไม่มี QR จะไม่เรียก API เลย (calls ว่าง)
def test_no_qr_does_not_call_the_bank():
    verifier = bank()
    result, record = check_bank(verifier, None, Decimal("350.00"))
    assert result.passed is False and result.risk == 0
    assert record is None
    assert verifier.calls == []  # ไม่เปลืองโควตา API

#API ล่ม ต่อเข้า decide() แล้วได้ ⚠️ ไม่ใช่ ❌
def test_bank_down_needs_review_not_fail():
    result, _ = check_bank(bank(down=True), QR, Decimal("350.00"))
    assert result.passed is False and result.risk == 0
    final = decide([result])
    assert final.verdict == Verdict.SUSPICIOUS
    assert "ยังยืนยันธุรกรรมกับธนาคารไม่ได้" in final.reasons

#ต่อเข้า decide() ได้ ✅ เมื่อธนาคารยืนยันและชั้นอื่นผ่าน
def test_bank_confirmed_slip_can_pass_decide():
    result, _ = check_bank(bank(), QR, Decimal("350.00"))
    clean = LayerResult(layer="L5_tamper", passed=True, risk=0)
    assert decide([clean, result]).verdict == Verdict.PASSED

#ต่อเข้า decide() แล้วได้ ❌
def test_edited_amount_fails_decide():
    result, _ = check_bank(bank(), QR, Decimal("3500.00"))
    assert decide([result]).verdict == Verdict.FAILED