"""How a video clip becomes the network's input.

Training (laptop) and inference (Pi 5) both import this file, so the model
always sees the same pixels: same frames picked, same size, same colours.
A small mismatch here (BGR instead of RGB, another resize) quietly ruins the
accuracy on the Pi, so keep every preprocessing step in this one place.

Only numpy and OpenCV: the Pi does not need PyTorch.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

# The four AV-FFIA labels, in the order the network outputs them.
LABELS = ("none", "weak", "medium", "strong")
# The fish are full or not interested: the feeder should stop.
STOP_LABELS = ("none", "weak")
# Activity score of each label, from 0 (no feeding) to 1 (strong feeding).
ACTIVITY = (0.0, 1 / 3, 2 / 3, 1.0)

FRAMES = 16           # frames taken from each clip, spread evenly over it
CACHE_HW = (128, 171)  # frames are stored at this size (height, width)...
CROP = 112             # ...and the network sees a 112 x 112 square cut from them

# Colour normalisation of the Kinetics-400 video dataset, the one torchvision's
# pretrained video models learned on. Using the same values lets the model
# start from what it already knows.
MEAN = np.array([0.43216, 0.394666, 0.37645], np.float32)
STD = np.array([0.22803, 0.22145, 0.216989], np.float32)

VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".webm"}


def read_frames(path: str | Path, n: int = FRAMES, size: tuple[int, int] = CACHE_HW) -> np.ndarray:
    """Read a clip and return n frames spread evenly over it, as (n, H, W, 3) RGB uint8.

    Spreading the frames over the whole clip (instead of taking the first n)
    lets the network see the full 2 s of movement.
    """
    cap = cv2.VideoCapture(str(path))
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    if not frames:
        raise ValueError(f"Cannot read any frame from {path}")
    picks = np.linspace(0, len(frames) - 1, n).round().astype(int)
    height, width = size
    out = []
    for i in picks:
        rgb = cv2.cvtColor(frames[i], cv2.COLOR_BGR2RGB)  # OpenCV reads BGR; the models expect RGB
        out.append(cv2.resize(rgb, (width, height), interpolation=cv2.INTER_AREA))
    return np.stack(out)


def center_crop(frames: np.ndarray, crop: int = CROP) -> np.ndarray:
    """Cut the central crop x crop square from (T, H, W, 3) frames."""
    _, h, w, _ = frames.shape
    top, left = (h - crop) // 2, (w - crop) // 2
    return frames[:, top:top + crop, left:left + crop]


def normalise(frames: np.ndarray) -> np.ndarray:
    """(T, H, W, 3) uint8 -> (3, T, H, W) float32, scaled like the pretrained models expect."""
    x = (frames.astype(np.float32) / 255.0 - MEAN) / STD
    return x.transpose(3, 0, 1, 2)  # channels first, then time: the layout of torchvision video models


def to_input(frames: np.ndarray) -> np.ndarray:
    """Frames read by read_frames -> one network input of shape (1, 3, T, 112, 112)."""
    return normalise(center_crop(frames))[None]


def softmax(logits: np.ndarray) -> np.ndarray:
    e = np.exp(logits - logits.max())
    return e / e.sum()


def decide(probs: np.ndarray) -> dict:
    """Turn the 4 probabilities into what the vision message needs.

    activity: the expected feeding level, 0 to 1 (a probability-weighted average,
              so it moves smoothly instead of jumping between 4 values).
    stop:     True when "none" and "weak" together are more likely than not.
    """
    p = dict(zip(LABELS, (float(v) for v in probs)))
    activity = float(sum(pi * a for pi, a in zip(probs, ACTIVITY)))
    stop = sum(p[label] for label in STOP_LABELS) >= 0.5
    return {"label": LABELS[int(np.argmax(probs))], "probs": p, "activity": round(activity, 3), "stop": stop}
