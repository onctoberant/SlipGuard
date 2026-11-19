"""เทสต์ L5 tamper ใช้รูปที่สร้างในโค้ด ไม่ต้องใช้สลิปจริง

สถานการณ์จำลอง "สลิปถูกแก้ยอด" แบบคลาสสิกของ ELA:
    สลิปจริงถูกบีบอัด JPEG (quality 70 คล้ายรูปที่ผ่าน LINE) → คนปลอมเปิดมาลบยอดเดิมแล้วพิมพ์ยอดใหม่
    → ตัวหนังสือใหม่ยังไม่เคยถูกบีบอัด ระดับ ELA จึงต่างจากส่วนอื่นของรูป
"""

import json

import cv2
import numpy as np
import pytest

from app.vision import tamper
from app.vision.tamper import ELA_THRESHOLD, MAX_RISK, check_tamper, ela_image, ela_score
from test_vision_precheck import make_slip

TEST_THRESHOLD = 6.0  # ค่าสำหรับเทสต์เท่านั้น (ค่าจริงต้องจูนกับสลิปจริงบน train/val)


def jpeg(img: np.ndarray, quality: int) -> np.ndarray:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def to_png(img: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


@pytest.fixture
def original() -> np.ndarray:
    return jpeg(make_slip(720, 1280), 70)


@pytest.fixture
def edited(original) -> np.ndarray:
    img = original.copy()
    cv2.rectangle(img, (300, 560), (700, 620), (255, 255, 255), -1)        # ลบยอดเดิม
    cv2.putText(img, "9,999.00 THB", (310, 605), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2)  # พิมพ์ยอดใหม่
    return img


# ---------------------------------------------------------------- ela_image / ela_score


def test_ela_image_shape(original):
    out = ela_image(original)
    assert out.shape == original.shape and out.dtype == np.uint8
    assert ela_image(cv2.cvtColor(original, cv2.COLOR_BGR2GRAY)).shape == original.shape


def test_edited_region_scores_higher(original, edited):
    assert ela_score(edited) > ela_score(original) + 3


def test_ela_score_accepts_bytes(edited):
    assert ela_score(to_png(edited)) == pytest.approx(ela_score(edited))


@pytest.mark.parametrize("data", [b"", b"not an image"])
def test_ela_score_none_when_unreadable(data):
    assert ela_score(data) is None


def test_ela_score_none_when_no_content():
    assert ela_score(np.full((1280, 720, 3), 255, np.uint8)) is None


# ---------------------------------------------------------------- check_tamper (ELA baseline)


def test_original_passes(original):
    result = check_tamper(original)
    assert result.layer == "L5_tamper"
    assert result.passed and result.risk == 0


def test_edited_flagged_as_suspicious(edited):
    result = check_tamper(to_png(edited), threshold=TEST_THRESHOLD)
    assert not result.passed
    assert result.risk == MAX_RISK
    assert "ตัดต่อ" in result.reason


def test_default_threshold_is_conservative(original, edited):
    """ค่าเริ่มต้นตั้งสูงไว้จนกว่าจะจูนกับสลิปจริง → สลิปจริงจำลองต้องไม่โดนเตือน"""
    assert ELA_THRESHOLD > ela_score(original)


@pytest.mark.parametrize("data", [b"", b"garbage"])
def test_unreadable_image_is_skipped_not_flagged(data):
    result = check_tamper(data)
    assert not result.passed and result.risk == 0
    assert "ข้าม" in result.reason


# ---------------------------------------------------------------- check_tamper (model)


class FakeModel:
    """แทน OnnxTamperModel ในเทสต์ (มีแค่ predict + threshold เหมือนของจริง)"""

    def __init__(self, prob: float, threshold: float = 0.5):
        self.prob, self.threshold = prob, threshold

    def predict(self, img):
        return self.prob


def test_model_decides_when_given(original):
    assert not check_tamper(original, model=FakeModel(0.9)).passed
    assert check_tamper(original, model=FakeModel(0.1)).passed


@pytest.mark.parametrize("model", [None, FakeModel(0.999), FakeModel(1.0, threshold=0.0)])
def test_l5_never_exceeds_max_risk(edited, model):
    """กฎทีม: L5 ยังไม่ผ่านเป้า FP ≤ 3% บน val → risk สูงสุด 40 (⚠️) ห้ามถึง ❌"""
    assert check_tamper(edited, model=model, threshold=0.0).risk <= MAX_RISK == 40


def test_default_model_none_without_env(monkeypatch):
    monkeypatch.delenv("TAMPER_MODEL_PATH", raising=False)
    tamper.default_model.cache_clear()
    assert tamper.default_model() is None


def test_onnx_model_roundtrip(tmp_path, original):
    """สร้าง .onnx เล็กๆ (logit = ค่าเฉลี่ย input) พร้อม metadata แบบที่ ml/l5/export_onnx.py ใส่ แล้วโหลดผ่าน OnnxTamperModel"""
    onnx = pytest.importorskip("onnx")
    pytest.importorskip("onnxruntime")
    from onnx import TensorProto, helper

    graph = helper.make_graph(
        [helper.make_node("ReduceMean", ["image"], ["logit"], keepdims=0)],
        "tiny",
        [helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 3, 64, 32])],
        [helper.make_tensor_value_info("logit", TensorProto.FLOAT, [])],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    for k, v in {"input_mode": "ela", "input_size": json.dumps([64, 32]), "threshold": "0.5",
                 "mean": "[0, 0, 0]", "std": "[1, 1, 1]"}.items():
        model.metadata_props.add(key=k, value=v)
    path = tmp_path / "tiny.onnx"
    onnx.save(model, path)

    m = tamper.OnnxTamperModel(path)
    assert (m.input_mode, m.height, m.width, m.threshold) == ("ela", 64, 32, 0.5)
    prob = m.predict(original)
    assert 0.0 <= prob <= 1.0
    assert check_tamper(original, model=m).risk <= MAX_RISK
