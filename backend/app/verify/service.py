"""ตัดสินสลิป 1 ใบ: รวม L6 + L7 กับผลภาพ L1–L5 → decide() → บันทึก → คืนผลให้ webhook 

webhook ของแพรวเรียกแบบนี้ (ทีละสลิป):
    with open_session() as session:
        shop = find_shop_by_destination(session, destination)
        if shop is None or is_already_processed(session, message_id):
            return                                    # ไม่รู้จักร้าน / LINE ส่งซ้ำ → ไม่ทำอะไร
        slip_data, vision_layers = run_pipeline(image) # L1–L5 ของบีม + ชิชา
        try:
            result = verify_slip(session, shop=shop, line_user_id=user_id,
                                 line_message_id=message_id,
                                 slip_data=slip_data, vision_layers=vision_layers)
        except AlreadyProcessed:
            return                                    # webhook ซ้ำเข้ามาพร้อมกันเป๊ะ → ไม่ตอบลูกค้าซ้ำ
        # result.verdict = ✅/⚠️/❌, result.reasons = เหตุผลภาษาไทย → ตอบลูกค้า

ลำดับใน verify_slip():
    1) L7 สลิปซ้ำ       ดูในตารางของเราก่อน (ไม่เสียโควตา API)
    2) L6 ธนาคาร        ถ้าซ้ำแล้ว ไม่ถามธนาคาร (ผลออกมา ❌ อยู่แล้ว ประหยัดโควตา)
    3) L7 บัญชีผู้รับ   ต้องมีข้อมูลจากธนาคาร ถ้าไม่มี ข้ามไป (ไม่ลงโทษซ้ำ เพราะ L6 ไม่ผ่านอยู่แล้ว → ไม่มีทาง ✅)
    4) L7 สลิปเก่า      ใช้เวลาจากธนาคารก่อน (เชื่อได้กว่า) ไม่มีค่อยใช้เวลาที่ OCR อ่านจากรูป
    5) decide()         รวมทุกชั้น เอา risk สูงสุด: ≥70 ❌, ≥30 ⚠️, ไม่มี L6 ผ่าน = ห้าม ✅
    6) save_slip()      บันทึก แล้ว commit ทีละใบ
"""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.contracts import CheckResult, LayerResult, SlipData
from app.verify.age import check_slip_age
from app.verify.bank import LAYER_NAME as BANK_LAYER
from app.verify.bank import BankRecord, BankUnavailable, SlipVerifier, check_bank
from app.verify.duplicate import LAYER_NAME as DUPLICATE_LAYER
from app.verify.duplicate import check_duplicate
from app.verify.easyslip import EasySlipVerifier
from app.verify.models import Shop, Slip
from app.verify.receiver import check_receiver
from app.verify.save import DuplicateAtSave, save_slip
from app.verify.scoring import decide
from app.metrics.timing import timed  # ของแอ๊น: จับเวลาแต่ละชั้นแล้วเขียนลง log (ใช้ทำตาราง A6)

USED_BY_SOMEONE_ELSE = "สลิปนี้ถูกใช้ไปแล้ว"


class NoBankVerifier:
    """ใช้ตอนยังไม่มี SLIP_API_KEY: ตอบว่า "ถามธนาคารไม่ได้" ทุกครั้ง

    ผล: L6 ไม่ผ่าน (risk 0 ไม่ลงโทษ) → decide() ไม่ยอมให้ ✅ → สลิปจริงได้ ⚠️ ให้แม่ค้าเช็กแอปธนาคารเอง
    นี่คือ guardrail ข้อ "ไม่มี L6 ห้าม ✅" และเป็นผล ablation "ตัด L6" ใน A4/A5
    """

    def verify(self, qr_payload: str) -> BankRecord:
        raise BankUnavailable("ยังไม่ได้ตั้ง SLIP_API_KEY")


def get_verifier() -> SlipVerifier:
    """เลือกตัวถามธนาคารจาก .env: มี SLIP_API_KEY = EasySlip ตัวจริง, ไม่มี = NoBankVerifier"""
    if settings.slip_api_key:
        return EasySlipVerifier(api_key=settings.slip_api_key, url=settings.slip_api_url or None)
    return NoBankVerifier()


def is_already_processed(session: Session, line_message_id: str) -> bool:
    """ข้อความ LINE นี้เคยบันทึกแล้วหรือยัง (LINE ส่ง webhook ซ้ำได้ ถ้าเราตอบช้า)

    แพรวเรียกก่อนดึงรูป/รัน pipeline → ถ้า True จบเลย ไม่เปลือง CPU และโควตา API
    """
    found = session.scalar(
        select(Slip.id).where(Slip.line_message_id == line_message_id).limit(1)
    )
    return found is not None


