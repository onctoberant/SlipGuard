"""เทสต์ scripts/precheck_report.py ด้วยรูปที่สร้างในโค้ด"""

import sys
from argparse import Namespace
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import precheck_report as pr  # noqa: E402
from test_vision_precheck import make_slip  # noqa: E402


def test_report_counts_and_reasons(tmp_path):
    cv2.imwrite(str(tmp_path / "real_01.png"), make_slip())
    cv2.imwrite(str(tmp_path / "real_02.png"), cv2.GaussianBlur(make_slip(), (31, 31), 0))
    cv2.imwrite(str(tmp_path / "real_03.png"), make_slip(1200, 700))
    (tmp_path / "real_04.png").write_bytes(b"broken")

    args = Namespace(images=tmp_path, labels=None, split=None, glob="real_*", only=None)
    rows = [pr.measure(p) for p in pr.pick_files(args)]
    by_file = {r["file"]: r for r in rows}

    assert by_file["real_01.png"]["passed"]
    assert by_file["real_02.png"]["check"] == "4 เบลอ"
    assert by_file["real_03.png"]["check"] == "3 แนวนอน"
    assert by_file["real_04.png"]["check"] == "1 เปิดรูปไม่ได้"

    md = pr.to_markdown(rows)
    assert "โดน ⚠️ **3** ใบ" in md
    assert "| 4 เบลอ | 1 |" in md
