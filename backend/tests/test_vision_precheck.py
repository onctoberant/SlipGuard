"""เทสต์ L1 precheck ใช้รูปที่สร้างในโค้ด ไม่ต้องใช้สลิปจริง"""

import cv2
import numpy as np
import pytest

from app.vision.precheck import BLUR_THRESHOLD, MAX_RISK, blur_score, precheck


def make_slip(width: int = 700, height: int = 1200) -> np.ndarray:
    """รูปคล้ายสลิป: พื้นขาว มีตัวหนังสือดำหลายบรรทัด (ขอบคม)"""
    img = np.full((height, width, 3), 255, dtype=np.uint8)
    for i, y in enumerate(range(80, height - 40, 60)):
        cv2.putText(img, f"Transfer 1,{i:03d}.00 THB", (40, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
    return img


def to_png(img: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_sharp_slip_passes():
    result = precheck(to_png(make_slip()))
    assert result.layer == "L1_precheck"
    assert result.passed
    assert result.risk == 0


def test_accepts_ndarray_too():
    assert precheck(make_slip()).passed


@pytest.mark.parametrize("data", [b"", b"not an image at all", bytes(range(256)) * 10])
def test_broken_file_fails(data):
    result = precheck(data)
    assert not result.passed
    assert "เปิดรูปไม่ได้" in result.reason


def test_truncated_png_fails():
    png = to_png(make_slip())
    assert not precheck(png[:100]).passed


def test_too_small_fails():
    result = precheck(to_png(make_slip(50, 50)))
    assert not result.passed
    assert "เล็กเกินไป" in result.reason


def test_landscape_fails():
    result = precheck(to_png(make_slip(1200, 700)))
    assert not result.passed
    assert "แนวนอน" in result.reason


def test_blurred_slip_fails():
    sharp = make_slip()
    blurred = cv2.GaussianBlur(sharp, (31, 31), 0)
    assert blur_score(blurred) < BLUR_THRESHOLD < blur_score(sharp)

    result = precheck(to_png(blurred))
    assert not result.passed
    assert "เบลอ" in result.reason


@pytest.mark.parametrize(
    "data",
    [
        b"garbage",
        to_png(make_slip(50, 50)),
        to_png(make_slip(1200, 700)),
        to_png(cv2.GaussianBlur(make_slip(), (31, 31), 0)),
    ],
)
def test_l1_never_decides_fake_alone(data):
    """L1 ให้ risk ได้แค่ ⚠️ ห้ามถึงระดับ ❌"""
    assert precheck(data).risk <= MAX_RISK == 40
