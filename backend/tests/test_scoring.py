from app.core.contracts import LayerResult, Verdict
from app.verify.scoring import decide


def test_pass_only_when_l6_confirmed():
    layers = [LayerResult(layer="L1_precheck", passed=True), LayerResult(layer="L6_transaction", passed=True)]
    assert decide(layers).verdict == Verdict.PASSED


def test_without_l6_is_suspicious():
    layers = [LayerResult(layer="L1_precheck", passed=True)]
    assert decide(layers).verdict == Verdict.SUSPICIOUS


def test_high_risk_fails():
    layers = [LayerResult(layer="L5_tamper", passed=False, risk=90, reason="พบร่องรอยตัดต่อ")]
    result = decide(layers)
    assert result.verdict == Verdict.FAILED
    assert "พบร่องรอยตัดต่อ" in result.reasons
