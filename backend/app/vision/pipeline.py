"""ตรวจภาพสลิป L1–L5 — จุดเดียวที่ webhook (แพรว) และสคริปต์วัดผล (วี) เรียกใช้

    from app.vision.pipeline import run_pipeline
    slip_data, vision_layers = run_pipeline(image_bytes)   # ชื่อ + ลำดับ (SlipData, layers) ตามที่ทีมตกลง

ชั้นที่รันตามลำดับ:
- L1 precheck  เช็กรูป: เปิดได้ / ไม่เล็กเกิน / ไม่แนวนอน / ไม่เบลอ          — บีม (ชิชาเขียนรอบแรก)
- L2 qr        อ่าน QR → เลขอ้างอิง, ธนาคาร, ข้อความ QR เต็ม (qr_payload)  — บีม
- L3 ocr       อ่านตัวหนังสือ → ยอดเงิน, วันเวลาโอน (transferred_at), ธนาคาร — บีม
- L5 tamper    ร่องรอยตัดต่อ (model ที่เทรนเอง)                             — ชิชา (เสียบอัตโนมัติเมื่อมีไฟล์ tamper.py)
- (L4 layout ตัดออกตามแผนเร่ง 19 พ.ย.)

กติกา:
- เปิดรูปครั้งเดียว แล้วส่งรูปที่เปิดแล้วให้ L1–L3 (ไม่ decode ซ้ำ ประหยัดเวลา)
- เปิดรูปไม่ได้ → คืนแค่ผล L1 (ชั้นอื่นทำอะไรกับไฟล์เสียไม่ได้)
- L1 ไม่ผ่านด้วยเหตุอื่น (เล็ก / แนวนอน / เบลอ) → L2/L3/L5 ยังรันต่อ
  เพราะหลายรูปยังอ่าน QR/ตัวหนังสือได้ ได้ข้อมูลไปช่วยตัดสิน (L1 แค่เตือน ⚠️)
- ฟังก์ชันนี้ไม่ throw: ทุกชั้นคืน LayerResult เสมอ (webhook ไม่ล่มเพราะรูปแปลก)
- L1–L3 ไม่ตัดสิน ❌ เอง (risk สูงสุด 40/60/30) การตัดสินอยู่ที่ decide() ของวี
"""

from app.core.contracts import LayerResult, SlipData
from app.vision.ocr import check_ocr
from app.vision.precheck import ImageInput, load_image, precheck
from app.vision.qr import check_qr

# ---------------------------------------------------------------- ช่องเสียบ L5 ของชิชา
# ชิชาแค่สร้าง backend/app/vision/tamper.py ที่มี check_tamper(image) -> LayerResult("L5_tamper")
# แล้ว pipeline จะเรียกให้เอง ไม่ต้องแก้ไฟล์นี้ (ลดโอกาสชนไฟล์ตอนต่อระบบวันอาทิตย์)
try:
    from app.vision.tamper import check_tamper
except ModuleNotFoundError as exc:
    if exc.name != "app.vision.tamper":
        # tamper.py มีอยู่ แต่ข้างในพัง (เช่นลืมลง onnxruntime) → ต้องเห็น error ไม่ใช่เงียบแล้วข้าม L5
        raise
    check_tamper = None  # ยังไม่มีไฟล์ tamper.py → ข้าม L5 ไปก่อน

L5_LAYER = "L5_tamper"


def merge_slip_data(from_qr: SlipData, from_ocr: SlipData) -> SlipData:
    """รวมข้อมูลจาก L2 (QR) + L3 (OCR) เป็น SlipData ชุดเดียว

    - เลขอ้างอิง / ข้อความ QR: จาก QR เท่านั้น (OCR อ่านเลขยาวๆ พลาดง่าย)
    - ธนาคาร: QR ก่อน (เป็นมาตรฐาน แม่นกว่า) ถ้า QR อ่านไม่ได้ค่อยใช้ OCR
    - ยอดเงิน / วันเวลาโอน: จาก OCR (QR สลิปไม่มีข้อมูลนี้)
    """
    return SlipData(
        trans_ref=from_qr.trans_ref,
        qr_payload=from_qr.qr_payload,
        bank=from_qr.bank or from_ocr.bank,
        amount=from_ocr.amount,
        transferred_at=from_ocr.transferred_at,
    )


def _run_tamper(image: ImageInput) -> LayerResult:
    """เรียก L5 ของชิชาแบบกันล่ม: ถ้า L5 error ให้ ⚠️ (risk 30) แทนที่จะทำ webhook ล่มทั้งตัว"""
    try:
        return check_tamper(image)
    except Exception as exc:  # noqa: BLE001 — model โหลดไม่ได้ / รูปแปลก ฯลฯ
        return LayerResult(layer=L5_LAYER, passed=False, risk=30,
                           reason=f"ระบบตรวจร่องรอยตัดต่อขัดข้อง ({type(exc).__name__})")


def run_pipeline(image: ImageInput) -> tuple[SlipData, list[LayerResult]]:
    """รับรูปสลิป (bytes จาก LINE) คืน (ข้อมูลที่อ่านได้, ผลแต่ละชั้น L1→L2→L3→L5)"""
    img = load_image(image)                          # เปิดรูปครั้งเดียว (None = ไฟล์เสีย/ไม่ใช่รูป)
    l1 = precheck(img if img is not None else image)
    if img is None:
        return SlipData(), [l1]                      # เปิดรูปไม่ได้ จบที่ L1

    l2, from_qr = check_qr(img)                      # ส่งรูปที่เปิดแล้ว ไม่ต้อง decode ซ้ำ
    l3, from_ocr = check_ocr(img)
    layers = [l1, l2, l3]

    if check_tamper is not None:
        # ส่งไฟล์ต้นฉบับ (bytes) ให้ L5 เปิดเองตามวิธีที่ L5 ต้องการ: ข้อมูลครบที่สุด (เช่นค่าการบีบอัด JPEG เดิม
        # ที่หายไปหลัง decode) และ L5 ไม่ผูกกับวิธีเปิดรูปของ L1 · ตอนนี้ ELA ของชิชาเปิดรูปแล้ว save JPEG ซ้ำเทียบพิกเซล
        layers.append(_run_tamper(image))

    return merge_slip_data(from_qr, from_ocr), layers


def check_image(image: ImageInput) -> tuple[list[LayerResult], SlipData]:
    """ชื่อเดิม (คืน layers ก่อน) เก็บไว้ให้โค้ดเก่าที่ยังเรียกอยู่ — โค้ดใหม่ให้ใช้ run_pipeline()"""
    slip_data, layers = run_pipeline(image)
    return layers, slip_data
