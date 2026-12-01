"""Step 3: train the clip classifier on the cached clips, test it, export it for the Pi.

    python train_clips.py --cache cache --arch frames      (light, fast on the Pi)
    python train_clips.py --cache cache --arch r2plus1d    (3D, sees motion better, heavier)

Train both and compare them: runs/<arch>/metrics.json holds the test results,
and run_clip.py on the Pi measures the speed. Keep the lighter one unless the
heavier one is clearly better.

The two models:
  frames    MobileNetV3 looks at each of the 16 frames on its own (a network made
            for phones), then a small head combines them: the average of the
            frames (what is in the picture) and the average change from one frame
            to the next (how much things move). Starts from ImageNet weights.
  r2plus1d  R(2+1)D-18 convolves over space AND time, so it learns motion
            directly. Starts from Kinetics-400 weights (human action videos).

"Starts from ... weights": the network has already learned general shapes and
movements from millions of images or videos. We only teach it fish feeding.
This is fine-tuning, and it is why a few thousand clips can be enough.

Outputs, in runs/<arch>/:
  best.pt        the weights with the best validation accuracy
  log.csv        loss and accuracy per epoch, to see if it is still learning
  metrics.json   the final test: accuracy, confusion matrix, stop decision
  model.onnx     the model for the Pi (ONNX Runtime, no PyTorch needed there)
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset

from clipdata import CROP, FRAMES, LABELS, MEAN, STD, STOP_LABELS, softmax, to_input


# Data

class ClipDataset(Dataset):
    def __init__(self, rows: list[dict], train: bool):
        self.rows, self.train = rows, train
        self.mean = torch.tensor(MEAN).view(3, 1, 1, 1)
        self.std = torch.tensor(STD).view(3, 1, 1, 1)

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, i: int):
        r = self.rows[i]
        x = torch.from_numpy(np.load(r["npy"]))  # (T, H, W, 3) uint8
        _, h, w, _ = x.shape
        if self.train:
            # Small random changes, so the model learns the fish, not one exact
            # framing or light level: a random crop, a mirror, brightness.
            top, left = random.randint(0, h - CROP), random.randint(0, w - CROP)
            x = x[:, top:top + CROP, left:left + CROP]
            if random.random() < 0.5:
                x = x.flip(2)
            x = x.float() / 255.0
            x = (x * random.uniform(0.85, 1.15) + random.uniform(-0.08, 0.08)).clamp(0, 1)
        else:
            top, left = (h - CROP) // 2, (w - CROP) // 2  # the same centre crop as on the Pi
            x = x[:, top:top + CROP, left:left + CROP].float() / 255.0
        x = x.permute(3, 0, 1, 2)  # (3, T, H, W)
        x = (x - self.mean) / self.std
        return x, LABELS.index(r["label"])


# Models

class FramesNet(nn.Module):
    """MobileNetV3 on each frame, then appearance + motion pooled over time."""

    def __init__(self, pretrained: bool):
        super().__init__()
        from torchvision.models import MobileNet_V3_Large_Weights, mobilenet_v3_large
        base = mobilenet_v3_large(weights=MobileNet_V3_Large_Weights.DEFAULT if pretrained else None)
        self.features = base.features  # 960 channels out
        self.head = nn.Sequential(nn.Linear(2 * 960, 256), nn.ReLU(), nn.Dropout(0.3), nn.Linear(256, len(LABELS)))

    def forward(self, x):  # x: (B, 3, T, H, W)
        b, c, t, h, w = x.shape
        frames = x.transpose(1, 2).reshape(b * t, c, h, w)
        f = F.adaptive_avg_pool2d(self.features(frames), 1).flatten(1).view(b, t, -1)  # (B, T, 960)
        appearance = f.mean(1)
        motion = (f[:, 1:] - f[:, :-1]).abs().mean(1)  # how much the picture changes over the clip
        return self.head(torch.cat([appearance, motion], 1))


def build_model(arch: str, pretrained: bool) -> nn.Module:
    if arch == "frames":
        return FramesNet(pretrained)
    from torchvision.models.video import R2Plus1D_18_Weights, r2plus1d_18
    model = r2plus1d_18(weights=R2Plus1D_18_Weights.KINETICS400_V1 if pretrained else None)
    model.fc = nn.Linear(model.fc.in_features, len(LABELS))  # 400 action classes -> our 4 labels
    return model


# Measuring

def stop_scores(true: list[int], pred: list[int]) -> dict:
    """The decision that matters for the feeder: stop (none, weak) or keep feeding."""
    stop_ids = {LABELS.index(label) for label in STOP_LABELS}
    t = [y in stop_ids for y in true]
    p = [y in stop_ids for y in pred]
    tp = sum(a and b for a, b in zip(t, p))
    fp = sum(b and not a for a, b in zip(t, p))
    fn = sum(a and not b for a, b in zip(t, p))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "precision": round(precision, 4),  # when it says stop, how often the fish had really stopped
        "recall": round(recall, 4),        # of the real stops, how many it caught
        "f1": round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0,
        "accuracy": round(sum(a == b for a, b in zip(t, p)) / len(t), 4),
    }


@torch.no_grad()
def evaluate(model, loader, device) -> dict:
    model.eval()
    true, pred, loss_sum = [], [], 0.0
    for x, y in loader:
        x, y = x.to(device, non_blocking=True), y.to(device)
        with torch.autocast(device.type, enabled=device.type == "cuda"):
            logits = model(x)
        loss_sum += F.cross_entropy(logits.float(), y, reduction="sum").item()
        true += y.tolist()
        pred += logits.argmax(1).tolist()
    confusion = [[0] * len(LABELS) for _ in LABELS]  # rows: true label, columns: predicted
    for a, b in zip(true, pred):
        confusion[a][b] += 1
    return {
        "loss": loss_sum / len(true),
        "accuracy": round(sum(a == b for a, b in zip(true, pred)) / len(true), 4),
        "confusion": confusion,
        "stop": stop_scores(true, pred),
    }


# Export

def export_onnx(model: nn.Module, path: Path, sample_npy: str) -> None:
    """Write the model for the Pi, then check ONNX Runtime gives the same answer as PyTorch."""
    model = model.float().cpu().eval()
    x = torch.from_numpy(to_input(np.load(sample_npy)))  # exactly what run_clip.py will feed it
    torch.onnx.export(model, (x,), str(path), input_names=["clip"], output_names=["logits"])
    try:
        import onnxruntime as ort
    except ImportError:
        print("onnxruntime not installed: the export was not checked")
        return
    with torch.no_grad():
        ref = model(x).numpy()[0]
    out = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"]).run(None, {"clip": x.numpy()})[0][0]
    diff = float(np.abs(softmax(ref) - softmax(out)).max())
    print(f"ONNX check: largest probability difference {diff:.2e} ({'ok' if diff < 1e-3 else 'TOO LARGE'})")


# Main

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", type=Path, default=Path("cache"), help="folder with split.csv from cache_clips.py")
    ap.add_argument("--arch", choices=["frames", "r2plus1d"], default="frames")
    ap.add_argument("--epochs", type=int, default=15)
    ap.add_argument("--batch", type=int, default=0, help="clips per step (0 = 16 for frames, 12 for r2plus1d)")
    ap.add_argument("--lr", type=float, default=0, help="learning rate (0 = 3e-4 for frames, 1e-4 for r2plus1d)")
    ap.add_argument("--patience", type=int, default=5, help="stop when val accuracy has not improved for this many epochs")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-pretrained", action="store_true", help="start from random weights (only for tests)")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    batch = args.batch or (16 if args.arch == "frames" else 12)
    lr = args.lr or (3e-4 if args.arch == "frames" else 1e-4)
    out = args.out or Path("runs") / args.arch
    out.mkdir(parents=True, exist_ok=True)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print("Device:", torch.cuda.get_device_name(0) if device.type == "cuda" else "CPU (slow: is the CUDA build of PyTorch installed?)")

    with (args.cache / "split.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    parts = {s: [r for r in rows if r["split"] == s] for s in ("train", "val", "test")}
    print({s: len(v) for s, v in parts.items()}, "clips")
    loaders = {
        s: DataLoader(ClipDataset(v, train=s == "train"), batch_size=batch, shuffle=s == "train",
                      num_workers=args.workers, pin_memory=device.type == "cuda",
                      persistent_workers=args.workers > 0, drop_last=s == "train")
        for s, v in parts.items()
    }

    model = build_model(args.arch, pretrained=not args.no_pretrained).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.05)
    # The learning rate falls smoothly to almost 0 by the last epoch: big steps
    # first, fine adjustments at the end.
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.epochs * len(loaders["train"]))
    # Mixed precision: most maths in 16-bit on the GPU, about half the memory and
    # faster. The scaler keeps small gradients from rounding to 0.
    scaler = torch.amp.GradScaler(enabled=device.type == "cuda")

    best, since_best = -1.0, 0
    with (out / "log.csv").open("w", newline="") as logf:
        log = csv.writer(logf)
        log.writerow(["epoch", "train_loss", "train_acc", "val_loss", "val_acc", "val_stop_f1", "seconds"])
        for epoch in range(1, args.epochs + 1):
            model.train()
            t0, loss_sum, correct, seen = time.time(), 0.0, 0, 0
            for x, y in loaders["train"]:
                x, y = x.to(device, non_blocking=True), y.to(device, non_blocking=True)
                with torch.autocast(device.type, enabled=device.type == "cuda"):
                    logits = model(x)
                    loss = F.cross_entropy(logits.float(), y, label_smoothing=0.1)
                opt.zero_grad(set_to_none=True)
                scaler.scale(loss).backward()
                scaler.step(opt)
                scaler.update()
                sched.step()
                loss_sum += loss.item() * len(y)
                correct += (logits.argmax(1) == y).sum().item()
                seen += len(y)
            val = evaluate(model, loaders["val"], device)
            secs = time.time() - t0
            print(f"epoch {epoch:2}: train loss {loss_sum / seen:.3f} acc {correct / seen:.3f} | "
                  f"val loss {val['loss']:.3f} acc {val['accuracy']:.3f} stop F1 {val['stop']['f1']:.3f} | {secs:.0f} s")
            log.writerow([epoch, round(loss_sum / seen, 4), round(correct / seen, 4), round(val["loss"], 4),
                          val["accuracy"], val["stop"]["f1"], round(secs)])
            logf.flush()
            if val["accuracy"] > best:
                best, since_best = val["accuracy"], 0
                torch.save(model.state_dict(), out / "best.pt")
            else:
                since_best += 1
                if since_best >= args.patience:
                    print(f"No improvement for {args.patience} epochs: stopping early.")
                    break

    # The test set is used once, here, with the weights chosen on val.
    model.load_state_dict(torch.load(out / "best.pt", map_location=device))
    test = evaluate(model, loaders["test"], device)
    metrics = {"arch": args.arch, "frames": FRAMES, "crop": CROP, "labels": LABELS,
               "best_val_accuracy": best, "test": test}
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2))
    print(f"\nTEST accuracy {test['accuracy']:.3f}")
    print("confusion (rows = true, columns = predicted):", " ".join(f"{label:>7}" for label in LABELS))
    for label, row in zip(LABELS, test["confusion"]):
        print(f"  {label:>7}", " ".join(f"{n:7d}" for n in row))
    print("stop decision:", test["stop"])

    export_onnx(model, out / "model.onnx", parts["test"][0]["npy"])
    print(f"Saved in {out}: best.pt, log.csv, metrics.json, model.onnx")


if __name__ == "__main__":
    main()
