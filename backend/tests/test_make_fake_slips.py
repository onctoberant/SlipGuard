"""เทสต์ script สร้างสลิปปลอม (แพรว) — ใช้รูปสลิปจำลองที่สร้างในเทสต์ ไม่ใช้สลิปจริง"""
import csv
import importlib.util
import random
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "make_fake_slips.py"
spec = importlib.util.spec_from_file_location("make_fake_slips", SCRIPT)
mfs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mfs)


def crc16(text: str) -> str:
    """CRC-16/CCITT-FALSE แบบเดียวกับ QR สลิป"""
    crc = 0xFFFF
    for byte in text.encode():
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return f"{crc:04X}"


def slip_payload(ref: str = "2025111812345678901") -> str:
    """ข้อความ QR สลิปที่ CRC ถูกต้อง"""
    inner = mfs.build_tlv([("00", "000001"), ("01", "004"), ("02", ref)])
    body = mfs.build_tlv([("00", inner), ("51", "TH")]) + "9104"
    return body + crc16(body)


def fake_slip(ref: str = "2025111812345678901") -> np.ndarray:
    """สลิปจำลอง: พื้นขาว ข้อความหลายบรรทัด ยอดเงินตัวใหญ่ และ QR"""
    img = np.full((1000, 600, 3), 255, np.uint8)
    for i, text in enumerate(["KBANK TRANSFER", "FROM NAME A", "TO SHOP B", "REF 123456"]):
        cv2.putText(img, text, (40, 120 + i * 70), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (40, 40, 40), 3)
    cv2.putText(img, "1,250.00", (40, 470), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (20, 20, 20), 4)
    qr = mfs.render_qr(slip_payload(ref))
    qr = cv2.resize(qr, (qr.shape[1] * 8, qr.shape[0] * 8), interpolation=cv2.INTER_NEAREST)
    y, x = 600, 200
    img[y:y + qr.shape[0], x:x + qr.shape[1]] = cv2.cvtColor(qr, cv2.COLOR_GRAY2BGR)
    return img


def test_tamper_qr_changes_ref_but_keeps_old_crc():
    payload = slip_payload()
    new, old_ref, new_ref = mfs.tamper_qr_payload(payload, random.Random(1))
    assert old_ref != new_ref and len(old_ref) == len(new_ref)
    assert len(new) == len(payload)
    assert new[-8:] == payload[-8:]           # "9104" + CRC เดิม
    assert crc16(new[:-4]) != new[-4:]         # CRC ไม่ตรงแล้ว → L2 ต้องได้ bad_checksum


def test_tamper_qr_rejects_non_slip_qr():
    with pytest.raises(mfs.FakeSkip):
        mfs.tamper_qr_payload("https://example.com", random.Random(1))


def test_edit_qr_draws_readable_new_qr():
    img = fake_slip()
    out, detail = mfs.make_edit_qr(img, {}, {}, random.Random(3))
    text, _ = mfs.find_qr(out)
    assert text != slip_payload()
    assert text[-4:] == slip_payload()[-4:]    # CRC เดิมติดมา
    assert "CRC" in detail


def test_copy_move_changes_pixels_same_size():
    img = fake_slip()
    out, _ = mfs.make_copy_move(img, {}, {}, random.Random(5))
    assert out.shape == img.shape
    assert (out != img).any()


def test_splice_uses_donor_from_same_split_only(tmp_path):
    cv2.imwrite(str(tmp_path / "a.png"), fake_slip())
    cv2.imwrite(str(tmp_path / "b.png"), fake_slip())
    cv2.imwrite(str(tmp_path / "c.png"), fake_slip())
    rows = [{"file": "a.png", "split": "train"},
            {"file": "b.png", "split": "train"},
            {"file": "c.png", "split": "val"}]
    ctx = {"real_rows": rows, "index": mfs.build_image_index(tmp_path)}
    for seed in range(10):
        _, detail = mfs.make_splice(fake_slip(), rows[0], ctx, random.Random(seed))
        assert "b.png" in detail                # ได้แค่ใบ train อีกใบ ไม่เคยได้ c.png (val)
    with pytest.raises(mfs.FakeSkip):           # val มีใบเดียว → ไม่มี donor
        mfs.make_splice(fake_slip(), rows[2], ctx, random.Random(0))


