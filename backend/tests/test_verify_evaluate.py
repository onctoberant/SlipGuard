"""เทสต์สคริปต์วัดผลทั้งระบบ — ใช้ข้อมูลสมมติล้วน ไม่ใช้รูปจริง"""

from datetime import datetime
from decimal import Decimal

import pytest

from app.core.contracts import LayerResult, SlipData, Verdict
from app.verify.age import BANGKOK
from app.verify.bank import BankNotFound
from app.verify.evaluate import (CONFIGS, ImageResult, LabelBankVerifier, build_image_index,
                                 build_summary, find_image, judge, load_labels, main, percentile,
                                 received_time, wilson)

HEADER = "file,bank,trans_ref,amount,datetime,split,is_fake,fake_type,source_file\n"
LABELS = HEADER + (
    "real_1.jpg,KBANK,REF001,350.00,2026-11-18 14:32,val,0,,\n"
    "fake_1.jpg,KBANK,REF001,3500.00,,val,1,edit_amount,real_1.jpg\n"
    "real_2.jpg,SCB,REF002,\"1,200.00\",2026-11-18 09:00,test,0,,\n"
)
SENT = datetime(2026, 11, 18, 14, 32, tzinfo=BANGKOK)


@pytest.fixture
def rows(tmp_path):
    path = tmp_path / "labels.csv"
    path.write_text(LABELS, encoding="utf-8-sig")
    return load_labels(path)


def test_load_labels_parses_values(rows):
    real, fake, real2 = rows
    assert real.amount == Decimal("350.00") and real.sent_at == SENT and not real.is_fake
    assert fake.is_fake and fake.fake_type == "edit_amount" and fake.sent_at is None
    assert real2.amount == Decimal("1200.00")


def test_load_labels_missing_column(tmp_path):
    path = tmp_path / "labels.csv"
    path.write_text("file,bank\nx.jpg,KBANK\n", encoding="utf-8")
    with pytest.raises(ValueError, match="trans_ref"):
        load_labels(path)


def test_label_bank_knows_only_real_slips(rows):
    bank = LabelBankVerifier(rows)
    assert bank.verify("0041...0225REF001...9104ABCD").amount == Decimal("350.00")
    with pytest.raises(BankNotFound):
        bank.verify("0041...0225OTHER...")


def test_fake_time_comes_from_source_slip(rows):
    by_file = {r.file: r for r in rows}
    assert received_time(rows[1], by_file) == datetime(2026, 11, 18, 14, 37, tzinfo=BANGKOK)


def data(amount="350.00", qr="xxREF001xx"):
    return SlipData(trans_ref="REF001", amount=Decimal(amount), qr_payload=qr)


def test_judge_edited_amount_fails_in_full(rows):
    result = judge([], data(amount="3500.00"), LabelBankVerifier(rows), SENT, "full")
    assert result.verdict == Verdict.FAILED


def test_judge_without_l6_never_passes(rows):
    result = judge([], data(), LabelBankVerifier(rows), SENT, "no_L6")
    assert result.verdict == Verdict.SUSPICIOUS


def test_judge_without_l5_ignores_tamper_layer(rows):
    tamper = [LayerResult(layer="L5_tamper", passed=False, risk=80, reason="ตัดต่อ")]
    bank = LabelBankVerifier(rows)
    assert judge(tamper, data(), bank, SENT, "full").verdict == Verdict.FAILED
    assert judge(tamper, data(), bank, SENT, "no_L5").verdict == Verdict.PASSED


def test_wilson():
    assert wilson(0, 0) is None
    low, high = wilson(10, 10)
    assert 0.70 < low < 0.75 and high == 1.0


def test_percentile():
    values = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    assert percentile(values, 50) == 50
    assert percentile(values, 95) == 100


def test_summary_lists_dangerous_fake(rows):
    bank = LabelBankVerifier(rows)
    real = ImageResult(row=rows[0], results={c: judge([], data(), bank, SENT, c) for c in CONFIGS})
    # สลิปปลอมที่ระบบปล่อยผ่าน (ยอดตรง QR เดิม ไม่มี L5) → ต้องขึ้นในหัวข้อเคสพัง
    fake = ImageResult(row=rows[1], results={c: judge([], data(), bank, SENT, c) for c in CONFIGS})
    text = build_summary([real, fake], "val", [])
    assert "สลิปปลอมที่ได้ ✅ (อันตรายที่สุด): 1 ใบ" in text
    assert "fake_1.jpg" in text


def test_test_split_requires_final(tmp_path, rows):
    path = tmp_path / "labels.csv"
    path.write_text(LABELS, encoding="utf-8-sig")
    assert main(["--labels", str(path), "--images", str(tmp_path), "--split", "test"]) == 1



def test_find_image_in_subfolder(tmp_path):
    # labels มีแค่ชื่อไฟล์ แต่รูปอยู่ใน Real/ → ต้องหาเจอ
    (tmp_path / "Real").mkdir()
    (tmp_path / "Real" / "a.jpg").write_bytes(b"x")
    index = build_image_index(tmp_path)
    assert find_image(tmp_path, "a.jpg", index) == tmp_path / "Real" / "a.jpg"
    assert find_image(tmp_path, "missing.jpg", index) == tmp_path / "missing.jpg"