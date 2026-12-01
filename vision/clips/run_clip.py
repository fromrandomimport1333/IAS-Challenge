"""Step 4 (on the Pi 5): run the exported model on video clips and time it.

    python run_clip.py runs/frames/model.onnx clip1.mp4 clip2.mp4 ...
    python run_clip.py runs/frames/model.onnx some_folder/      (every clip in it)

For each clip it prints the label, the activity score (0 to 1) and the stop
decision: the three things the vision message needs. It also prints how long
each step took, so you can compare the two models on the Pi itself.

Needs only numpy, OpenCV and onnxruntime (no PyTorch).
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort

from clipdata import VIDEO_EXTENSIONS, decide, read_frames, softmax, to_input


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", type=Path)
    ap.add_argument("videos", nargs="+", type=Path)
    ap.add_argument("--threads", type=int, default=4, help="CPU threads (the Pi 5 has 4 cores)")
    args = ap.parse_args()

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = args.threads
    session = ort.InferenceSession(str(args.model), opts, providers=["CPUExecutionProvider"])

    paths = []
    for p in args.videos:
        paths += sorted(q for q in p.rglob("*") if q.suffix.lower() in VIDEO_EXTENSIONS) if p.is_dir() else [p]

    session.run(None, {"clip": np.zeros((1, 3, 16, 112, 112), np.float32)})  # warm-up, not timed
    times = []
    for p in paths:
        t0 = time.perf_counter()
        x = to_input(read_frames(p))
        t1 = time.perf_counter()
        logits = session.run(None, {"clip": x})[0][0]
        t2 = time.perf_counter()
        d = decide(softmax(logits))
        times.append((t1 - t0, t2 - t1))
        print(f"{p.name}: {d['label']:>6}  activity {d['activity']:.2f}  stop {str(d['stop']):5}  "
              f"(read {1000 * (t1 - t0):.0f} ms, model {1000 * (t2 - t1):.0f} ms)")
    if times:
        read_ms, model_ms = (1000 * float(np.mean(v)) for v in zip(*times))
        print(f"\n{len(times)} clips: on average {read_ms:.0f} ms to read a clip, {model_ms:.0f} ms for the model")


if __name__ == "__main__":
    main()
