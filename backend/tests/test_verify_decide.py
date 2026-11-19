"""เทสต์เพิ่มของ decide() ใน app/verify/scoring.py 

กฎของ decide() ที่เทสต์นี้ล็อกไว้:
- fraud_score = risk สูงสุดของทุกชั้น (ไม่ใช่ผลรวม)
- risk ≥ 70 → failed, ≥ 30 → suspicious, ต่ำกว่านั้น → passed
- ถ้า L6 ยังไม่ยืนยันว่าผ่าน ห้ามได้ passed
"""

import pytest

from app.core.contracts import LayerResult, Verdict
from app.verify.scoring import decide

L6_OK = LayerResult(layer="L6_transaction", passed=True)


def layer(risk: int, reason: str = "", name: str = "L5_tamper") -> LayerResult:
    return LayerResult(layer=name, passed=risk < 30, risk=risk, reason=reason)


@pytest.mark.parametrize(
    "risk, expected",
    [
        (0, Verdict.PASSED),
        (29, Verdict.PASSED),
        (30, Verdict.SUSPICIOUS),
        (69, Verdict.SUSPICIOUS),
        (70, Verdict.FAILED),
        (100, Verdict.FAILED),
    ],
)
def test_thresholds_at_the_edges(risk, expected):
    assert decide([layer(risk), L6_OK]).verdict == expected


def test_score_is_highest_risk_not_the_sum():
    result = decide([layer(20), layer(25), layer(28), L6_OK])
    assert result.fraud_score == 28
    assert result.verdict == Verdict.PASSED


def test_no_layers_at_all_is_not_passed():
    result = decide([])
    assert result.verdict == Verdict.SUSPICIOUS
    assert "ยังยืนยันธุรกรรมกับธนาคารไม่ได้" in result.reasons


def test_l6_that_did_not_pass_does_not_count():
    l6_bad = LayerResult(layer="L6_transaction", passed=False, risk=0)
    assert decide([layer(0), l6_bad]).verdict == Verdict.SUSPICIOUS


def test_failed_stays_failed_without_l6():
    result = decide([layer(90, "พบร่องรอยตัดต่อ")])
    assert result.verdict == Verdict.FAILED
    assert result.reasons == ["พบร่องรอยตัดต่อ"]  # ไม่ต้องเติมเหตุผลเรื่อง L6 ซ้ำ


def test_duplicate_slip_fails_even_when_bank_confirms():
    dup = LayerResult(layer="L7_duplicate", passed=False, risk=100, reason="สลิปนี้ถูกใช้ไปแล้ว")
    result = decide([layer(0), L6_OK, dup])
    assert result.verdict == Verdict.FAILED
    assert result.reasons == ["สลิปนี้ถูกใช้ไปแล้ว"]


def test_empty_reasons_are_skipped_and_layers_are_kept():
    layers = [layer(0, ""), layer(40, "QR อ่านไม่ได้", "L2_qr"), L6_OK]
    result = decide(layers)
    assert result.reasons == ["QR อ่านไม่ได้"]
    assert result.layers == layers