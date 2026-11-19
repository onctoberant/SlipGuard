"""เทสต์ L2 อ่าน QR — สร้างรูป QR ขึ้นเองทั้งหมด ไม่ใช้รูปสลิปจริง"""

import cv2
import numpy as np
import pytest

from app.core.contracts import LayerResult, Verdict
from app.verify.scoring import decide
from app.vision.qr import (
    QRStatus,
    SlipQRChecksumError,
    SlipQRError,
    build_slip_payload,
    check_qr,
    crc16_ccitt,
    parse_slip_payload,
    read_slip_qr,
)

TRANS_REF = "2026111812345678901ABCDEF"


# ------------------------------------------------------------ helpers


def qr_image(text: str, scale: int = 6, border: int = 40) -> np.ndarray:
    img = cv2.QRCodeEncoder.create().encode(text)
    img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    return cv2.copyMakeBorder(img, border, border, border, border, cv2.BORDER_CONSTANT, value=255)


def to_bytes(img: np.ndarray, ext: str = ".png", **params) -> bytes:
    flags = [cv2.IMWRITE_JPEG_QUALITY, params["quality"]] if "quality" in params else []
    ok, buf = cv2.imencode(ext, img, flags)
    assert ok
    return buf.tobytes()


def fake_slip(text: str) -> np.ndarray:
    """รูปคล้ายสลิป: พื้นสีอ่อน มีตัวหนังสือ QR เล็กอยู่มุมขวาล่าง"""
    slip = np.full((1400, 800, 3), (250, 245, 235), dtype=np.uint8)
    cv2.rectangle(slip, (0, 0), (800, 160), (60, 140, 40), -1)
    cv2.putText(slip, "Transfer successful", (40, 100), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (255, 255, 255), 3)
    for i, line in enumerate(["From  xxx-x-x1234-x", "To    xxx-x-x5678-x", "Amount  1,250.00 THB"]):
        cv2.putText(slip, line, (40, 300 + i * 90), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (40, 40, 40), 2)
    qr = cv2.cvtColor(qr_image(text, scale=6, border=12), cv2.COLOR_GRAY2BGR)
    h, w = qr.shape[:2]
    slip[1400 - h - 40 : 1400 - 40, 800 - w - 40 : 800 - 40] = qr
    return slip


# ------------------------------------------------------------ parsing


def test_crc16_known_vector():
    # ค่ามาตรฐานของ CRC-16/CCITT-FALSE
    assert crc16_ccitt("123456789") == "29B1"


def test_parse_valid_payload():
    slip = parse_slip_payload(build_slip_payload(TRANS_REF, bank_code="014"))
    assert slip.trans_ref == TRANS_REF
    assert slip.sending_bank_code == "014"
    assert slip.sending_bank == "SCB"
    assert slip.country == "TH"


def test_parse_rejects_tampered_trans_ref():
    payload = build_slip_payload(TRANS_REF)
    tampered = payload.replace(TRANS_REF, TRANS_REF[:-1] + "Z")
    with pytest.raises(SlipQRChecksumError):
        parse_slip_payload(tampered)


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/promo",
        # QR รับเงิน PromptPay (ไม่ใช่สลิป) tag 00 = "01"
        "00020101021129370016A000000677010111011300668123456785802TH530376463041234",
        "hello",
        "",
    ],
)
def test_parse_rejects_non_slip(text):
    with pytest.raises(SlipQRError):
        parse_slip_payload(text)


# ------------------------------------------------------------ read_slip_qr (อ่านจากรูป)


def test_read_plain_qr_png():
    res = read_slip_qr(to_bytes(qr_image(build_slip_payload(TRANS_REF))))
    assert res.status is QRStatus.OK
    assert res.trans_ref == TRANS_REF
    assert res.slip.sending_bank == "KBANK"


