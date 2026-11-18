"""สร้างรูปสลิปจำลองสำหรับเทสต์ (ไม่ใช้สลิปจริงของใคร)

ใช้ร่วมกันใน test_vision_ocr.py และ test_eval_vision.py
"""

from __future__ import annotations

import glob
import shutil

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

_FONT_GLOBS = [
    "/usr/share/fonts/opentype/tlwg/Loma.otf",
    "/usr/share/fonts/**/Loma*.ttf",
    "/usr/share/fonts/**/Garuda*.[ot]tf",
    "/usr/share/fonts/**/NotoSansThai-Regular.ttf",
    "C:/Windows/Fonts/tahoma.ttf",
    "C:/Windows/Fonts/leelawad.ttf",
]


def thai_font_path() -> str | None:
    for pattern in _FONT_GLOBS:
        hits = glob.glob(pattern, recursive=True)
        if hits:
            return hits[0]
    return None


def tesseract_thai_ready() -> bool:
    """มี tesseract + ภาษาไทย + ฟอนต์ไทยสำหรับวาดรูปทดสอบ"""
    if not shutil.which("tesseract") or not thai_font_path():
        return False
    try:
        import pytesseract

        return "tha" in pytesseract.get_languages(config="")
    except Exception:  # noqa: BLE001
        return False


KBANK_LINES = [
    "โอนเงินสำเร็จ",
    "18 พ.ย. 69 14:32 น.",
    "นาย สมชาย ใจดี",
    "ธ.กสิกรไทย",
    "xxx-x-x1234-x",
    "นาง สมหญิง รักดี",
    "ธ.ไทยพาณิชย์",
    "xxx-x-x5678-x",
    "จำนวน:",
    "1,250.00 บาท",
    "ค่าธรรมเนียม:",
    "0.00 บาท",
]


def render_slip(lines: list[str], qr_text: str | None = None, size=(720, 1280), font_size=34) -> np.ndarray:
    """วาดสลิปจำลอง (BGR) มีหัวสีเขียว ตัวหนังสือไทย และ QR มุมล่างขวาถ้าให้ qr_text"""
    font_path = thai_font_path()
    if font_path is None:
        raise RuntimeError("ไม่มีฟอนต์ไทยในเครื่อง")
    img = Image.new("RGB", size, (250, 250, 248))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, size[0], 140], fill=(0, 160, 80))
    head = ImageFont.truetype(font_path, font_size + 8)
    body = ImageFont.truetype(font_path, font_size)
    draw.text((40, 40), lines[0], font=head, fill="white")
    y = 190
    for line in lines[1:]:
        draw.text((40, y), line, font=body, fill=(30, 30, 30))
        y += font_size + 26
    bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    if qr_text:
        qr = cv2.QRCodeEncoder.create().encode(qr_text)
        qr = cv2.resize(qr, None, fx=5, fy=5, interpolation=cv2.INTER_NEAREST)
        qr = cv2.copyMakeBorder(qr, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=255)
        qr = cv2.cvtColor(qr, cv2.COLOR_GRAY2BGR)
        h, w = qr.shape[:2]
        bgr[size[1] - h - 30 : size[1] - 30, size[0] - w - 30 : size[0] - 30] = qr
    return bgr


def to_jpeg(img: np.ndarray, quality: int = 85) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return buf.tobytes()
