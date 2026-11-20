"""EasySlip ส่งบัญชีผู้รับมายาว 15 ตัว (เช่น XXXXXXXXXXX1501) แต่บัญชีร้าน 10 หลัก → ต้องเทียบเลขท้ายได้"""

from app.verify.receiver import masked_matches


def test_long_mask_matches_last_digits():
    assert masked_matches("XXXXXXXXXXX1501", "1234561501") is True


def test_long_mask_different_last_digits():
    assert masked_matches("XXXXXXXXXXX1501", "1234569999") is False


def test_long_mask_with_digits_in_extra_part_cannot_compare():
    assert masked_matches("12345XXXXXX1501", "1234561501") is None