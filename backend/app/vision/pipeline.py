"""ตรวจภาพสลิป L1–L5 (คน C)

TODO คน C:
- L1 เป็นรูปสลิปไหม / ชัดไหม
- L2 อ่าน QR บนสลิป → trans_ref
- L3 OCR ยอดเงิน วันเวลา ชื่อ ธนาคาร
- L4 layout ตรงกับธนาคารไหม
- L5 ร่องรอยการตัดต่อ
"""

from app.core.contracts import LayerResult, SlipData


def check_image(image_bytes: bytes) -> tuple[list[LayerResult], SlipData]:
    """รับรูปสลิป คืนผลแต่ละชั้น + ข้อมูลที่อ่านได้"""
    if not image_bytes:
        return [LayerResult(layer="L1_precheck", passed=False, risk=100, reason="ไม่มีรูป")], SlipData()

    # TODO: แทนที่ด้วยการตรวจจริง
    layers = [LayerResult(layer="L1_precheck", passed=True)]
    return layers, SlipData()
