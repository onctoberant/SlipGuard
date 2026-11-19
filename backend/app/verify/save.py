"""บันทึกสลิปลงตาราง slips 

ใช้หลังจาก decide() ตัดสินแล้ว บันทึกทุกใบ รวมใบที่ไม่ผ่าน
- เลขอ้างอิงผ่าน normalize_ref() ก่อนบันทึกเสมอ ไม่งั้นเช็กสลิปซ้ำจะเทียบไม่เจอ
- เก็บผลทุกชั้น (layers) ไว้ทำ error analysis

ข้อควรรู้: ถ้าบันทึกไม่สำเร็จ ฟังก์ชันนี้จะ rollback ทั้ง session
ดังนั้นให้ commit สลิปทีละใบ อย่าบันทึกหลายใบแล้วค่อย commit ทีเดียว
"""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.contracts import CheckResult, SlipData
from app.verify.duplicate import normalize_ref
from app.verify.models import Slip


class DuplicateAtSave(Exception):
    """มีสลิปเลขอ้างอิงเดียวกันถูกบันทึกเป็น passed/suspicious ไปก่อนหน้าเสี้ยววินาที
    (2 คนส่งสลิปใบเดียวกันพร้อมกัน) คนเรียกควรเปลี่ยนผลเป็นสลิปซ้ำ แล้วบันทึกใหม่เป็น failed
    """


class AlreadyProcessed(Exception):
    """ข้อความ LINE นี้เคยบันทึกแล้ว (LINE ส่ง webhook ซ้ำ) ไม่ต้องตอบลูกค้าซ้ำ"""

#รับข้อมูลสลิปกับผลตัดสิน แล้วบันทึกเป็น 1 แถวในตาราง
def save_slip(
    session: Session,
    *,                  #บังคับให้คนเรียกพิมพ์ชื่อทุกช่อง เช่น shop_id="S1" จะได้ไม่ใส่สลับช่องกันโดยไม่รู้ตัว
    shop_id: str,
    line_user_id: str,
    line_message_id: str,
    slip_data: SlipData,
    result: CheckResult,
) -> Slip:
    slip = Slip(
        shop_id=shop_id,
        line_user_id=line_user_id,
        line_message_id=line_message_id,
        trans_ref=normalize_ref(slip_data.trans_ref) or None,   #ทำเลขอ้างอิงให้เป็นรูปแบบเดียวกันก่อนบันทึก ถ้าอ่านเลขไม่ได้ (ได้ข้อความว่าง) ให้เก็บเป็นค่าว่าง (None)
        bank=slip_data.bank,
        amount=slip_data.amount,
        verdict=result.verdict.value,   #แปลง ✅⚠️❌ เป็นคำว่า passed / suspicious / failed ตามที่ตารางเก็บ
        fraud_score=result.fraud_score,
        reasons=list(result.reasons),
        layers=[layer.model_dump(mode="json") for layer in result.layers],  #แปลงผลแต่ละชั้นเป็นข้อมูลแบบ JSON เพื่อเก็บลงคอลัมน์ layers
    )
    session.add(slip)
    #ถ้าฐานข้อมูลปฏิเสธ (ผิดกฎห้ามซ้ำ) จะยกเลิกการบันทึก (rollback) แล้วดูข้อความ error ว่าซ้ำเพราะอะไร 
    # จากนั้นโยน error ที่ตรงกับสาเหตุออกไป ถ้าเป็นสาเหตุอื่นที่ไม่รู้จัก ก็โยน error เดิมออกไป (raise)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        message = str(exc.orig)
        if "line_message_id" in message:
            raise AlreadyProcessed(line_message_id) from exc
        if "uq_slips_active_trans_ref" in message or "slips.trans_ref" in message:
            raise DuplicateAtSave(slip.trans_ref) from exc
        raise
    return slip