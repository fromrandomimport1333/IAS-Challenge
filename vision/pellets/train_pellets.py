"""Train the uneaten pellet detector (YOLO26s) with the Ultralytics Python API.

Why Python and not the `yolo` command: on Windows with Smart App Control,
yolo.exe can be blocked, while `python train_pellets.py` runs.

Run from the dataset folder (the one with data.yaml):
    python train_pellets.py
Results go to runs/detect/train*/ ; the best weights are weights/best.pt.
"""
from ultralytics import YOLO

# The guard is needed on Windows: data loader workers re-import this file,
# and without it each worker would start a new training.
if __name__ == "__main__":
    model = YOLO("yolo26s.pt")  # small model pretrained on COCO: fast enough for a Pi 5
    model.train(
        data="data.yaml",
        imgsz=640,      # pellets are small; a smaller image would erase them
        epochs=100,
        patience=20,    # stop when validation has not improved for 20 epochs
        batch=16,       # fits in 8 GB of GPU memory at 640 px
    )
