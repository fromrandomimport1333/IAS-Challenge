"""Turn polygon label rows into box rows, so YOLO detection uses every image.

Why: the Roboflow export mixed two label kinds. Detection rows have 5 numbers
(class, x_center, y_center, width, height); segmentation rows have a class and
a list of polygon points. Ultralytics ignores whole images when the kinds are
mixed, which silently dropped 192 training and 7 validation images.

Run once from the dataset folder (the one with data.yaml):
    python fix_labels.py
"""
import glob
import os

changed = 0
for path in glob.glob(os.path.join("**", "labels", "*.txt"), recursive=True):
    rows = []
    for line in open(path):
        v = line.split()
        if len(v) > 5:
            # Polygon: the smallest box that holds every point is the detection box.
            xs, ys = [float(x) for x in v[1::2]], [float(y) for y in v[2::2]]
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            line = f"{v[0]} {(x0 + x1) / 2:.6f} {(y0 + y1) / 2:.6f} {x1 - x0:.6f} {y1 - y0:.6f}\n"
            changed += 1
        rows.append(line if line.endswith("\n") else line + "\n")
    with open(path, "w") as f:
        f.writelines(rows)

# Ultralytics caches the labels it read before; delete the cache so it reads the fixed ones.
for cache in glob.glob(os.path.join("**", "labels.cache"), recursive=True):
    os.remove(cache)
print(f"{changed} polygon rows converted to boxes")
