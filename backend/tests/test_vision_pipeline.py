"""เทสต์ pipeline L1 → L2 → L3 ด้วยสลิปจำลอง"""

from datetime import datetime
from decimal import Decimal

import cv2
import numpy as np
import pytest

from app.core.contracts import LayerResult, SlipData, Verdict
from app.verify.scoring import decide
from app.vision import pipeline
from app.vision.pipeline import check_image, merge_slip_data, run_pipeline
from app.vision.qr import build_slip_payload
from slip_fixtures import KBANK_LINES, render_slip, tesseract_thai_ready, to_jpeg

REF = "016322143215BTF04711"
needs_tesseract = pytest.mark.skipif(not tesseract_thai_ready(), reason="ไม่มี tesseract ภาษาไทย (รันใน docker)")


def layer_names(layers):
    return [layer.layer for layer in layers]


# ------------------------------------------------------------ ไม่ต้องมี tesseract


@pytest.mark.parametrize("data", [b"", b"not an image"])
def test_unopenable_image_returns_only_l1(data):
    slip, layers = run_pipeline(data)
    assert layer_names(layers) == ["L1_precheck"]
    assert not layers[0].passed
    assert slip == SlipData()


def test_merge_prefers_qr_bank_and_takes_amount_from_ocr():
    from_qr = SlipData(trans_ref="R1", bank="KBANK", qr_payload="0041...")
    from_ocr = SlipData(bank="SCB", amount=Decimal("99.00"), transferred_at=datetime(2026, 11, 19, 9, 0))
    slip = merge_slip_data(from_qr, from_ocr)
    assert slip.trans_ref == "R1" and slip.qr_payload == "0041..."
    assert slip.bank == "KBANK"                      # QR ชนะ
    assert slip.amount == Decimal("99.00")
    assert slip.transferred_at == datetime(2026, 11, 19, 9, 0)


def test_merge_falls_back_to_ocr_bank_when_no_qr():
    assert merge_slip_data(SlipData(), SlipData(bank="SCB")).bank == "SCB"


# ------------------------------------------------------------ รันจริง (ต้องมี tesseract)


@needs_tesseract
def test_good_slip_passes_all_three_layers(monkeypatch):
    # เทสต์นี้ดูแค่ L1–L3 จึงปิด L5 ไว้: พอ tamper.py ของชิชา (#20) เข้า main
    # pipeline จะต่อ L5 ท้ายรายการเอง ลำดับชั้นกับ "ผ่านทุกชั้น" จะขึ้นกับค่า ELA ของรูปจำลอง
    monkeypatch.setattr(pipeline, "check_tamper", None)
    payload = build_slip_payload(REF, bank_code="004")
    slip, layers = run_pipeline(to_jpeg(render_slip(KBANK_LINES, qr_text=payload)))
    assert layer_names(layers) == ["L1_precheck", "L2_qr", "L3_ocr"]
    assert all(layer.passed for layer in layers), [layer.reason for layer in layers]
    assert slip.trans_ref == REF and slip.qr_payload == payload
    assert slip.bank == "KBANK"
    assert slip.amount == Decimal("1250.00")
    assert slip.transferred_at == datetime(2026, 11, 18, 14, 32)
    # ทุกชั้นผ่าน แต่ยังไม่มี L6 ยืนยันกับธนาคาร → ⚠️ ไม่ใช่ ✅
    assert decide(layers).verdict is Verdict.SUSPICIOUS


@needs_tesseract
def test_slip_without_qr_still_reads_amount():
    slip, layers = run_pipeline(to_jpeg(render_slip(KBANK_LINES)))
    by_name = {layer.layer: layer for layer in layers}
    assert not by_name["L2_qr"].passed
    assert by_name["L3_ocr"].passed
    assert slip.trans_ref is None and slip.amount == Decimal("1250.00")
    assert slip.bank == "KBANK"                      # ได้จาก OCR แทน


@needs_tesseract
def test_landscape_fails_l1_but_l2_l3_still_run():
    payload = build_slip_payload(REF, bank_code="004")
    landscape = cv2.rotate(render_slip(KBANK_LINES, qr_text=payload), cv2.ROTATE_90_CLOCKWISE)
    slip, layers = run_pipeline(to_jpeg(landscape))
    by_name = {layer.layer: layer for layer in layers}
    assert not by_name["L1_precheck"].passed
    assert by_name["L2_qr"].passed and slip.trans_ref == REF   # QR อ่านได้แม้รูปหมุน
    assert decide(layers).verdict is Verdict.SUSPICIOUS        # ไม่ใช่ ❌


@needs_tesseract
def test_tampered_qr_never_passes_even_with_l6():
    payload = build_slip_payload(REF, bank_code="004").replace(REF, REF[:-1] + "9")
    _, layers = run_pipeline(to_jpeg(render_slip(KBANK_LINES, qr_text=payload)))
    l6 = LayerResult(layer="L6_transaction", passed=True)
    assert decide([*layers, l6]).verdict is not Verdict.PASSED


def test_accepts_ndarray():
    _, layers = run_pipeline(np.zeros((10, 10, 3), np.uint8))
    assert layers[0].layer == "L1_precheck"


def test_old_name_check_image_still_works():
    # check_image (ชื่อเดิม คืน layers ก่อน) ยังใช้ได้ ให้โค้ดเก่าไม่พัง
    layers, slip = check_image(b"")
    assert layer_names(layers) == ["L1_precheck"] and slip == SlipData()


# ------------------------------------------------------------ ช่องเสียบ L5 ของชิชา


def test_l5_is_added_when_tamper_exists(monkeypatch):
    seen = []

    def fake_tamper(image):
        seen.append(type(image))
        return LayerResult(layer="L5_tamper", passed=True)

    monkeypatch.setattr(pipeline, "check_tamper", fake_tamper)
    _, layers = run_pipeline(to_jpeg(np.full((800, 600, 3), 255, np.uint8)))
    assert layer_names(layers)[-1] == "L5_tamper"
    assert seen == [bytes]  # L5 ได้ไฟล์ต้นฉบับ (ELA ต้องใช้ JPEG เดิม)


def test_l5_error_becomes_warning_not_crash(monkeypatch):
    def broken_tamper(image):
        raise RuntimeError("model file missing")

    monkeypatch.setattr(pipeline, "check_tamper", broken_tamper)
    _, layers = run_pipeline(to_jpeg(np.full((800, 600, 3), 255, np.uint8)))
    l5 = layers[-1]
    assert (l5.layer, l5.passed, l5.risk) == ("L5_tamper", False, 30)


def test_without_tamper_module_there_is_no_l5(monkeypatch):
    monkeypatch.setattr(pipeline, "check_tamper", None)
    _, layers = run_pipeline(to_jpeg(np.full((800, 600, 3), 255, np.uint8)))
    assert "L5_tamper" not in layer_names(layers)
