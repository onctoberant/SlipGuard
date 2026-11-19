"""เทสต์สคริปต์สร้างชุดสลิปจำลอง scripts/make_sample_dataset.py"""

import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import make_sample_dataset  # noqa: E402
from app.vision.qr import QRStatus, read_slip_qr  # noqa: E402
from slip_fixtures import thai_font_path  # noqa: E402

pytestmark = pytest.mark.skipif(thai_font_path() is None, reason="ไม่มีฟอนต์ไทย (รันใน docker)")


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    out = tmp_path_factory.mktemp("sample")
    make_sample_dataset.main(["--out", str(out), "--per-bank", "3", "--seed", "7"])
    with open(out / "labels.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return out, rows


def test_every_label_has_an_image(dataset):
    out, rows = dataset
    assert len(rows) == 6 * (3 + 2)  # 6 ธนาคาร × (จริง 3 + ปลอม 2 จากใบที่ 3)
    for r in rows:
        assert (out / "images" / r["file"]).is_file()


def test_fakes_share_split_with_source(dataset):
    _, rows = dataset
    by_file = {r["file"]: r for r in rows}
    fakes = [r for r in rows if r["is_fake"] == "1"]
    assert {r["fake_type"] for r in fakes} == {"qr_edit", "amount_edit"}
    for r in fakes:
        assert r["split"] == by_file[r["source_file"]]["split"]  # กัน leakage


def test_qr_edit_is_caught_and_amount_edit_is_not(dataset):
    out, rows = dataset
    for r in rows:
        if r["fake_type"] == "qr_edit":
            assert read_slip_qr((out / "images" / r["file"]).read_bytes()).status is QRStatus.BAD_CHECKSUM
        if r["fake_type"] == "amount_edit":
            # แก้แค่ยอดบนรูป QR ยังถูกต้อง → L2 ผ่าน (ต้องให้ L5/L6 จับ)
            assert read_slip_qr((out / "images" / r["file"]).read_bytes()).ok


def test_same_seed_same_labels(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    make_sample_dataset.main(["--out", str(a), "--per-bank", "2", "--seed", "1"])
    make_sample_dataset.main(["--out", str(b), "--per-bank", "2", "--seed", "1"])
    assert (a / "labels.csv").read_text(encoding="utf-8") == (b / "labels.csv").read_text(encoding="utf-8")