def test_type_order_rotates_so_types_are_balanced():
    first_two = [tuple(mfs.type_order(i)[:2]) for i in range(4)]
    counts = {t: sum(t in pair for pair in first_two) for t in mfs.FAKE_TYPES}
    assert set(counts.values()) == {2}


def test_fake_label_keeps_split_and_source():
    row = {"file": "s1.jpg", "bank": "KBANK", "trans_ref": "R1", "amount": "1250.00",
           "datetime": "2026-11-18 14:32", "split": "val", "is_fake": "0",
           "fake_type": "", "source_file": ""}
    label = mfs.fake_label(row, mfs.fake_name("s1.jpg", "splice"), "splice")
    assert label["file"] == "s1__splice.jpg"
    assert label["split"] == "val" and label["source_file"] == "s1.jpg"
    assert label["is_fake"] == "1" and label["amount"] == "1250.00"


def test_main_end_to_end_without_tesseract(tmp_path):
    images = tmp_path / "images"
    # รูปกระจายอยู่หลายโฟลเดอร์ย่อย แบบ drive ของชิชา (labels มีแค่ชื่อไฟล์)
    for sub, name in (("Lock-train/Real", "s1.png"), ("Lock-train/Real", "s2.png"),
                      ("split/Real", "s3.png"), ("split/Real", "s4.png")):
        (images / sub).mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(images / sub / name), fake_slip())
    labels = tmp_path / "labels.csv"
    with labels.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=mfs.LABEL_COLUMNS)
        w.writeheader()
        for name in ("s1.png", "s2.png", "s3.png", "s4.png"):
            w.writerow({"file": name, "bank": "KBANK", "trans_ref": "R", "amount": "1250.00",
                        "datetime": "2026-11-18 14:32", "split": "train", "is_fake": "0",
                        "fake_type": "", "source_file": ""})
        w.writerow({"file": "hand.png", "bank": "KBANK", "trans_ref": "R", "amount": "1250.00",
                    "datetime": "2026-11-18 14:32", "split": "train", "is_fake": "1",
                    "fake_type": "template", "source_file": ""})
    out = images / "FakeGen"          # output อยู่ใต้โฟลเดอร์ข้อมูลได้ ไม่ถูกนับเป็นรูปจริง
    # ocr-lang ภาษาที่ไม่มีจริง → edit_amount ข้าม แล้วไปทำแบบถัดไปแทน ยังได้ 2 แบบต่อใบ
    assert mfs.main(["--labels", str(labels), "--images", str(images), "--out", str(out),
                     "--ocr-lang", "nosuchlang"]) == 0
    with (out / "fake_labels.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 8                                  # 4 ใบ x 2 แบบ (ไม่นับ hand.png)
    assert all((out / r["file"]).exists() for r in rows)
    assert {r["source_file"] for r in rows} == {"s1.png", "s2.png", "s3.png", "s4.png"}


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="ต้องมี tesseract (รันใน docker)")
def test_edit_amount_rewrites_amount():
    img = fake_slip()
    out, detail = mfs.make_edit_amount(img, {"amount": "1250.00"}, {"ocr_lang": "eng"},
                                       random.Random(2))
    assert detail.startswith("amount 1,250.00 -> ")
    assert (out != img).any()
    text, _ = mfs.find_qr(out)
    assert text == slip_payload()                          # QR ไม่ถูกแตะ


def test_image_index_finds_subfolders_and_rejects_duplicates(tmp_path):
    (tmp_path / "A" / "Real").mkdir(parents=True)
    (tmp_path / "B" / "Real").mkdir(parents=True)
    cv2.imwrite(str(tmp_path / "A" / "Real" / "x.JPG"), fake_slip())
    cv2.imwrite(str(tmp_path / "B" / "Real" / "y.png"), fake_slip())
    index = mfs.build_image_index(tmp_path)
    assert set(index) == {"x.JPG", "y.png"}
    cv2.imwrite(str(tmp_path / "B" / "Real" / "x.JPG"), fake_slip())
    with pytest.raises(SystemExit):
        mfs.build_image_index(tmp_path)