def test_read_qr_inside_slip_like_jpeg():
    # LINE บีบอัดรูปเป็น JPEG
    data = to_bytes(fake_slip(build_slip_payload(TRANS_REF)), ".jpg", quality=70)
    res = read_slip_qr(data)
    assert res.status is QRStatus.OK
    assert res.trans_ref == TRANS_REF


def rotate_keep_all(img: np.ndarray, angle: float) -> np.ndarray:
    """หมุนรูปโดยขยายกรอบ ไม่ให้มุมถูกตัด"""
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(img, m, (nw, nh), borderValue=(255, 255, 255))


@pytest.mark.parametrize("angle", [8, 30, 90])
def test_read_rotated_slip(angle):
    # ลูกค้าถ่ายรูปสลิปจากจอแบบเอียง หรือส่งรูปแนวนอน
    rotated = rotate_keep_all(fake_slip(build_slip_payload(TRANS_REF)), angle)
    res = read_slip_qr(to_bytes(rotated))
    assert res.status is QRStatus.OK
    assert res.trans_ref == TRANS_REF


def test_read_image_without_qr():
    blank = np.full((600, 400, 3), 255, dtype=np.uint8)
    cv2.putText(blank, "no qr here", (40, 300), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
    res = read_slip_qr(to_bytes(blank))
    assert res.status is QRStatus.NO_QR
    assert res.trans_ref is None


def test_read_non_slip_qr():
    res = read_slip_qr(to_bytes(qr_image("https://example.com/promo")))
    assert res.status is QRStatus.NOT_SLIP_QR
    assert res.raw_texts == ("https://example.com/promo",)


def test_read_tampered_qr_flags_bad_checksum():
    payload = build_slip_payload(TRANS_REF)
    tampered = payload.replace(TRANS_REF, TRANS_REF[:-1] + "Z")
    res = read_slip_qr(to_bytes(qr_image(tampered)))
    assert res.status is QRStatus.BAD_CHECKSUM
    assert res.slip is None


@pytest.mark.parametrize("data", [b"", b"not an image at all"])
def test_read_invalid_image(data):
    assert read_slip_qr(data).status is QRStatus.INVALID_IMAGE


def test_accepts_numpy_array():
    res = read_slip_qr(qr_image(build_slip_payload(TRANS_REF)))
    assert res.ok


# ------------------------------------------------------------ contracts.py


def test_check_qr_ok_fills_slip_data():
    payload = build_slip_payload(TRANS_REF, bank_code="014")
    layer, data = check_qr(to_bytes(qr_image(payload)))
    assert data.qr_payload == payload  # ส่งต่อให้ L6 (API ตรวจสลิป)
    assert layer.layer == "L2_qr"
    assert layer.passed and layer.risk == 0
    assert data.trans_ref == TRANS_REF
    assert data.bank == "SCB"


def test_check_qr_unknown_bank_keeps_code():
    _, data = check_qr(to_bytes(qr_image(build_slip_payload(TRANS_REF, bank_code="999"))))
    assert data.bank == "999"


@pytest.mark.parametrize(
    "image",
    [
        pytest.param(lambda: to_bytes(np.full((300, 300, 3), 255, np.uint8)), id="no_qr"),
        pytest.param(lambda: to_bytes(qr_image("https://example.com")), id="not_slip"),
        pytest.param(
            lambda: to_bytes(qr_image(build_slip_payload(TRANS_REF).replace(TRANS_REF, "X" * len(TRANS_REF)))),
            id="bad_checksum",
        ),
        pytest.param(lambda: b"garbage", id="invalid_image"),
    ],
)
def test_failed_qr_never_passes_decide(image):
    layer, data = check_qr(image())
    assert not layer.passed and layer.reason
    assert data.trans_ref is None
    # ต่อให้ L6 ยืนยันผ่าน ถ้า QR มีปัญหา ผลรวมต้องไม่ใช่ ✅
    l6 = LayerResult(layer="L6_transaction", passed=True)
    assert decide([layer, l6]).verdict is not Verdict.PASSED
