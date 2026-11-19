"""เช็กสลิปซ้ำ 

ดูว่าเลขอ้างอิง (trans_ref) ของสลิปนี้เคยถูกใช้ไปแล้วหรือยัง แล้วคืนผลเป็น LayerResult
ให้ decide() ใน scoring.py รวมกับชั้นอื่น

- เช็กทุกร้าน ไม่ใช่แค่ร้านเดียว เพราะสลิปใบเดียวเอาไปจ่าย 2 ร้านก็ถือว่าโกง
- นับเฉพาะสลิปที่ passed / suspicious ใบที่ failed ไม่นับ (ตรงกับกฎใน models.py)
- ตอนบันทึกสลิปลงตาราง ต้องเก็บ trans_ref ผ่าน normalize_ref() ด้วย ไม่งั้นเทียบกันไม่เจอ

เช็คแค่ว่าเคยใช้สลิปนี้ในร้านเราไหม เพราะมีบางคนเอาสลิปที่เคยโอนไปแล้วมาส่งซ้ำ 
กรณีนี้ API ตอบว่าสลิปจริงทุกอย่าง เงินเข้าบัญชีแม่ค้าจริง ยอดตรงจริง แต่เงินก้อนนั้นถูกนับไปแล้วครั้งหนึ่ง มีแค่ตารางของเราที่รู้ว่าสลิปใบนี้เคยถูกใช้แล้ว 
ข้อนี้คือเหตุผลที่ต้องมีเช็กสลิปซ้ำ  และเป็นการโกงที่เจอบ่อยที่สุดด้วย เพราะทำง่ายที่สุด
"""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.contracts import LayerResult, Verdict
from app.verify.models import Slip

LAYER_NAME = "L7_duplicate"
ACTIVE_VERDICTS = (Verdict.PASSED.value, Verdict.SUSPICIOUS.value)

_NOT_LETTER_OR_DIGIT = re.compile(r"[^0-9A-Za-z]")


def normalize_ref(trans_ref: str | None) -> str:
    """ตัดช่องว่าง ขีด และตัวพิเศษ แล้วทำเป็นตัวใหญ่ เช่น ' 0157 1234-abc ' → '01571234ABC'
    QR กับ OCR อาจอ่านเลขเดียวกันออกมาหน้าตาไม่เหมือนกัน ต้องทำให้เหมือนกันก่อนเทียบ
    """
    if not trans_ref:
        return ""
    return _NOT_LETTER_OR_DIGIT.sub("", trans_ref).upper()


def find_first_use(session: Session, trans_ref: str) -> Slip | None:
    """หาสลิปใบแรกที่ใช้เลขอ้างอิงนี้ไปแล้ว (เฉพาะใบที่ passed / suspicious)"""
    return session.scalars(
        select(Slip)
        .where(Slip.trans_ref == trans_ref, Slip.verdict.in_(ACTIVE_VERDICTS))
        .order_by(Slip.id)
        .limit(1)
    ).first()


def check_duplicate(session: Session, trans_ref: str | None, line_user_id: str) -> LayerResult:
    key = normalize_ref(trans_ref)

    # อ่านเลขอ้างอิงไม่ได้ = เช็กซ้ำไม่ได้ ไม่ลงโทษที่ชั้นนี้ (L2 ของบีมให้ risk ไว้แล้ว)
    if not key:
        return LayerResult(layer=LAYER_NAME, passed=True, risk=0)

    first = find_first_use(session, key)
    if first is None:
        return LayerResult(layer=LAYER_NAME, passed=True, risk=0)

    if first.line_user_id == line_user_id:
        reason = "คุณเคยส่งสลิปนี้มาแล้ว"   # ลูกค้าคนเดิมส่งซ้ำ น่าจะกดพลาด
    else:
        reason = "สลิปนี้ถูกใช้ไปแล้ว"        # คนอื่นเอาสลิปมาใช้ซ้ำ
    return LayerResult(layer=LAYER_NAME, passed=False, risk=100, reason=reason)