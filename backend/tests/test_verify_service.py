"""เทสต์ verify_slip() + is_already_processed() + get_verifier()

ใช้ SQLite ในหน่วยความจำ + FakeSlipVerifier (ไม่ต่อเน็ต ไม่เปลืองโควตา) + เวลาคงที่ NOW
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.contracts import LayerResult, SlipData, Verdict
from app.verify import service
from app.verify.age import BANGKOK
from app.verify.bank import BankRecord, FakeSlipVerifier
from app.verify.easyslip import EasySlipVerifier
from app.verify.models import Base, Shop, Slip
from app.verify.save import AlreadyProcessed
from app.verify.service import NoBankVerifier, is_already_processed, verify_slip

NOW = datetime(2026, 11, 20, 10, 0, tzinfo=BANGKOK)
QR = "QR-PAYLOAD-001"
REF = "REF001"
VISION_OK = [LayerResult(layer="L1_precheck", passed=True), LayerResult(layer="L2_qr", passed=True)]


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        # ร้านทดสอบ บัญชีรับเงิน 1234567890 (ค่าปลอม)
        s.add(Shop(id="shop-1", name="ร้านทดสอบ", line_destination="U" + "0" * 32,
                   receiver_account="1234567890"))
        s.commit()
        yield s


@pytest.fixture
def shop(session):
    return session.get(Shop, "shop-1")


def bank_record(amount="350.00", account="xxx-x-x6789-x", minutes_ago=5) -> BankRecord:
    """สิ่งที่ธนาคารตอบ: ยอด 350 โอนเข้าบัญชีที่ลงท้าย 6789 (ตรงกับร้าน) เมื่อ 5 นาทีก่อน"""
    return BankRecord(trans_ref=REF, amount=Decimal(amount), receiver_account=account,
                      transferred_at=NOW - timedelta(minutes=minutes_ago))


def slip(amount="350.00", qr=QR, ref=REF) -> SlipData:
    """สิ่งที่ L2/L3 อ่านได้จากรูป"""
    return SlipData(trans_ref=ref, bank="KBANK", qr_payload=qr,
                    amount=Decimal(amount) if amount is not None else None)


def run(session, shop, *, data=None, verifier=None, user="U1", message="M1", vision=None):
    return verify_slip(
        session,
        shop=shop,
        line_user_id=user,
        line_message_id=message,
        slip_data=data if data is not None else slip(),
        vision_layers=vision if vision is not None else VISION_OK,
        verifier=verifier if verifier is not None else FakeSlipVerifier({QR: bank_record()}),
        now=NOW,
    )


def count_slips(session) -> int:
    return session.scalar(select(func.count()).select_from(Slip))


def test_real_slip_passes_and_is_committed(session, shop):
    result = run(session, shop)
    assert result.verdict == Verdict.PASSED
    session.rollback()                 # ถ้ายังไม่ commit แถวจะหายตรงนี้
    assert count_slips(session) == 1   # ยังอยู่ = commit แล้วจริง


def test_no_qr_is_suspicious_and_api_is_not_called(session, shop):
    verifier = FakeSlipVerifier({QR: bank_record()})
    result = run(session, shop, data=slip(qr=None), verifier=verifier)
    assert result.verdict == Verdict.SUSPICIOUS
    assert verifier.calls == []


def test_amount_edited_in_image_fails(session, shop):
    result = run(session, shop, data=slip(amount="3500.00"))
    assert result.verdict == Verdict.FAILED
    assert any("ยอดเงินไม่ตรง" in r for r in result.reasons)


def test_paid_to_another_account_fails(session, shop):
    verifier = FakeSlipVerifier({QR: bank_record(account="xxx-x-x1111-x")})
    result = run(session, shop, verifier=verifier)
    assert result.verdict == Verdict.FAILED
    assert "โอนเข้าบัญชีอื่น ไม่ใช่บัญชีของร้าน" in result.reasons


def test_old_slip_is_suspicious(session, shop):
    verifier = FakeSlipVerifier({QR: bank_record(minutes_ago=3 * 24 * 60)})  # 3 วันก่อน
    result = run(session, shop, verifier=verifier)
    assert result.verdict == Verdict.SUSPICIOUS
    assert any("สลิปเก่า" in r for r in result.reasons)


def test_high_risk_from_vision_fails_even_if_bank_ok(session, shop):
    vision = [LayerResult(layer="L5_tamper", passed=False, risk=80, reason="พบร่องรอยตัดต่อ")]
    result = run(session, shop, vision=vision)
    assert result.verdict == Verdict.FAILED


def test_reused_slip_fails_without_calling_api(session, shop):
    run(session, shop, user="U1", message="M1")
    second_verifier = FakeSlipVerifier({QR: bank_record()})
    result = run(session, shop, user="U2", message="M2", verifier=second_verifier)
    assert result.verdict == Verdict.FAILED
    assert "สลิปนี้ถูกใช้ไปแล้ว" in result.reasons
    assert second_verifier.calls == []   # ซ้ำแล้วไม่ถามธนาคาร = ไม่เปลืองโควตา


def test_bank_api_down_is_suspicious(session, shop):
    result = run(session, shop, verifier=FakeSlipVerifier(down=True))
    assert result.verdict == Verdict.SUSPICIOUS


def test_without_api_key_never_passes(session, shop):
    result = run(session, shop, verifier=NoBankVerifier())
    assert result.verdict == Verdict.SUSPICIOUS
    assert "ยังยืนยันธุรกรรมกับธนาคารไม่ได้" in result.reasons


def test_bank_fills_amount_when_ocr_cannot_read_it(session, shop):
    result = run(session, shop, data=slip(amount=None))
    assert result.verdict == Verdict.PASSED
    saved = session.scalars(select(Slip)).one()
    assert saved.amount == Decimal("350.00")


def test_is_already_processed(session, shop):
    assert is_already_processed(session, "M1") is False
    run(session, shop, message="M1")
    assert is_already_processed(session, "M1") is True


def test_same_line_message_twice_raises_already_processed(session, shop):
    run(session, shop, message="M1")
    with pytest.raises(AlreadyProcessed):
        run(session, shop, message="M1")
    assert count_slips(session) == 1


def test_race_duplicate_at_save_becomes_failed(session, shop, monkeypatch):
    run(session, shop, user="U1", message="M1")
    # จำลองว่า 2 คนส่งพร้อมกันเป๊ะ: ตอนเช็กซ้ำยังไม่เห็นอีกใบ (บังคับให้เช็กซ้ำตอบว่าไม่ซ้ำ)
    monkeypatch.setattr(service, "check_duplicate",
                        lambda *args, **kwargs: LayerResult(layer="L7_duplicate", passed=True))
    result = run(session, shop, user="U2", message="M2")
    assert result.verdict == Verdict.FAILED
    assert "สลิปนี้ถูกใช้ไปแล้ว" in result.reasons
    verdicts = [s.verdict for s in session.scalars(select(Slip).order_by(Slip.id))]
    assert verdicts == ["passed", "failed"]


def test_get_verifier_without_key_is_no_bank(monkeypatch):
    monkeypatch.setattr(service, "settings", Settings(slip_api_key="", slip_api_url=""))
    assert isinstance(service.get_verifier(), NoBankVerifier)


def test_get_verifier_with_key_is_easyslip(monkeypatch):
    monkeypatch.setattr(service, "settings", Settings(slip_api_key="fake-key", slip_api_url=""))
    assert isinstance(service.get_verifier(), EasySlipVerifier)