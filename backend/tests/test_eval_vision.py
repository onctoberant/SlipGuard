"""เทสต์สคริปต์วัดผล scripts/eval_vision.py ด้วยชุดสลิปจำลองเล็กๆ"""

import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import eval_vision  # noqa: E402
from app.vision.qr import build_slip_payload  # noqa: E402
from slip_fixtures import KBANK_LINES, render_slip, tesseract_thai_ready, to_jpeg  # noqa: E402

REF_K = "016322143215BTF04711"
REF_S = "2026111809151234ABCDEF"
SCB_LINES = ["โอนเงินสำเร็จ", "18 พ.ย. 2569 - 09:15", "จาก นาย ก", "ธ.ไทยพาณิชย์", "ไปยัง นาง ข",
             "ธ.กรุงเทพ", "จำนวนเงิน", "500.00 บาท"]
HEADER = ["file", "bank", "trans_ref", "amount", "datetime", "split", "is_fake", "fake_type", "source_file"]


def write_labels(path: Path, rows: list[list[str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([HEADER, *rows])


# ------------------------------------------------------------ ไม่ต้องมี tesseract


def test_wilson_interval():
    lo, hi = eval_vision.wilson(8, 10)
    assert 0.49 < lo < 0.50 and 0.94 < hi < 0.95
    assert eval_vision.wilson(0, 0) == (0.0, 0.0)
    assert eval_vision.fmt_rate(0, 0) == "–"


def test_test_split_requires_final(tmp_path):
    write_labels(tmp_path / "labels.csv", [])
    with pytest.raises(SystemExit) as e:
        eval_vision.main(["--labels", str(tmp_path / "labels.csv"), "--images", str(tmp_path), "--split", "test"])
    assert e.value.code == 2  # argparse error


def test_missing_column(tmp_path):
    (tmp_path / "labels.csv").write_text("file,bank\nx.jpg,KBANK\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="ขาดคอลัมน์"):
        eval_vision.load_labels(tmp_path / "labels.csv")


def test_bad_amount_reports_line(tmp_path):
    write_labels(tmp_path / "labels.csv", [["a.jpg", "KBANK", "", "หนึ่งร้อย", "", "val", "0", "", ""]])
    with pytest.raises(SystemExit, match="บรรทัด 2"):
        eval_vision.load_labels(tmp_path / "labels.csv")


def test_find_image_in_subfolders(tmp_path):
    """ชุดข้อมูลจริงใน drive: labels มีแค่ชื่อไฟล์ แต่รูปอยู่ใน Real/ Fake/ (หรือลึกกว่านั้น)"""
    for p in ["top.jpg", "Real/a.jpg", "Fake/val/b.png", "Real/dup.jpg", "Fake/dup.jpg"]:
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / p).write_bytes(b"x")
    index = eval_vision.build_image_index(tmp_path)
    assert eval_vision.find_image(tmp_path, "top.jpg", index) == (tmp_path / "top.jpg", "")
    assert eval_vision.find_image(tmp_path, "a.jpg", index) == (tmp_path / "Real" / "a.jpg", "")
    assert eval_vision.find_image(tmp_path, "b.png", index) == (tmp_path / "Fake" / "val" / "b.png", "")
    assert eval_vision.find_image(tmp_path, "Real/dup.jpg", index) == (tmp_path / "Real" / "dup.jpg", "")
    path, error = eval_vision.find_image(tmp_path, "dup.jpg", index)
    assert path is None and "ซ้ำ" in error                 # ชื่อซ้ำ 2 โฟลเดอร์ → ไม่เดา
    assert eval_vision.find_image(tmp_path, "gone.jpg", index) == (None, "ไม่พบไฟล์")


def test_missing_image_is_reported_not_crash(tmp_path):
    label = eval_vision.Label(file="gone.jpg", bank="KBANK", trans_ref="", amount=None, when=None,
                              split="val", is_fake=False)
    row = eval_vision.evaluate_one(label, tmp_path, eval_vision.build_image_index(tmp_path))
    assert row.error == "ไม่พบไฟล์" and row.checks == {}


# ------------------------------------------------------------ รันจริงบนชุดจำลอง


@pytest.mark.skipif(not tesseract_thai_ready(), reason="ไม่มี tesseract ภาษาไทย (รันใน docker)")
def test_end_to_end_on_synthetic_set(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    good_k = build_slip_payload(REF_K, bank_code="004")
    (images / "k1.jpg").write_bytes(to_jpeg(render_slip(KBANK_LINES, qr_text=good_k)))
    (images / "k2.jpg").write_bytes(to_jpeg(render_slip(KBANK_LINES, qr_text=good_k), quality=50))
    (images / "s1.jpg").write_bytes(to_jpeg(render_slip(SCB_LINES)))  # ไม่มี QR (เหมือนครอปออก)
    tampered = build_slip_payload(REF_K, bank_code="004").replace(REF_K, REF_K[:-1] + "9")
    (images / "k1_qr.jpg").write_bytes(to_jpeg(render_slip(KBANK_LINES, qr_text=tampered)))
    write_labels(tmp_path / "labels.csv", [
        ["k1.jpg", "KBANK", REF_K, "1250.00", "2026-11-18 14:32", "val", "0", "", ""],
        ["k2.jpg", "KBANK", REF_K, "1,250.00", "2026-11-18 14:32", "val", "0", "", ""],
        ["s1.jpg", "SCB", REF_S, "500.00", "2026-11-18 09:15", "val", "0", "", ""],
        ["k1_qr.jpg", "KBANK", REF_K, "1250.00", "2026-11-18 14:32", "val", "1", "edit_qr", "k1.jpg"],
        ["gone.jpg", "KBANK", "", "", "", "val", "0", "", ""],
        ["t1.jpg", "KBANK", "", "", "", "test", "0", "", ""],  # อยู่ test → ต้องไม่ถูกนับ
    ])
    out = tmp_path / "out"
    assert eval_vision.main(["--labels", str(tmp_path / "labels.csv"), "--images", str(images), "--out", str(out)]) == 0

    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "| KBANK | 3 | 2/2 = 100%" in summary          # 2 รูปเปิดได้ + 1 รูปหาย
    assert "| SCB | 1 | 1/1 = 100%" in summary            # L1 ผ่าน (QR ไม่มีก็ยังผ่าน L1)
    assert "L1 เช็กรูป" in summary                       # มีเวลาของ L1 ในตารางเวลา
    assert "| edit_qr | 1 |" in summary

    with open(out / "per_image.csv", encoding="utf-8-sig") as f:
        rows = {r["file"]: r for r in csv.DictReader(f)}
    assert set(rows) == {"k1.jpg", "k2.jpg", "s1.jpg", "k1_qr.jpg", "gone.jpg"}
    assert rows["k1.jpg"]["ok_qr_ref"] == "1" and rows["k1.jpg"]["ok_ocr_amount"] == "1"
    assert rows["k1.jpg"]["ok_ocr_datetime"] == "1" and rows["k1.jpg"]["ok_ocr_bank"] == "1"
    assert rows["s1.jpg"]["ok_qr_found"] == "0" and rows["s1.jpg"]["ok_ocr_amount"] == "1"
    assert rows["s1.jpg"]["ok_ocr_bank"] == "1"
    assert rows["k1_qr.jpg"]["qr_status"] == "bad_checksum"
    assert rows["k1.jpg"]["ok_l1_pass"] == "1" and float(rows["k1.jpg"]["l1_ms"]) > 0
    assert rows["gone.jpg"]["error"] == "ไม่พบไฟล์"
