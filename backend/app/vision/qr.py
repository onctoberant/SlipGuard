"""L2: อ่าน QR จากรูปสลิปโอนเงิน แล้วดึงเลขอ้างอิง (transRef)

สลิปของธนาคารไทยมี mini-QR สำหรับตรวจสลิป เป็นข้อความแบบ TLV
(tag 2 หลัก + ความยาว 2 หลัก + ค่า) เช่น

    0041 0006000001 0103004 0225<transRef 25 ตัว> 5102TH 9104<CRC>

    tag 00 = ข้อมูลสลิป มี sub-tag ข้างใน
        00 = API ID (ปกติ "000001")
        01 = รหัสธนาคารผู้โอน 3 หลัก เช่น 004 = กสิกรไทย
        02 = เลขอ้างอิงรายการ (transRef)
    tag 51 = รหัสประเทศ ("TH")
    tag 91 = CRC-16/CCITT-FALSE ของข้อความทั้งหมดจนถึง "9104"

ฟังก์ชันที่ส่วนอื่นเรียกใช้:
- `check_qr(image)` → (LayerResult, SlipData) ตาม contracts.py ใช้ใน pipeline
- `read_slip_qr(image)` → QRResult รายละเอียดเต็ม (ไม่ throw)

ยังไม่ได้ต่อเข้า pipeline.py เพื่อไม่ให้ชนกับงาน precheck ของชิชา
ต่อหลังจาก PR นั้น merge แล้ว
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Union

import cv2
import numpy as np

from app.core.contracts import LayerResult, SlipData

ImageInput = Union[bytes, bytearray, memoryview, np.ndarray]

SLIP_API_ID = "000001"

# รหัสธนาคาร 3 หลัก (ใช้แสดงผล ถ้าไม่รู้จักจะเป็น None ไม่ถือว่าผิด)
BANK_CODES: dict[str, str] = {
    "002": "BBL",    # กรุงเทพ
    "004": "KBANK",  # กสิกรไทย
    "006": "KTB",    # กรุงไทย
    "011": "TTB",    # ทีทีบี
    "014": "SCB",    # ไทยพาณิชย์
    "022": "CIMBT",  # ซีไอเอ็มบี ไทย
    "024": "UOBT",   # ยูโอบี
    "025": "BAY",    # กรุงศรีอยุธยา
    "030": "GSB",    # ออมสิน
    "033": "GHB",    # อาคารสงเคราะห์
    "034": "BAAC",   # ธ.ก.ส.
    "067": "TISCO",  # ทิสโก้
    "069": "KKP",    # เกียรตินาคินภัทร
    "073": "LHB",    # แลนด์ แอนด์ เฮ้าส์
}


class QRStatus(str, Enum):
    OK = "ok"                      # อ่านได้ เป็นสลิป CRC ถูก
    NO_QR = "no_qr"                # ไม่เจอ QR ในรูป (อาจถูกครอป/เบลอ/ไม่ใช่สลิป)
    NOT_SLIP_QR = "not_slip_qr"    # เจอ QR แต่ไม่ใช่ QR ของสลิป (เช่น URL, QR รับเงิน)
    BAD_CHECKSUM = "bad_checksum"  # รูปแบบเหมือนสลิปแต่ CRC ไม่ตรง → น่าสงสัยว่าถูกแก้
    INVALID_IMAGE = "invalid_image"  # เปิดรูปไม่ได้


@dataclass(frozen=True)
class SlipQR:
    trans_ref: str
    sending_bank_code: str
    api_id: str
    country: str
    raw: str

    @property
    def sending_bank(self) -> str | None:
        return BANK_CODES.get(self.sending_bank_code)


@dataclass(frozen=True)
class QRResult:
    status: QRStatus
    slip: SlipQR | None = None
    raw_texts: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return self.status is QRStatus.OK

    @property
    def trans_ref(self) -> str | None:
        return self.slip.trans_ref if self.slip else None


class SlipQRError(ValueError):
    """ข้อความใน QR ไม่ใช่รูปแบบสลิป"""


class SlipQRChecksumError(SlipQRError):
    """รูปแบบเป็นสลิป แต่ CRC ไม่ตรง"""


# ---------------------------------------------------------------- parsing


def crc16_ccitt(data: str) -> str:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) คืนเป็น hex ตัวใหญ่ 4 ตัว"""
    crc = 0xFFFF
    for byte in data.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return f"{crc:04X}"


