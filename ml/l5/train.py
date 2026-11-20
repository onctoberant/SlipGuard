"""เทรน MobileNetV3 แยกสลิปจริง/ปลอม (L5) — 1 ครั้ง = 1 input mode × 1 seed

วิธีรัน (จากโฟลเดอร์ ml/l5/):
    python train.py --config config.yaml --input ela --seed 0
    (ถ้าจะรันครบทุก input × ทุก seed ใช้ ablation.py)

ใช้ train เทรน, ใช้ val เลือก epoch ที่ดีที่สุด + เลือก threshold — ไม่แตะ test เลย

ผลลัพธ์ใน <out_dir>/<input>_seed<seed>/:
    best.pt        น้ำหนัก model ของ epoch ที่ดีที่สุดบน val + config + threshold
    metrics.json   ผลบน val ของ epoch นั้น (+ FPR แยกสลิปจริงเดิม / บันทึกซ้ำ พร้อม Wilson CI)
    history.csv    loss / ผล val ทุก epoch (ไว้ดูว่า overfit ไหม)
"""

from __future__ import annotations

import argparse
import csv
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torchvision.models import MobileNet_V3_Small_Weights, mobilenet_v3_small

from common import (
    INPUT_MODES,
    load_config,
    load_items,
    load_tensors,
    metrics_at,
    pick_threshold,
    require_both_classes,
    resave_fpr,
    set_seed,
    write_json,
)


def build_model(pretrained: bool) -> nn.Module:
    """MobileNetV3-Small (เล็ก ~2.5M พารามิเตอร์ เร็วบน CPU) เปลี่ยนหัวสุดท้ายเป็น 1 output (logit ของ "ปลอม")

    pretrained=True ใช้น้ำหนักจาก ImageNet เป็นจุดเริ่ม (transfer learning) เพราะข้อมูลเรามีแค่หลักร้อยรูป
    """
    weights = MobileNet_V3_Small_Weights.IMAGENET1K_V1 if pretrained else None
    model = mobilenet_v3_small(weights=weights)
    in_features = model.classifier[-1].in_features
    model.classifier[-1] = nn.Linear(in_features, 1)
    return model


@torch.no_grad()
def predict(model: nn.Module, x: np.ndarray, batch_size: int) -> np.ndarray:
    """คืนความน่าจะเป็นว่าเป็นสลิปปลอม (sigmoid ของ logit)"""
    model.eval()
    out = []
    for i in range(0, len(x), batch_size):
        logits = model(torch.from_numpy(x[i:i + batch_size]))
        out.append(torch.sigmoid(logits).reshape(-1).numpy())
    return np.concatenate(out) if out else np.zeros(0, np.float32)


