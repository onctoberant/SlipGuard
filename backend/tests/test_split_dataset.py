"""เทสต์ scripts/split_dataset.py ด้วยข้อมูลสมมติ (ไม่มีข้อมูลจริง)"""

import csv
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import split_dataset as sd  # noqa: E402

HEADER = sd.HEADER


def write(path: Path, rows: list[list[str]]) -> Path:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)
    return path


def read(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@pytest.mark.parametrize("raw, expected", [
    ("22 พ.ค. 69 00:50", datetime(2026, 5, 22, 0, 50)),
    ("5 พ.ค. 69 14:35", datetime(2026, 5, 5, 14, 35)),
    ("05 ก.ย. 2569 19:20", datetime(2026, 9, 5, 19, 20)),
    ("2026-11-10 07:54", datetime(2026, 11, 10, 7, 54)),
])
def test_parse_when(raw, expected):
    assert sd.parse_when(raw) == expected


def test_parse_when_rejects_garbage():
    with pytest.raises(ValueError):
        sd.parse_when("22 XYZ 69 00:50")


@pytest.fixture
def files(tmp_path):
    locked = write(tmp_path / "locked.csv", [
        ["r1.jpg", "KBANK", "EXREF001", "100.00", "22 พ.ค. 69 00:50", "", "0", "", ""],
        ["f1.jpg", "KBANK", "EXREF001", "900.00", "22 พ.ค. 69 00:50", "", "1", "edit_amount", "r1.jpg"],
    ])
    new_rows = []
    for i in range(40):
        bank = ("BBL", "SCB")[i % 2]
        ref = f"EXNEW{i // 2 if bank == 'SCB' else i:04d}{bank}"  # SCB: รูปซ้ำเป็นคู่
        new_rows.append([f"n{i}.jpg", bank, ref, "50.00", "2026-11-01 10:00", "", "0", "", ""])
    new = write(tmp_path / "new.csv", new_rows)
    return locked, new, tmp_path / "out"


def test_split_rules(files):
    locked, new, out = files
    sd.run([locked], [], [new], out)
    rows = {r["file"]: r for r in read(out / "labels_all.csv")}

    # ชุด locked อยู่ train ทั้งหมด และวันที่ถูกแปลงเป็น ค.ศ.
    assert rows["r1.jpg"]["split"] == rows["f1.jpg"]["split"] == "train"
    assert rows["r1.jpg"]["datetime"] == "2026-05-22 00:50"

    # ทุกแถวมี split และรูปที่เลขอ้างอิงเดียวกันอยู่ split เดียวกัน
    assert all(r["split"] in sd.SPLITS for r in rows.values())
    by_ref = {}
    for r in rows.values():
        by_ref.setdefault((r["bank"], r["trans_ref"]), set()).add(r["split"])
    assert all(len(s) == 1 for s in by_ref.values())

    # ล็อตใหม่ได้ครบ 3 split
    assert {r["split"] for r in rows.values() if r["file"].startswith("n")} == set(sd.SPLITS)

    praew = read(out / "real_split_for_praew.csv")
    assert list(praew[0]) == ["file", "bank", "split"]
    assert "f1.jpg" not in {r["file"] for r in praew}


def test_same_seed_same_result(files, tmp_path):
    locked, new, out = files
    sd.run([locked], [], [new], out)
    sd.run([locked], [], [new], tmp_path / "out2")
    assert (out / "labels_all.csv").read_bytes() == (tmp_path / "out2" / "labels_all.csv").read_bytes()


def test_new_slip_duplicating_locked_slip_is_rejected(tmp_path, files):
    locked, _, out = files
    new = write(tmp_path / "leak.csv", [["n1.jpg", "KBANK", "EXREF001", "100.00", "2026-05-22 00:50", "", "0", "", ""]])
    with pytest.raises(SystemExit):
        sd.run([locked], [], [new], out)
    assert not (out / "labels_all.csv").exists()


@pytest.mark.parametrize("bad", [
    ["x.jpg", "NOBANK", "EXREF9", "1.00", "2026-01-01 00:00", "", "0", "", ""],
    ["x.jpg", "KBANK", "EXREF9", "abc", "2026-01-01 00:00", "", "0", "", ""],
    ["x.jpg", "KBANK", "EXREF9", "1.00", "yesterday", "", "0", "", ""],
    ["x.jpg", "KBANK", "EXREF9", "1.00", "2026-01-01 00:00", "", "1", "", ""],
    ["x.jpg", "KBANK", "EXREF9", "1.00", "2026-01-01 00:00", "", "1", "edit_qr", "missing.jpg"],
])
def test_bad_rows_stop_before_writing(tmp_path, bad):
    path = write(tmp_path / "bad.csv", [bad])
    with pytest.raises(SystemExit):
        sd.run([path], [], [], tmp_path / "out")


def test_keep_mode_preserves_existing_splits(files, tmp_path):
    locked, new, out = files
    sd.run([locked], [], [new], out)
    first = {r["file"]: r["split"] for r in read(out / "labels_all.csv")}

    more = write(tmp_path / "more.csv", [["m1.jpg", "BBL", "EXMORE1", "10.00", "2026-11-02 10:00", "", "0", "", ""]])
    sd.run([], [out / "labels_all.csv"], [more], tmp_path / "out3")
    second = {r["file"]: r["split"] for r in read(tmp_path / "out3" / "labels_all.csv")}
    assert all(second[f] == s for f, s in first.items())
    assert second["m1.jpg"] in sd.SPLITS
