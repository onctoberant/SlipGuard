"""แปลง model ที่เทรนแล้ว (best.pt) เป็น .onnx สำหรับ backend (onnxruntime ไม่ต้องลง PyTorch ในงานจริง)

วิธีรัน (จากโฟลเดอร์ ml/l5/):
    python export_onnx.py --run runs/ela_seed0 --out runs/l5_tamper.onnx

สิ่งที่ทำ:
    1. โหลด best.pt → export เป็น ONNX (opset 17, input 1×3×H×W, output logit)
    2. ฝังค่าที่ backend ต้องใช้ไว้ใน metadata: input_mode, input_size, mean, std, threshold (จาก val)
    3. ตรวจว่า onnxruntime ให้ผลตรงกับ PyTorch (ต่างไม่เกิน 1e-4)
    4. พิมพ์ขนาดไฟล์ (ใช้รายงานเรื่องต้นทุน/การ deploy)

ไฟล์ .onnx (≤ 20 MB) commit ที่ backend/app/vision/models/l5_tamper.onnx แล้วตั้ง TAMPER_MODEL_PATH ใน .env (ดู .env.example)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
import torch

from common import IMAGENET_MEAN, IMAGENET_STD
from train import build_model


def export(run: Path, out: Path) -> Path:
    ckpt = torch.load(run / "best.pt", map_location="cpu", weights_only=False)
    model = build_model(pretrained=False)
    model.load_state_dict(ckpt["state_dict"])
    model.eval()
    h, w = ckpt["input_size"]
    dummy = torch.randn(1, 3, h, w)

    out.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(model, dummy, str(out), input_names=["image"], output_names=["logit"],
                      opset_version=17, dynamo=False)

    # ---- ฝัง metadata ให้ backend (OnnxTamperModel) อ่านเองได้ ไม่ต้องตั้งค่าซ้ำ
    m = onnx.load(str(out))
    meta = {
        "input_mode": ckpt["input_mode"],
        "input_size": json.dumps([h, w]),
        "mean": json.dumps(IMAGENET_MEAN),
        "std": json.dumps(IMAGENET_STD),
        "threshold": repr(float(ckpt["threshold"])),
        "trained_seed": str(ckpt["seed"]),
        "best_epoch": str(ckpt["epoch"]),
        "resave_real_quality": str((ckpt.get("config") or {}).get("resave_real_quality")),
    }
    for k, v in meta.items():
        m.metadata_props.add(key=k, value=v)
    onnx.checker.check_model(m)
    onnx.save(m, str(out))

    # ---- ตรวจว่าผลตรงกับ PyTorch
    sess = ort.InferenceSession(str(out), providers=["CPUExecutionProvider"])
    x = torch.randn(4, 1, 3, h, w)
    for xi in x:
        ref = model(xi).detach().numpy().reshape(-1)
        got = sess.run(None, {"image": xi.numpy()})[0].reshape(-1)
        if not np.allclose(ref, got, atol=1e-4):
            raise SystemExit(f"ONNX ให้ผลต่างจาก PyTorch: {ref} vs {got}")

    size_mb = out.stat().st_size / 1e6
    print(f"export แล้ว: {out} ({size_mb:.2f} MB) · input {ckpt['input_mode']} {h}×{w} · "
          f"threshold {ckpt['threshold']:.4f} · ผลตรงกับ PyTorch ✓")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", type=Path, required=True, help="โฟลเดอร์ที่มี best.pt (เช่น runs/ela_seed0)")
    ap.add_argument("--out", type=Path, default=Path("runs/l5_tamper.onnx"))
    a = ap.parse_args()
    export(a.run, a.out)


if __name__ == "__main__":
    main()
