"""ตรวจภาพสลิป L1–L5

- L1 precheck  เช็กรูป (เปิดได้ / ขนาด / แนวตั้ง / ความคม)        — บีม (ชิชาเขียนรอบแรก)
- L2 qr        อ่าน QR → เลขอ้างอิง, ธนาคาร, ข้อความ QR เต็ม     — บีม
- L3 ocr       อ่านตัวหนังสือ → ยอดเงิน, วันเวลาโอน, ธนาคาร      — บีม
- L4 layout    layout ตรงกับธนาคารไหม                             — ชิชา (TODO)
- L5 tamper    ร่องรอยการตัดต่อ                                   — ชิชา (TODO)

กติกา:
- เปิดรูปครั้งเดียวแล้วส่งรูปที่เปิดแล้วให้ทุกชั้น (ไม่ decode ซ้ำ)
- เปิดรูปไม่ได้ → คืนแค่ผล L1 (ชั้นอื่นทำอะไรไม่ได้)
- L1 ไม่ผ่านด้วยเหตุอื่น (เล็ก / แนวนอน / เบลอ) → L2/L3 ยังรันต่อ
  เพราะหลายรูปยังอ่าน QR/ตัวหนังสือได้ ได้ข้อมูลไปช่วยแม่ค้าตัดสิน
- ไม่มีชั้นไหนใน L1–L3 ตัดสิน ❌ เอง (risk สูงสุด 40/60/30) การตัดสินอยู่ที่ decide() ของวี
"""

from app.core.contracts import LayerResult, SlipData
from app.vision.ocr import check_ocr
from app.vision.precheck import ImageInput, load_image, precheck
from app.vision.qr import check_qr


def merge_slip_data(from_qr: SlipData, from_ocr: SlipData) -> SlipData:
    """รวมข้อมูลจาก L2 + L3

    - เลขอ้างอิง / ข้อความ QR: จาก QR เท่านั้น (OCR อ่านเลขยาวพลาดง่าย)
    - ธนาคาร: QR ก่อน (มาตรฐาน แม่นกว่า) ถ้า QR อ่านไม่ได้ค่อยใช้ OCR
    - ยอดเงิน / วันเวลาโอน: จาก OCR (QR สลิปไม่มีข้อมูลนี้)
    """
    return SlipData(
        trans_ref=from_qr.trans_ref,
        qr_payload=from_qr.qr_payload,
        bank=from_qr.bank or from_ocr.bank,
        amount=from_ocr.amount,
        transferred_at=from_ocr.transferred_at,
    )


def check_image(image: ImageInput) -> tuple[list[LayerResult], SlipData]:
    """รับรูปสลิป (bytes จาก LINE หรือ ndarray) คืนผลแต่ละชั้น + ข้อมูลที่อ่านได้"""
    img = load_image(image)
    l1 = precheck(img if img is not None else image)
    if img is None:
        return [l1], SlipData()

    l2, from_qr = check_qr(img)
    l3, from_ocr = check_ocr(img)

    # TODO ชิชา (Sprint 4): L4 check_layout(img, slip.bank), L5 check_tamper(img)
    return [l1, l2, l3], merge_slip_data(from_qr, from_ocr)