def train_one(cfg: dict, mode: str, seed: int, out_root: Path | None = None) -> dict:
    """เทรน 1 ครั้ง คืน metrics บน val ของ epoch ที่ดีที่สุด"""
    assert mode in INPUT_MODES
    set_seed(seed)
    torch.set_num_threads(cfg.get("num_threads", 4))
    size = tuple(cfg["input_size"])
    labels, images = Path(cfg["data"]["labels"]), Path(cfg["data"]["images"])
    out = (out_root or Path(cfg["out_dir"])) / f"{mode}_seed{seed}"
    out.mkdir(parents=True, exist_ok=True)

    # ---- ข้อมูล (train เทรน / val เลือก epoch + threshold)
    # resave_real_quality: เพิ่มสลิปจริงบันทึก JPEG ซ้ำเป็นตัวควบคุม (ดู common.py) — สร้างใน split เดียวกันเท่านั้น
    q = cfg.get("resave_real_quality")
    train_items, val_items = load_items(labels, "train", q), load_items(labels, "val", q)
    require_both_classes(train_items, "train")
    require_both_classes(val_items, "val")
    x_tr, y_tr = load_tensors(train_items, images, mode, size)
    x_va, y_va = load_tensors(val_items, images, mode, size)
    print(f"[{mode} seed{seed}] train {len(y_tr)} (ปลอม {int(y_tr.sum())}) · val {len(y_va)} (ปลอม {int(y_va.sum())})"
          f" · resave q{q}")

    # ---- model + loss
    model = build_model(cfg.get("pretrained", True))
    # สลิปจริงมากกว่าปลอมหลายเท่า → ให้น้ำหนัก loss ของสลิปปลอมมากขึ้นตามสัดส่วน ไม่งั้น model จะตอบ "จริง" ตลอด
    pos_weight = torch.tensor([(len(y_tr) - y_tr.sum()) / max(y_tr.sum(), 1)])
    loss_fn = nn.BCEWithLogitsLoss(pos_weight=pos_weight)
    opt = torch.optim.AdamW(model.parameters(), lr=cfg["lr"], weight_decay=cfg["weight_decay"])
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=cfg["epochs"])
    gen = torch.Generator().manual_seed(seed)
    bs, max_fpr = cfg["batch_size"], cfg["max_fpr"]

    best, history = None, []
    for epoch in range(1, cfg["epochs"] + 1):
        # ---- เทรน 1 epoch
        model.train()
        t0 = time.perf_counter()
        order = torch.randperm(len(y_tr), generator=gen).numpy()
        losses = []
        for i in range(0, len(order), bs):
            idx = order[i:i + bs]
            if len(idx) < 2:  # BatchNorm ต้องการอย่างน้อย 2 รูปต่อ batch
                continue
            xb, yb = torch.from_numpy(x_tr[idx]), torch.from_numpy(y_tr[idx])
            loss = loss_fn(model(xb).reshape(-1), yb)
            opt.zero_grad()
            loss.backward()
            opt.step()
            losses.append(loss.item())
        sched.step()

        # ---- วัดบน val: เลือก threshold ให้ FP ≤ max_fpr แล้วดูว่าจับปลอมได้เท่าไร
        p_va = predict(model, x_va, bs)
        m = metrics_at(y_va, p_va, pick_threshold(y_va, p_va, max_fpr))
        rs = resave_fpr(val_items, p_va, m["threshold"])
        row = {"epoch": epoch, "loss": float(np.mean(losses)) if losses else float("nan"),
               "val_auc": m["auc"], "val_recall": m["recall"], "val_fpr": m["fpr"], "val_error": m["error"],
               "val_fpr_real_original": rs["real_original"]["fpr"], "val_fpr_real_resaved": rs["real_resaved"]["fpr"],
               "sec": time.perf_counter() - t0}
        history.append(row)
        print(f"  epoch {epoch:>3} loss {row['loss']:.4f} · val AUC {m['auc']:.3f} "
              f"recall@FPR≤{max_fpr:.0%} {m['recall']:.3f} error {m['error']:.3f} "
              f"· FP เดิม {rs['real_original']['fp']}/{rs['real_original']['n']} "
              f"บันทึกซ้ำ {rs['real_resaved']['fp']}/{rs['real_resaved']['n']}")

        # ---- เก็บ epoch ที่ดีที่สุด: recall ที่ FP ≤ 3% ก่อน, เสมอกันดู AUC
        key = (m["recall"], m["auc"])
        if best is None or key > best[0]:
            best = (key, epoch, m, rs)
            torch.save({"state_dict": model.state_dict(), "input_mode": mode, "input_size": list(size),
                        "threshold": m["threshold"], "seed": seed, "epoch": epoch, "config": cfg},
                       out / "best.pt")

    with open(out / "history.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(history[0]))
        w.writeheader()
        w.writerows(history)
    _, best_epoch, best_m, best_rs = best
    # val_resave: FPR แยกสลิปจริงเดิม / สลิปจริงบันทึกซ้ำ — ถ้าบันทึกซ้ำโดนเตือนมากกว่าเยอะ = model จับการบันทึกซ้ำ
    result = {"input_mode": mode, "seed": seed, "best_epoch": best_epoch, "resave_real_quality": q,
              "threshold_from": "val", "val": best_m, "val_resave": best_rs,
              "goal_val_error_le_3pct": bool(best_m["error"] <= 0.03)}
    write_json(out / "metrics.json", result)
    print(f"[{mode} seed{seed}] best epoch {best_epoch} → {out / 'best.pt'}")
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=Path("config.yaml"))
    ap.add_argument("--input", choices=INPUT_MODES, required=True)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    train_one(load_config(a.config), a.input, a.seed)


if __name__ == "__main__":
    main()
