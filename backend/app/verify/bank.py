"""L6 ตรวจกับธนาคาร 

ส่งข้อความใน QR ของสลิป (qr_payload) ไปให้ API ตรวจสลิป แล้วได้ข้อมูลจริงจากธนาคารกลับมา
ตอนนี้ใช้ FakeSlipVerifier (ตัวปลอม) ในเทสต์และ CI ไปก่อน ไม่เปลืองโควตา API
Sprint 3 ค่อยเพิ่มตัวจริงที่เรียก API (อ่าน key จาก .env)

กฎ: decide() จะไม่ให้ ✅ ถ้าชั้นนี้ไม่ผ่าน (passed=True)
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from app.core.contracts import LayerResult

LAYER_NAME = "L6_transaction"

#กล่องเก็บข้อมูลจริงที่ธนาคารตอบกลับมา ได้แก่ เลขอ้างอิง ยอดเงิน วันเวลาโอน และบัญชีผู้รับ @dataclass(frozen=True) แปลว่าสร้างแล้วแก้ค่าไม่ได้
@dataclass(frozen=True)
class BankRecord:
    """ข้อมูลจริงจากธนาคาร ตามที่ API ตรวจสลิปส่งกลับมา"""

    trans_ref: str
    amount: Decimal
    transferred_at: datetime | None = None
    receiver_account: str | None = None  # API มักปิดบางหลัก เช่น "xxx-x-x6789-x"
    receiver_name: str | None = None


class BankNotFound(Exception):
    """ธนาคารไม่มีรายการโอนนี้ (สลิปปลอม หรือ QR ถูกแก้)"""

#	error ที่หมายถึงถามธนาคารไม่ได้ตอนนี้ เช่น API ล่มหรือหมดโควตา
class BankUnavailable(Exception):
    """เช็กกับธนาคารไม่ได้ตอนนี้ เช่น API ล่ม หมดโควตา หรือรอนานเกิน"""

#ข้อตกลงว่าตัวถามธนาคารทุกตัวต้องมีฟังก์ชัน verify() ที่รับ QR แล้วคืน BankRecord ตัวปลอมกับตัวจริงหน้าตาเหมือนกัน วันหลังสลับเป็นตัวจริงได้โดยไม่ต้องแก้ check_bank()
class SlipVerifier(Protocol):
    """ตัวกลางสำหรับถามธนาคาร ตัวปลอมและตัวจริงต้องมีฟังก์ชันนี้เหมือนกัน"""

    def verify(self, qr_payload: str) -> BankRecord: ...

#ตัวปลอม ตอบตามข้อมูลที่ตั้งไว้ใน records ตั้ง down=True เพื่อจำลองว่า API ล่มได้ และจดไว้ใน calls ว่าถูกเรียกกี่ครั้ง
class FakeSlipVerifier:
    """ตัวปลอมสำหรับเทสต์และ CI ตอบตามข้อมูลที่ตั้งไว้ ไม่เรียก API จริง"""

    def __init__(self, records: dict[str, BankRecord] | None = None, down: bool = False):
        self.records = records or {}
        self.down = down
        self.calls: list[str] = []

    def verify(self, qr_payload: str) -> BankRecord:
        self.calls.append(qr_payload)
        if self.down:
            raise BankUnavailable("fake API down")
        if qr_payload not in self.records:
            raise BankNotFound(qr_payload)
        return self.records[qr_payload]

#ฟังก์ชันหลัก ถามธนาคารแล้วแปลงคำตอบเป็นผลของชั้น L6 คืนค่า 2 อย่าง คือผลตัดสิน และข้อมูลจากธนาคาร (ส่งต่อให้เช็กบัญชีผู้รับกับเช็กสลิปเก่า)
def check_bank(
    verifier: SlipVerifier,
    qr_payload: str | None,
    slip_amount: Decimal | None,
) -> tuple[LayerResult, BankRecord | None]:
    """คืน (ผลของชั้น L6, ข้อมูลจากธนาคาร)

    ข้อมูลจากธนาคารส่งต่อให้ชั้นอื่นใช้: บัญชีผู้รับ → check_receiver(), วันเวลาโอน → check_slip_age()
    """
    # ไม่มีข้อมูล QR = ถามธนาคารไม่ได้ ไม่ลงโทษซ้ำ (L2 ให้ risk แล้ว)
    # passed=False ทำให้ decide() ไม่ให้ ✅ และเติมเหตุผล "ยังยืนยันธุรกรรมกับธนาคารไม่ได้" เอง
    if not qr_payload:
        return LayerResult(layer=LAYER_NAME, passed=False, risk=0), None

    try:
        record = verifier.verify(qr_payload)
    except BankNotFound:
        return LayerResult(layer=LAYER_NAME, passed=False, risk=100,
                           reason="ไม่พบรายการโอนนี้ที่ธนาคาร"), None
    except BankUnavailable:
        return LayerResult(layer=LAYER_NAME, passed=False, risk=0), None

    # ยอดในรูปไม่ตรงกับยอดจริง = แก้ตัวเลขในรูป
    if slip_amount is not None and record.amount != slip_amount:
        return LayerResult(layer=LAYER_NAME, passed=False, risk=100,
                           reason=f"ยอดเงินไม่ตรงกับธนาคาร (ธนาคารแจ้ง {record.amount:,.2f} บาท)"), record

    return LayerResult(layer=LAYER_NAME, passed=True, risk=0), record