def parse_tlv(text: str) -> dict[str, str]:
    """แยก TLV (tag 2 หลัก, ความยาว 2 หลัก) ถ้ารูปแบบผิดจะ raise SlipQRError"""
    out: dict[str, str] = {}
    i = 0
    while i < len(text):
        head = text[i : i + 4]
        if len(head) < 4 or not head.isdigit():
            raise SlipQRError(f"TLV header ผิดที่ตำแหน่ง {i}: {head!r}")
        tag, length = head[:2], int(head[2:])
        value = text[i + 4 : i + 4 + length]
        if len(value) != length:
            raise SlipQRError(f"tag {tag} ยาวไม่ครบ ({len(value)}/{length})")
        out[tag] = value
        i += 4 + length
    return out


def parse_slip_payload(text: str) -> SlipQR:
    """แปลงข้อความจาก QR เป็น SlipQR

    raise SlipQRError ถ้าไม่ใช่ QR สลิป
    raise SlipQRChecksumError ถ้าเป็นรูปแบบสลิปแต่ CRC ไม่ตรง
    """
    text = text.strip()
    top = parse_tlv(text)

    if "00" not in top or "91" not in top:
        raise SlipQRError("ไม่มี tag 00 หรือ 91")
    try:
        inner = parse_tlv(top["00"])
    except SlipQRError as e:
        raise SlipQRError(f"tag 00 ไม่ใช่ข้อมูลสลิป: {e}") from e

    api_id = inner.get("00", "")
    bank = inner.get("01", "")
    trans_ref = inner.get("02", "")
    if api_id != SLIP_API_ID or not (len(bank) == 3 and bank.isdigit()) or not trans_ref:
        raise SlipQRError("sub-tag ใน tag 00 ไม่ตรงรูปแบบสลิป")

    # tag 91 ต้องอยู่ท้ายสุด CRC คำนวณจากทุกอย่างก่อนค่า CRC (รวม "9104")
    if not text.endswith("91" + f"{len(top['91']):02d}" + top["91"]):
        raise SlipQRError("tag 91 ไม่ได้อยู่ท้ายข้อความ")
    expected = crc16_ccitt(text[: -len(top["91"])])
    if top["91"].upper() != expected:
        raise SlipQRChecksumError(f"CRC ไม่ตรง: ใน QR={top['91']} คำนวณได้={expected}")

    return SlipQR(
        trans_ref=trans_ref,
        sending_bank_code=bank,
        api_id=api_id,
        country=top.get("51", ""),
        raw=text,
    )


# ---------------------------------------------------------------- decoding


def load_image(image: ImageInput) -> np.ndarray | None:
    """รับ bytes (jpg/png จาก LINE) หรือ ndarray คืนรูป BGR/gray หรือ None ถ้าเปิดไม่ได้"""
    if isinstance(image, np.ndarray):
        return image if image.size else None
    buf = np.frombuffer(bytes(image), dtype=np.uint8)
    if buf.size == 0:
        return None
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def _variants(img: np.ndarray):
    """ลองหลายแบบ เพราะสลิปจริงมักถูกบีบอัด/ย่อ/มีพื้นหลังสี"""
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    yield gray
    h, w = gray.shape[:2]
    if max(h, w) < 1200:
        yield cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    yield cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    yield cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10
    )


def _detectors():
    yield cv2.QRCodeDetector()
    if hasattr(cv2, "QRCodeDetectorAruco"):
        yield cv2.QRCodeDetectorAruco()


