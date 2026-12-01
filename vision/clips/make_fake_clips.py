"""Make small fake clips to test the whole chain before downloading AV-FFIA.

    python make_fake_clips.py fake_clips --per-label 40

Grey "fish" swim over a dark tank; the faster they move, the stronger the label.
A model that learns this proves the scripts, the GPU and the export work. It
says nothing about real fish: the real accuracy comes from AV-FFIA.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

from clipdata import LABELS

SPEED = {"none": 0.2, "weak": 1.0, "medium": 3.0, "strong": 6.0}  # pixels per frame


def make_clip(path: Path, label: str, rng: np.random.Generator, frames: int = 50, size=(240, 320)) -> None:
    h, w = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 25, (w, h))
    n = int(rng.integers(5, 12))
    pos = rng.uniform([20, 20], [w - 20, h - 20], size=(n, 2))
    angle = rng.uniform(0, 2 * np.pi, n)
    base = int(rng.integers(30, 70))  # a different light level per clip
    for _ in range(frames):
        angle += rng.normal(0, 0.3, n)
        step = SPEED[label] * rng.uniform(0.7, 1.3, n)
        pos += np.stack([np.cos(angle), np.sin(angle)], 1) * step[:, None]
        pos = np.clip(pos, [10, 10], [w - 10, h - 10])
        img = np.full((h, w, 3), base, np.uint8)
        for (x, y), a in zip(pos, angle):
            cv2.ellipse(img, (int(x), int(y)), (12, 5), float(np.degrees(a)), 0, 360, (170, 170, 160), -1)
        img = cv2.add(img, rng.integers(0, 12, img.shape, dtype=np.uint8))  # sensor noise
        writer.write(img)
    writer.release()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("--per-label", type=int, default=40)
    ap.add_argument("--sessions", type=int, default=12)
    args = ap.parse_args()
    rng = np.random.default_rng(0)
    for label in LABELS:
        for i in range(args.per_label):
            folder = args.out / f"session{i % args.sessions:02d}" / label.capitalize()
            folder.mkdir(parents=True, exist_ok=True)
            make_clip(folder / f"clip_{i:04d}.mp4", label, rng)
    print(f"Wrote {4 * args.per_label} clips under {args.out}")


if __name__ == "__main__":
    main()
