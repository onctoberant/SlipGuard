"""L1: เช็กเบื้องต้นว่ารูปที่ได้มาพอจะตรวจต่อได้ไหม

เช็กตามลำดับนี้ เจอปัญหาแรกก็หยุดเลย:
    1. เปิดรูปได้ไหม (ไฟล์เสีย / ไม่ใช่รูป)
    2. รูปเล็กเกินไปไหม
    3. รูปเป็นแนวนอนไหม (สลิปจากแอปธนาคารเป็นแนวตั้งเสมอ)
    4. รูปเบลอไหม (ใช้ variance ของ Laplacian ค่ายิ่งต่ำยิ่งเบลอ)

กฎ: L1 ห้ามตัดสินว่า "ปลอม" เอง risk สูงสุดแค่ MAX_RISK (= ⚠️)
เพราะยังไม่ได้ทดสอบกับสลิปจริงจำนวนมาก ผลแค่บอกว่าให้ลูกค้าส่งรูปใหม่ / ให้แม่ค้าดูเอง

ค่า threshold ด้านล่างเป็นค่าตั้งต้น ปรับได้ด้วยชุด train/val เท่านั้น (ห้ามดู test)
ดูผล L1 กับสลิปจริงได้จาก eval_vision.py คอลัมน์ "L1 ผ่าน" + l1_reason ใน per_image.csv
"""

from __future__ import annotations

from typing import Union

import cv2
import numpy as np

from app.core.contracts import LayerResult

ImageInput = Union[bytes, bytearray, memoryview, np.ndarray]

LAYER = "L1_precheck"

# risk สูงสุดที่ L1 ให้ได้: 40 = ⚠️ (scoring.py: SUSPICIOUS_AT=30, FAIL_AT=70)
MAX_RISK = 40

# ด้านที่สั้นกว่าของรูปต้องยาวอย่างน้อยเท่านี้ (px)
# สลิปจากแอปปกติกว้าง 700px ขึ้นไป ต่ำกว่า 300px ตัวหนังสือแทบอ่านไม่ออก
MIN_SIDE_PX = 300

# variance ของ Laplacian ต่ำกว่านี้ถือว่าเบลอ (วัดหลังย่อรูปให้ด้านสั้น = BLUR_SIDE_PX)
BLUR_THRESHOLD = 100.0

# ย่อรูปให้ด้านสั้นเหลือเท่านี้ก่อนวัดความคม (บีม 19 พ.ย.)
# เหตุผล: ค่า Laplacian ขึ้นกับความละเอียดรูป สลิปคมใบเดียวกันที่ขยาย 2 เท่า คะแนนตกจาก 978 เหลือ 81
# (โดนว่าเบลอทั้งที่ไม่เบลอ) พอย่อเป็นขนาดเดียวกันก่อนวัด ได้ 615 ส่วนรูปที่เบลอจริงยังได้ต่ำกว่า 100
BLUR_SIDE_PX = 720


def load_image(image: ImageInput) -> np.ndarray | None:
    """รับ bytes (jpg/png จาก LINE) หรือ ndarray คืนรูป BGR หรือ None ถ้าเปิดไม่ได้

    ใช้แบบเดียวกับ load_image ใน qr.py เพื่อให้ L1/L2 เปิดรูปแบบเดียวกัน
    """
    if isinstance(image, np.ndarray):
        return image if image.size else None
    buf = np.frombuffer(bytes(image), dtype=np.uint8)
    if buf.size == 0:
        return None
    try:
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)  # ถ้าไม่ใช่รูปจะได้ None
    except cv2.error:
        return None


def blur_score(img: np.ndarray) -> float:
    """variance ของ Laplacian ยิ่งต่ำยิ่งเบลอ

    Laplacian หาขอบในรูป รูปคมมีขอบชัดเยอะ ค่าจะกระจายมาก (variance สูง)
    รูปเบลอขอบจาง ค่าจะใกล้ ๆ กันหมด (variance ต่ำ)

    ย่อรูปใหญ่ให้ด้านสั้น = BLUR_SIDE_PX ก่อน เพื่อให้รูปทุกความละเอียดวัดด้วยมาตรฐานเดียวกัน
    (รูปที่เล็กกว่านั้นไม่ขยาย เพราะการขยายทำให้ภาพนุ่มลงเอง)
    """
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    scale = BLUR_SIDE_PX / min(gray.shape[:2])
    if scale < 1:
        # INTER_AREA = วิธีย่อที่เฉลี่ยพิกเซล ไม่สร้างขอบปลอมขึ้นมา
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _fail(reason: str) -> LayerResult:
    return LayerResult(layer=LAYER, passed=False, risk=MAX_RISK, reason=reason)


def precheck(image: ImageInput) -> LayerResult:
    """ฟังก์ชันหลักของ L1: รับรูปสลิป คืน LayerResult"""
    img = load_image(image)
    if img is None:
        return _fail("เปิดรูปไม่ได้ หรือไฟล์ไม่ใช่รูป กรุณาส่งรูปสลิปใหม่")

    height, width = img.shape[:2]
    if min(height, width) < MIN_SIDE_PX:
        return _fail(f"รูปเล็กเกินไป ({width}x{height}px) กรุณาส่งรูปสลิปตัวเต็ม")

    if width > height:
        return _fail("รูปเป็นแนวนอน ดูไม่เหมือนสลิป กรุณาส่งรูปสลิปจากแอปธนาคาร")

    score = blur_score(img)
    if score < BLUR_THRESHOLD:
        return _fail(f"รูปเบลอ อ่านไม่ชัด (ความคม {score:.0f}) กรุณาส่งรูปที่ชัดกว่านี้")

    return LayerResult(layer=LAYER, passed=True, risk=0)