def decode_qr_texts(img: np.ndarray) -> list[str]:
    """คืนข้อความจาก QR ทุกตัวที่อ่านได้ (ไม่ซ้ำ เรียงตามที่เจอ)"""
    found: list[str] = []
    for variant in _variants(img):
        for det in _detectors():
            try:
                ok, texts, _, _ = det.detectAndDecodeMulti(variant)
            except cv2.error:
                ok, texts = False, ()
            if not ok or not any(texts):
                try:
                    single, _, _ = det.detectAndDecode(variant)
                except cv2.error:
                    single = ""
                texts = (single,) if single else ()
            for t in texts:
                if t and t not in found:
                    found.append(t)
        if found:
            break
    return found


def read_slip_qr(image: ImageInput) -> QRResult:
    """ฟังก์ชันหลักของ L2: รับรูปสลิป คืน QRResult (ไม่ throw)"""
    img = load_image(image)
    if img is None:
        return QRResult(QRStatus.INVALID_IMAGE)

    texts = tuple(decode_qr_texts(img))
    if not texts:
        return QRResult(QRStatus.NO_QR)

    status = QRStatus.NOT_SLIP_QR
    for t in texts:
        try:
            return QRResult(QRStatus.OK, parse_slip_payload(t), texts)
        except SlipQRChecksumError:
            status = QRStatus.BAD_CHECKSUM
        except SlipQRError:
            pass
    return QRResult(status, None, texts)


# ---------------------------------------------------------------- contracts


LAYER_NAME = "L2_qr"

# (risk, เหตุผล) ตาม threshold ใน verify/scoring.py: ≥30 น่าสงสัย, ≥70 ไม่ผ่าน
# ยังไม่ได้ทดสอบกับสลิปจริง จึงยังไม่ให้ L2 ตัดสิน "ไม่ผ่าน" เองสักกรณี
# TODO: ทดสอบกับชุดสลิปของชิชาแล้ว ถ้าสลิปจริง CRC ถูกทุกใบ ให้ขึ้น BAD_CHECKSUM เป็น 90
_RISK: dict[QRStatus, tuple[int, str]] = {
    QRStatus.OK: (0, ""),
    QRStatus.NO_QR: (40, "ไม่พบ QR บนสลิป (อาจถูกครอปหรือไม่ใช่สลิป)"),
    QRStatus.NOT_SLIP_QR: (50, "QR บนรูปไม่ใช่ QR ของสลิปธนาคาร"),
    QRStatus.BAD_CHECKSUM: (60, "ข้อมูลใน QR ไม่ตรง checksum อาจถูกแก้ไข"),
    QRStatus.INVALID_IMAGE: (40, "เปิดรูปไม่ได้"),
}


def to_contract(result: QRResult) -> tuple[LayerResult, SlipData]:
    risk, reason = _RISK[result.status]
    layer = LayerResult(layer=LAYER_NAME, passed=result.ok, risk=risk, reason=reason)
    if not result.slip:
        return layer, SlipData()
    bank = result.slip.sending_bank or result.slip.sending_bank_code
    return layer, SlipData(trans_ref=result.slip.trans_ref, bank=bank)


def check_qr(image: ImageInput) -> tuple[LayerResult, SlipData]:
    """L2 สำหรับ pipeline: รับรูป คืนผลชั้น L2 + ข้อมูลที่อ่านได้"""
    return to_contract(read_slip_qr(image))


def build_slip_payload(trans_ref: str, bank_code: str = "004", country: str = "TH") -> str:
    """สร้างข้อความ QR สลิปพร้อม CRC (ใช้ในเทสต์และทำข้อมูลตัวอย่าง)"""
    inner = f"00{len(SLIP_API_ID):02d}{SLIP_API_ID}01{len(bank_code):02d}{bank_code}02{len(trans_ref):02d}{trans_ref}"
    body = f"00{len(inner):02d}{inner}51{len(country):02d}{country}9104"
    return body + crc16_ccitt(body)
