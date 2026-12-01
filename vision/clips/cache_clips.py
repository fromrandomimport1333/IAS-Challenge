"""Step 2: pick a balanced set of clips, split it, and store each clip ready to train.

    python cache_clips.py index.csv --cache cache --per-class 1500

Why a cache: decoding a video is slow. Training reads every clip once per epoch,
so we decode each clip once here and save its 16 frames as a small .npy file
(about 1 MB). 1,500 clips per label = 6,000 clips, about 6 GB of disk.
Start there; raise --per-class later if the results are good but not enough.

Why a split: the model is chosen on "val" and measured once, at the end, on
"test", clips it never saw. Measuring on training clips would flatter it.
Clips of the same group (folder) stay in the same split when there are enough
groups, so near-identical clips from one session do not leak into the test.
"""

from __future__ import annotations

import argparse
import csv
import random
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from clipdata import LABELS, read_frames

SPLITS = {"test": 0.15, "val": 0.15}  # the rest is "train"


def assign_splits(rows: list[dict], rng: random.Random) -> None:
    groups = defaultdict(list)
    for r in rows:
        groups[r["group"]].append(r)
    if len(groups) >= 10:
        names = sorted(groups)
        rng.shuffle(names)
        target = {s: share * len(rows) for s, share in SPLITS.items()}
        filled = Counter()
        for name in names:
            split = next((s for s in SPLITS if filled[s] < target[s]), "train")
            for r in groups[name]:
                r["split"] = split
            filled[split] += len(groups[name])
        print(f"Split by group ({len(groups)} groups).")
    else:
        print(f"Only {len(groups)} group(s): splitting clip by clip. Near-identical clips of one "
              "session may land in both train and test, so the test score may be a bit optimistic.")
        rng.shuffle(rows)
        n = len(rows)
        n_test, n_val = round(SPLITS["test"] * n), round(SPLITS["val"] * n)
        for i, r in enumerate(rows):
            r["split"] = "test" if i < n_test else "val" if i < n_test + n_val else "train"


def cache_one(job: tuple[str, str]) -> str | None:
    src, dst = job
    if Path(dst).exists():
        return None
    try:
        np.save(dst, read_frames(src))
        return None
    except Exception as e:  # a broken clip should not stop the other 5,999
        return f"{src}: {e}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("index", type=Path, help="index.csv from index_clips.py")
    ap.add_argument("--cache", type=Path, default=Path("cache"))
    ap.add_argument("--per-class", type=int, default=1500, help="clips taken per label (0 = all)")
    ap.add_argument("--workers", type=int, default=4, help="clips decoded in parallel")
    ap.add_argument("--seed", type=int, default=0, help="same seed = same clips and same split")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    with args.index.open(encoding="utf-8") as f:
        by_label = defaultdict(list)
        for r in csv.DictReader(f):
            by_label[r["label"]].append(r)
    rows = []
    for label in LABELS:
        clips = sorted(by_label[label], key=lambda r: r["path"])
        rng.shuffle(clips)
        rows += clips[: args.per_class] if args.per_class else clips
    assign_splits(rows, rng)

    args.cache.mkdir(parents=True, exist_ok=True)
    jobs = []
    for i, r in enumerate(sorted(rows, key=lambda r: r["path"])):
        r["npy"] = str((args.cache / f"{i:06d}_{r['label']}.npy").resolve())
        jobs.append((r["path"], r["npy"]))
    print(f"Decoding {len(jobs)} clips with {args.workers} workers (already cached ones are skipped)...")
    errors = []
    with Pool(args.workers) as pool:
        for k, err in enumerate(pool.imap(cache_one, jobs, chunksize=8), 1):
            if err:
                errors.append(err)
            if k % 500 == 0:
                print(f"  {k}/{len(jobs)}")
    bad = {e.split(": ")[0] for e in errors}
    rows = [r for r in rows if r["path"] not in bad]
    for e in errors[:5]:
        print("  could not read", e)

    with (args.cache / "split.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["npy", "label", "split", "group", "path"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in w.fieldnames})
    table = Counter((r["split"], r["label"]) for r in rows)
    for split in ("train", "val", "test"):
        print(f"{split:5}", {label: table[(split, label)] for label in LABELS})
    print(f"Wrote {args.cache / 'split.csv'} ({len(errors)} unreadable clips left out)")


if __name__ == "__main__":
    main()  # the guard is needed on Windows, where each worker re-imports this file
