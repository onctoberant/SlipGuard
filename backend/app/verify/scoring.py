"""รวมผลทุกชั้นเป็น Fraud Score และตัดสินผล (คน D)

TODO คน D:
- L6 เรียก Slip Verification API ยืนยันว่าธุรกรรมมีจริง
- L7 ตรวจสลิปซ้ำ, บัญชีผู้รับเป็นของร้านไหม, สลิปเก่าเกินไหม
- ให้ร้านตั้ง threshold เองได้
"""

from app.core.contracts import CheckResult, LayerResult, Verdict

SUSPICIOUS_AT = 30
FAIL_AT = 70


def decide(layers: list[LayerResult]) -> CheckResult:
    score = max((layer.risk for layer in layers), default=0)
    reasons = [layer.reason for layer in layers if layer.reason]

    if score >= FAIL_AT:
        verdict = Verdict.FAILED
    elif score >= SUSPICIOUS_AT:
        verdict = Verdict.SUSPICIOUS
    else:
        verdict = Verdict.PASSED

    # กฎสำคัญ: ถ้ายังยืนยันกับธนาคาร (L6) ไม่ได้ ห้ามให้ผ่าน
    l6_ok = any(layer.layer == "L6_transaction" and layer.passed for layer in layers)
    if verdict == Verdict.PASSED and not l6_ok:
        verdict = Verdict.SUSPICIOUS
        reasons.append("ยังยืนยันธุรกรรมกับธนาคารไม่ได้")

    return CheckResult(verdict=verdict, fraud_score=score, reasons=reasons, layers=layers)
