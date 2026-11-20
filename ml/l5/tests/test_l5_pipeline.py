"""เทสต์ ml/l5 ด้วยชุดข้อมูลจำลอง (สร้างรูปในโค้ด ไม่ใช้สลิปจริง / ไม่แตะ Drive)

โครงจำลองเหมือน Drive ทีม: <root>/Real/*.jpg + Fake/*.jpg + Fake_gen/*.jpg, labels มีแค่ชื่อไฟล์
รันจากรากของ repo:  python -m pytest ml/l5/tests -q
(train.py / export_onnx.py ต้องมี torch จึงยังไม่มีเทสต์ end-to-end ในนี้)
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

L5 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(L5))

import common  # noqa: E402
from common import (  # noqa: E402
    find_image, item_bytes, load_items, metrics_at, pick_threshold, read_item, resave_fpr, wilson,
)

COLUMNS = ["file", "bank", "split", "is_fake", "fake_type", "source_file"]


def slip(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.full((400, 200, 3), 245, np.uint8)
    for k in range(12):
        cv2.putText(img, f"{rng.integers(1000, 99999)} THB", (10, 30 + 30 * k),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (20, 20, 20), 2)
    return img


def save_jpg(path: Path, img: np.ndarray, q: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])
    assert ok
    path.write_bytes(buf.tobytes())


def write_labels(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)


@pytest.fixture
def dataset(tmp_path: Path) -> dict:
    """สลิปจริง 4 ใบ/split ใน Real/ · ปลอมทำมือ 1 ใบ/split ใน Fake/ · ปลอมจากสคริปต์ 1 ใบ/split ใน Fake_gen/ (q92)"""
    root = tmp_path / "slipdata"
    rows = []
    n = 0
    for split in ("train", "val", "test"):
        for i in range(4):
            n += 1
            name = f"real_{split}_{i}.jpg"
            img = slip(n)
            save_jpg(root / "Real" / name, img, 80)
            rows.append(dict(file=name, bank="KBANK", split=split, is_fake=0, fake_type="", source_file=""))
        src = f"real_{split}_0.jpg"
        base = cv2.imread(str(root / "Real" / src))
        edited = base.copy()
        cv2.rectangle(edited, (10, 100), (190, 140), (245, 245, 245), -1)
        cv2.putText(edited, "99999 THB", (10, 130), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (20, 20, 20), 2)
        save_jpg(root / "Fake_gen" / f"fake_{split}_gen.jpg", edited, 92)
        save_jpg(root / "Fake" / f"fake_{split}_hand.jpg", edited, 95)
        rows.append(dict(file=f"fake_{split}_gen.jpg", bank="KBANK", split=split, is_fake=1,
                         fake_type="edit_amount", source_file=src))
        rows.append(dict(file=f"fake_{split}_hand.jpg", bank="KBANK", split=split, is_fake=1,
                         fake_type="copy_move", source_file=""))
    labels = root / "labels_all.csv"
    write_labels(labels, rows)
    common._image_index.cache_clear()
    return {"root": root, "labels": labels, "rows": rows, "tmp": tmp_path}


def write_config(d: dict, **extra) -> Path:
    import yaml

    cfg = {"data": {"labels": str(d["labels"]), "images": str(d["root"])}, "resave_real_quality": 92,
           "max_fpr": 0.03, "out_dir": str(d["tmp"] / "runs"), "input_size": [64, 32]}
    cfg.update(extra)
    path = d["tmp"] / "config.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return path


def run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, script, *args], cwd=L5, capture_output=True, text=True)


# ---------------------------------------------------------------- หารูป / labels


def test_find_image_searches_subfolders(dataset):
    root = dataset["root"]
    assert find_image(root, "real_train_0.jpg") == root / "Real" / "real_train_0.jpg"
    assert find_image(root, "fake_val_gen.jpg") == root / "Fake_gen" / "fake_val_gen.jpg"
    assert find_image(root, "fake_test_hand.jpg") == root / "Fake" / "fake_test_hand.jpg"
    with pytest.raises(SystemExit):
        find_image(root, "nope.jpg")


def test_duplicate_names_across_folders_rejected(dataset):
    root = dataset["root"]
    save_jpg(root / "Fake" / "real_train_1.jpg", slip(0), 90)
    common._image_index.cache_clear()
    with pytest.raises(SystemExit, match="ชื่อรูปซ้ำ"):
        find_image(root, "missing_so_index_is_built.jpg")


def test_load_items_resave_controls_stay_in_split(dataset):
    for split in ("train", "val", "test"):
        items = load_items(dataset["labels"], split, 92)
        assert {i.split for i in items} == {split}
        resaved = [i for i in items if i.is_resaved]
        originals = [i for i in items if not i.is_fake and not i.is_resaved]
        assert len(resaved) == len(originals) == 4
        assert all(not i.is_fake and i.resave_quality == 92 for i in resaved)
        assert {i.file for i in resaved} == {i.file for i in originals}
    assert not any(i.is_resaved for i in load_items(dataset["labels"], "train", None))


def test_fake_in_other_split_than_source_is_leakage(dataset):
    rows = [dict(r) for r in dataset["rows"]]
    for r in rows:
        if r["file"] == "fake_val_gen.jpg":
            r["split"] = "train"          # ต้นฉบับ real_val_0 อยู่ val
    write_labels(dataset["labels"], rows)
    with pytest.raises(SystemExit, match="leakage"):
        load_items(dataset["labels"], "train", 92)


def test_resaved_bytes_are_jpeg_q92_of_original(dataset):
    it = next(i for i in load_items(dataset["labels"], "train", 92) if i.is_resaved)
    orig = cv2.imread(str(dataset["root"] / "Real" / it.file))
    data = item_bytes(it, dataset["root"])
    assert data[:2] == b"\xff\xd8"
    ok, ref = cv2.imencode(".jpg", orig, [cv2.IMWRITE_JPEG_QUALITY, 92])
    assert data == ref.tobytes()
    assert read_item(it, dataset["root"]).shape == orig.shape
    assert it.name.endswith("#resave92")


# ---------------------------------------------------------------- ตัววัด


def test_pick_threshold_respects_max_fpr():
    rng = np.random.default_rng(0)
    y = np.r_[np.zeros(100), np.ones(20)]
    p = np.r_[rng.random(100), rng.random(20) + 0.5]
    for max_fpr in (0.0, 0.03, 0.1):
        m = metrics_at(y, p, pick_threshold(y, p, max_fpr))
        assert m["fp"] <= int(np.floor(max_fpr * 100))


def test_resave_fpr_splits_original_and_resaved(dataset):
    items = load_items(dataset["labels"], "val", 92)
    p = np.array([0.9 if i.is_resaved or i.is_fake else 0.1 for i in items])
    rs = resave_fpr(items, p, 0.5)
    assert rs["real_original"] == {"n": 4, "fp": 0, "fpr": 0.0, "fpr_ci95": wilson(0, 4)}
    assert rs["real_resaved"]["fp"] == 4 and rs["real_resaved"]["n"] == 4


def test_wilson_reference_value():
    lo, hi = wilson(1, 34)
    assert lo == pytest.approx(0.0052, abs=1e-3) and hi == pytest.approx(0.1489, abs=1e-3)


# ---------------------------------------------------------------- สคริปต์จริง (end-to-end)


def test_ela_baseline_end_to_end(dataset):
    cfg = write_config(dataset)
    r = run("ela_baseline.py", "--config", str(cfg))
    assert r.returncode == 0, r.stderr
    out = json.loads((dataset["tmp"] / "runs" / "ela_baseline.json").read_text(encoding="utf-8"))
    assert out["threshold_from"] == "train" and out["resave_real_quality"] == 92
    assert out["val"]["n_real"] == 8 and out["val"]["n_fake"] == 2        # 4 เดิม + 4 บันทึกซ้ำ
    assert out["val_resave"]["real_resaved"]["n"] == 4
    assert len(out["val_resave"]["real_original"]["fpr_ci95"]) == 2
    assert "test" not in r.stdout                                          # ไม่แตะ test


def tiny_onnx(path: Path, threshold: float) -> Path:
    """model จำลอง: logit = ค่าเฉลี่ยของรูป (ไม่ต้องมี torch)"""
    import onnx
    from onnx import TensorProto, helper

    node = helper.make_node("ReduceMean", ["image"], ["logit"], keepdims=0)
    g = helper.make_graph([node], "tiny", [helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 3, 64, 32])],
                          [helper.make_tensor_value_info("logit", TensorProto.FLOAT, [])])
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)])
    m.ir_version = 8
    for k, v in {"input_mode": "rgb", "input_size": "[64, 32]", "threshold": repr(threshold)}.items():
        m.metadata_props.add(key=k, value=v)
    onnx.save(m, str(path))
    return path


def test_evaluate_test_end_to_end_and_lock(dataset):
    pytest.importorskip("onnxruntime")
    cfg = write_config(dataset)
    model = tiny_onnx(dataset["tmp"] / "tiny.onnx", 0.5)
    assert run("evaluate_test.py", "--config", str(cfg), "--model", str(model)).returncode != 0  # ไม่มี --final
    r = run("evaluate_test.py", "--config", str(cfg), "--model", str(model), "--final")
    assert r.returncode == 0, r.stderr
    runs = dataset["tmp"] / "runs"
    report = (runs / "test_report.md").read_text(encoding="utf-8")
    assert "สลิปจริง 4 · สลิปปลอม 2" in report                              # ตารางหลักไม่รวมตัวควบคุม
    assert "บันทึกซ้ำ q92" in report and "/4 =" in report
    lock = json.loads((runs / "TEST_DONE.json").read_text(encoding="utf-8"))
    assert lock["test_resave"]["real_resaved"]["n"] == 4
    assert run("evaluate_test.py", "--config", str(cfg), "--model", str(model), "--final").returncode != 0


def test_ablation_summary_reports_resave_columns():
    import ablation

    def res(mode, seed, rec):
        val = {"auc": 0.9, "recall": rec, "fpr": 0.03, "error": 0.05}
        rs = {"real_original": {"n": 17, "fp": 0}, "real_resaved": {"n": 17, "fp": 1}}
        return {"input_mode": mode, "seed": seed, "best_epoch": 3, "val": val, "val_resave": rs,
                "goal_val_error_le_3pct": False}

    md, best = ablation.summarize([res("ela", 0, 0.8), res("ela", 1, 0.7), res("rgb", 0, 0.5), res("rgb", 1, 0.4)],
                                  0.03, 92)
    assert "q92" in md and "1/17" in md and best == "ela_seed0"
