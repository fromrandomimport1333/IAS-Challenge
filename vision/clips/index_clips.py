"""Step 1: find the AV-FFIA video clips and their labels, and write index.csv.

    python index_clips.py D:/avffia/video --out index.csv
    python index_clips.py D:/avffia/video --list      (only print some paths, to see the layout)

The label of each clip is read from its folder or file name: the first of
none / weak / medium / strong found as a whole word, starting from the file name
and going up the folders. I could not see how the downloaded dataset is laid out,
so check the counts this script prints: about the same number per label is what
the paper describes (6,750 each). If it finds no labels, run it with --list and
send me what it prints: the labels may be in a separate file.

The "group" column is the clip's folder without the label part. Clips from the
same group are kept together when the data is split (see cache_clips.py), so
the test clips do not come from the very same feeding session as training clips.
"""

from __future__ import annotations

import argparse
import csv
import re
from collections import Counter
from pathlib import Path

from clipdata import LABELS, VIDEO_EXTENSIONS


def label_of(path: Path, root: Path) -> str | None:
    parts = list(path.relative_to(root).parts)
    parts[-1] = path.stem
    for part in reversed(parts):  # the file name first, then its folders
        words = set(re.split(r"[^a-z]+", part.lower()))
        found = [label for label in LABELS if label in words]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return None  # ambiguous name: better no label than a wrong one
    return None


def group_of(path: Path, root: Path) -> str:
    parts = [p for p in path.parent.relative_to(root).parts if p.lower() not in LABELS]
    return "/".join(parts) or "."


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=Path, help="folder holding the unzipped video clips")
    ap.add_argument("--out", type=Path, default=Path("index.csv"))
    ap.add_argument("--list", action="store_true", help="only print 30 paths to see how the data is laid out")
    args = ap.parse_args()

    videos = sorted(p for p in args.root.rglob("*") if p.suffix.lower() in VIDEO_EXTENSIONS)
    print(f"{len(videos)} video files under {args.root}")
    if args.list or not videos:
        for p in videos[:30]:
            print("  ", p.relative_to(args.root))
        if not videos:
            others = Counter(p.suffix.lower() for p in args.root.rglob("*") if p.is_file())
            print("No video found. File types present:", dict(others.most_common(10)))
        return

    rows, unlabelled = [], []
    for p in videos:
        label = label_of(p, args.root)
        if label is None:
            unlabelled.append(p)
        else:
            rows.append((str(p.resolve()), label, group_of(p, args.root)))

    counts = Counter(r[1] for r in rows)
    print("clips per label:", {label: counts.get(label, 0) for label in LABELS})
    print("groups (folders):", len({r[2] for r in rows}))
    if unlabelled:
        print(f"{len(unlabelled)} clips without a clear label, left out. For example:")
        for p in unlabelled[:5]:
            print("  ", p.relative_to(args.root))
    if not rows:
        raise SystemExit("No labels found in folder or file names. Run with --list and send me the output.")
    with args.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["path", "label", "group"])
        w.writerows(rows)
    print(f"Wrote {len(rows)} clips to {args.out}")


if __name__ == "__main__":
    main()
