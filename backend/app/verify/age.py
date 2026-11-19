"""L7 เช็กสลิปเก่า 

ดูว่าสลิปโอนมานานแค่ไหนก่อนลูกค้าส่งมา กันคนเอาสลิปเก่าหลายวันก่อนมาใช้
- เก่าเกิน 24 ชั่วโมง → ⚠️ ให้แม่ค้าตรวจ (ไม่ ❌ เพราะลูกค้าบางคนส่งสลิปช้าจริง)
- เวลาในสลิปอยู่ในอนาคต → ⚠️ น่าสงสัยว่าแก้เวลา (เผื่อนาฬิกาเพี้ยนได้ 10 นาที)
- อ่านเวลาไม่ได้ → ไม่ลงโทษที่ชั้นนี้ (L3 OCR ของบีมให้ risk ไว้แล้ว)
"""

from datetime import datetime, timedelta, timezone

from app.core.contracts import LayerResult

LAYER_NAME = "L7_age"
BANGKOK = timezone(timedelta(hours=7))
MAX_AGE = timedelta(hours=24)
CLOCK_TOLERANCE = timedelta(minutes=10) #ยอมให้เวลาในสลิปล้ำหน้าเวลาปัจจุบันได้ 10 นาที เผื่อนาฬิกาในมือถือลูกค้ากับเซิร์ฟเวอร์ไม่ตรงกันเป๊ะ


#เวลาที่ OCR อ่านจากสลิปมักไม่มีเขตเวลาติดมา ฟังก์ชันนี้ใส่ให้เป็นเวลาไทย ถ้าไม่ใส่ Python จะเอาเวลา 2 แบบมาลบกันไม่ได้
def _with_timezone(moment: datetime) -> datetime:
    """เวลาที่ไม่มีเขตเวลา (เช่นอ่านจากสลิป) ถือว่าเป็นเวลาไทย"""
    return moment if moment.tzinfo else moment.replace(tzinfo=BANGKOK)

#รับเวลาโอนตามสลิป (transferred_at) กับเวลาที่ระบบได้รับสลิป (received_at) แล้วเอามาลบกันได้อายุของสลิป (age)
def check_slip_age(
    transferred_at: datetime | None,
    received_at: datetime,
    max_age: timedelta = MAX_AGE,
) -> LayerResult:
    if transferred_at is None:
        return LayerResult(layer=LAYER_NAME, passed=True, risk=0)

    age = _with_timezone(received_at) - _with_timezone(transferred_at)

    if age < -CLOCK_TOLERANCE:
        return LayerResult(layer=LAYER_NAME, passed=False, risk=60,
                           reason="เวลาในสลิปอยู่ในอนาคต")
    if age > max_age:
        hours = int(max_age.total_seconds() // 3600)
        return LayerResult(layer=LAYER_NAME, passed=False, risk=40,
                           reason=f"สลิปเก่าเกิน {hours} ชั่วโมง")
    return LayerResult(layer=LAYER_NAME, passed=True, risk=0)