def verify_slip(
    session: Session,
    *,                                   # บังคับพิมพ์ชื่อทุกช่อง กันส่งสลับช่อง
    shop: Shop,
    line_user_id: str,                   # LINE userId ของลูกค้า (source.userId)
    line_message_id: str,                # message.id ของรูปสลิป (ใช้กันส่งซ้ำ)
    slip_data: SlipData,                 # สิ่งที่ L2/L3 อ่านได้ (เลขอ้างอิง ยอด เวลา QR)
    vision_layers: list[LayerResult],    # ผล L1–L5 จาก pipeline
    verifier: SlipVerifier | None = None,  # ไม่ส่ง = เลือกจาก .env (เทสต์ส่ง FakeSlipVerifier)
    now: datetime | None = None,           # ไม่ส่ง = เวลาปัจจุบัน (เทสต์ส่งเวลาคงที่)
) -> CheckResult:
    verifier = verifier if verifier is not None else get_verifier()
    now = now or datetime.now(timezone.utc)

        # 1) สลิปซ้ำ: ดูจากตาราง slips ของเราเอง
    with timed("L7_duplicate"):
        duplicate_layer = check_duplicate(session, slip_data.trans_ref, line_user_id)

    # 2) ธนาคาร: ถามเฉพาะสลิปที่ยังไม่ซ้ำ
    if duplicate_layer.passed:
        with timed("L6_bank"):   # ชั้นที่ช้าสุด เพราะเรียก API ผ่านเน็ต
            bank_layer, record = check_bank(verifier, slip_data.qr_payload, slip_data.amount)
    else:
        bank_layer, record = LayerResult(layer=BANK_LAYER, passed=False, risk=0), None

    # ธนาคารตอบมาแล้ว แต่ L2/L3 อ่านเลขอ้างอิง/ยอดไม่ได้ → เติมจากธนาคาร
    # (เลขอ้างอิงใช้กันสลิปซ้ำครั้งหน้า, ยอดใช้สรุปยอดของแอ๊น)
    if record is not None:
        missing: dict = {}
        if not slip_data.trans_ref:
            missing["trans_ref"] = record.trans_ref
        if slip_data.amount is None:
            missing["amount"] = record.amount
        if missing:
            slip_data = slip_data.model_copy(update=missing)

    my_layers = [bank_layer, duplicate_layer]

    # 3) บัญชีผู้รับ: เทียบได้เฉพาะตอนธนาคารตอบมา
    if record is not None:
        with timed("L7_account"):
            my_layers.append(check_receiver(shop, record.receiver_account))

    # 4) สลิปเก่า: เวลาจากธนาคารก่อน ไม่มีค่อยใช้เวลาจาก OCR
    if record is not None and record.transferred_at is not None:
        transferred_at = record.transferred_at
    else:
        transferred_at = slip_data.transferred_at
    with timed("L7_age"):
        my_layers.append(check_slip_age(transferred_at, now))

    # 5) ตัดสิน
    layers = list(vision_layers) + my_layers
    result = decide(layers)

    # เก็บ id ร้านไว้ก่อน: ถ้าบันทึกพัง save_slip() จะ rollback แล้ว object shop จะต้องโหลดใหม่
    shop_id = shop.id

    # 6) บันทึก
    try:
        save_slip(session, shop_id=shop_id, line_user_id=line_user_id,
                  line_message_id=line_message_id, slip_data=slip_data, result=result)
    except DuplicateAtSave:
        # มีคนส่งสลิปใบเดียวกันเข้ามาพร้อมกันเป๊ะ (เช็กซ้ำตอนข้อ 1 ยังไม่เห็น เพราะอีกใบยังไม่บันทึก)
        # ฐานข้อมูลกันไว้ชั้นสุดท้าย → เปลี่ยนผลสลิปซ้ำเป็น ❌ แล้วบันทึกใหม่เป็น failed
        # (failed ไม่ติดกฎ unique เพราะกฎนับเฉพาะ passed/suspicious)
        layers = [layer for layer in layers if layer.layer != DUPLICATE_LAYER]
        layers.append(LayerResult(layer=DUPLICATE_LAYER, passed=False, risk=100,
                                  reason=USED_BY_SOMEONE_ELSE))
        result = decide(layers)
        save_slip(session, shop_id=shop_id, line_user_id=line_user_id,
                  line_message_id=line_message_id, slip_data=slip_data, result=result)
    # AlreadyProcessed ไม่จับ → ส่งต่อให้ webhook (แปลว่าข้อความนี้บันทึกไปแล้ว ไม่ต้องตอบซ้ำ)

    session.commit()  # commit ทีละใบ (save_slip แค่ flush)
    return result