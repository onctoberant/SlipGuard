from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.contracts import LayerResult, Verdict
from app.verify.duplicate import check_duplicate, normalize_ref
from app.verify.models import Base, Slip
from app.verify.scoring import decide


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def save(session, **kw) -> Slip:
    data = dict(
        shop_id="S1", line_user_id="U1", line_message_id="M1",
        trans_ref="REF001", bank="KBANK", amount=Decimal("350.00"),
        verdict="passed", fraud_score=0, reasons=[],
    )
    data.update(kw)
    slip = Slip(**data)
    session.add(slip)
    session.flush()
    return slip


def test_normalize_ref_ignores_spaces_dashes_and_case():
    assert normalize_ref(" 0157 1234-abc ") == "01571234ABC"
    assert normalize_ref(None) == ""


def test_new_slip_is_not_duplicate(session):
    result = check_duplicate(session, "REF001", "U1")
    assert result.passed is True
    assert result.risk == 0


def test_same_ref_from_another_customer_is_duplicate(session):
    save(session, line_user_id="U1")
    result = check_duplicate(session, "REF001", "U2")
    assert result.passed is False
    assert result.risk == 100
    assert result.reason == "สลิปนี้ถูกใช้ไปแล้ว"


def test_same_customer_sending_again_gets_a_softer_reason(session):
    save(session, line_user_id="U1")
    result = check_duplicate(session, "REF001", "U1")
    assert result.passed is False
    assert result.reason == "คุณเคยส่งสลิปนี้มาแล้ว"


def test_ref_written_differently_is_still_found(session):
    save(session, trans_ref="REF001")
    assert check_duplicate(session, "ref-001", "U2").passed is False


def test_failed_slip_does_not_count_as_used(session):
    save(session, verdict="failed")
    assert check_duplicate(session, "REF001", "U2").passed is True


def test_unreadable_ref_cannot_be_checked(session):
    save(session)
    assert check_duplicate(session, None, "U2").passed is True
    assert check_duplicate(session, " - ", "U2").passed is True


def test_duplicate_makes_decide_fail(session):
    save(session, line_user_id="U1")
    layers = [
        LayerResult(layer="L6_transaction", passed=True),
        check_duplicate(session, "REF001", "U2"),
    ]
    result = decide(layers)
    assert result.verdict == Verdict.FAILED
    assert "สลิปนี้ถูกใช้ไปแล้ว" in result.reasons