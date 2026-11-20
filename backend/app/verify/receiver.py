"""L7 เช็กบัญชีผู้รับ 

ดูว่าเงินโอนเข้าบัญชีของร้านนี้จริงไหม ใช้บัญชีผู้รับที่ API ตรวจสลิป (L6) ส่งกลับมา
API มักปิดเลขบางหลักไว้ เช่น "xxx-x-x5678-x" จึงเทียบเฉพาะหลักที่มองเห็น

ด่านนี้จับสลิปที่เคยจ่ายร้านอื่นได้ (ทั้งร้านในระบบเราและนอกระบบ)
เพราะเงินในสลิปนั้นโอนเข้าบัญชีร้านอื่น ไม่ใช่บัญชีของแม่ค้าเรา
"""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.contracts import LayerResult
from app.verify.models import Shop

LAYER_NAME = "L7_account"
MIN_VISIBLE_DIGITS = 3   # เห็นเลขน้อยกว่านี้ ถือว่าเทียบไม่ได้


def find_shop_by_destination(session: Session, destination: str) -> Shop | None:
    """หาร้านจากค่า destination ใน webhook (แพรวเรียกหลังตรวจ signature แล้ว)"""
    return session.scalars(select(Shop).where(Shop.line_destination == destination)).first()

#ทำเลขที่ถูกปิดให้อยู่ในรูปเดียวกัน ตัดขีดออก เปลี่ยน * เป็น x
def _masked(text: str) -> str:
    """เก็บเฉพาะตัวเลขกับตัวปิด (x หรือ *) เช่น 'xxx-x-x5678-x' → 'xxxxx5678x'"""
    return re.sub(r"[^0-9x]", "", text.lower().replace("*", "x"))


def masked_matches(masked: str | None, real: str | None) -> bool | None:
    """เทียบเลขที่ถูกปิดบางหลักกับเลขจริงของร้าน

    คืน True = ตรง, False = ไม่ตรง, None = เทียบไม่ได้ (ข้อมูลไม่พอ)
    ถ้าความยาวไม่เท่ากัน จะเทียบจากขวา เพราะ API บางเจ้าส่งมาแค่เลขท้าย
    """
    if not masked or not real:
        return None
    m = _masked(masked)
    r = re.sub(r"\D", "", real)
    # EasySlip ส่งบัญชีบางแบบมายาวกว่าเลขจริง เช่น "XXXXXXXXXXX1501" (15 ตัว) แต่บัญชีร้าน 10 หลัก
    # ถ้าส่วนที่เกินด้านหน้าเป็นตัวปิด (x) ทั้งหมด ให้ตัดทิ้งแล้วเทียบเลขท้ายจากขวา
    if len(m) > len(r):
        extra = m[: len(m) - len(r)]
        if set(extra) - {"x"}:      # ส่วนเกินมีตัวเลขจริง = คนละรูปแบบ เทียบไม่ได้
            return None
        m = m[len(m) - len(r):]
    visible = [(i, c) for i, c in enumerate(m) if c != "x"]
    if len(visible) < MIN_VISIBLE_DIGITS:
        return None
    offset = len(r) - len(m)
    return all(r[i + offset] == c for i, c in visible)


def check_receiver(shop: Shop, receiver_account: str | None) -> LayerResult:
    """receiver_account = บัญชีหรือพร้อมเพย์ของผู้รับ ตามที่ API ตรวจสลิปส่งกลับมา"""
    if not shop.receiver_account and not shop.promptpay_id:
        return LayerResult(layer=LAYER_NAME, passed=False, risk=30,
                           reason="ร้านยังไม่ได้ตั้งบัญชีรับเงิน")

    results = [masked_matches(receiver_account, shop.receiver_account),
               masked_matches(receiver_account, shop.promptpay_id)]

    if True in results:
        return LayerResult(layer=LAYER_NAME, passed=True, risk=0)
    if False in results:
        return LayerResult(layer=LAYER_NAME, passed=False, risk=100,
                           reason="โอนเข้าบัญชีอื่น ไม่ใช่บัญชีของร้าน")
    return LayerResult(layer=LAYER_NAME, passed=False, risk=30,
                       reason="ตรวจบัญชีผู้รับไม่ได้")