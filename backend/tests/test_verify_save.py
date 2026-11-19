from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.contracts import CheckResult, LayerResult, SlipData, Verdict
from app.verify.duplicate import check_duplicate
from app.verify.models import Base, Slip
from app.verify.save import AlreadyProcessed, DuplicateAtSave, save_slip


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def result(verdict=Verdict.PASSED, score=0, reasons=None, layers=None) -> CheckResult:
    return CheckResult(
        verdict=verdict,
        fraud_score=score,
        reasons=reasons or [],
        layers=layers or [LayerResult(layer="L6_transaction", passed=True)],
    )


def save(session, message_id="M1", user="U1", ref="REF001", res=None) -> Slip:
    slip = save_slip(
        session,
        shop_id="S1",
        line_user_id=user,
        line_message_id=message_id,
        slip_data=SlipData(trans_ref=ref, bank="KBANK", amount=Decimal("350.00")),
        result=res or result(),
    )
    session.commit()
    return slip


def test_saves_all_fields(session):
    res = result(Verdict.SUSPICIOUS, 40, ["QR อ่านไม่ได้"],
                 [LayerResult(layer="L2_qr", passed=False, risk=40, reason="QR อ่านไม่ได้")])
    slip = save(session, res=res)
    got = session.get(Slip, slip.id)
    assert got.verdict == "suspicious"
    assert got.fraud_score == 40
    assert got.reasons == ["QR อ่านไม่ได้"]
    assert got.layers[0]["layer"] == "L2_qr"
    assert got.amount == Decimal("350.00")

#ส่ง " ref-001 " มา ต้องเก็บเป็น REF001
def test_ref_is_normalized_before_saving(session):
    slip = save(session, ref=" ref-001 ")
    assert slip.trans_ref == "REF001"


def test_unreadable_ref_is_saved_as_empty(session):
    slip = save(session, ref=None)
    assert slip.trans_ref is None

#สลิปที่บันทึกแล้ว ต้องถูกเช็กซ้ำจับได้จริง พิสูจน์ว่า save.py กับ duplicate.py ทำงานต่อกันได้
def test_saved_slip_is_found_by_duplicate_check(session):
    save(session, ref="ref 001", user="U1")
    assert check_duplicate(session, "REF001", "U2").passed is False

#ใบที่สองบันทึกเป็น ❌ ได้ ไม่ติดกฎห้ามซ้ำ
def test_two_active_slips_with_same_ref_raise_duplicate(session):
    save(session, message_id="M1")
    with pytest.raises(DuplicateAtSave):
        save(session, message_id="M2", user="U2")


def test_failed_slip_with_same_ref_can_be_saved(session):
    save(session, message_id="M1")
    save(session, message_id="M2", user="U2", res=result(Verdict.FAILED, 100, ["สลิปนี้ถูกใช้ไปแล้ว"]))
    assert session.query(Slip).count() == 2

#LINE ส่งข้อความเดิมซ้ำ ต้องเกิด AlreadyProcessed
def test_same_line_message_raises_already_processed(session):
    save(session, message_id="M1")
    with pytest.raises(AlreadyProcessed):
        save(session, message_id="M1", ref="REF999")


def test_session_still_works_after_a_failed_save(session):
    save(session, message_id="M1")
    with pytest.raises(DuplicateAtSave):
        save(session, message_id="M2", user="U2")
    save(session, message_id="M3", ref="REF002")
    assert session.query(Slip).count() == 2