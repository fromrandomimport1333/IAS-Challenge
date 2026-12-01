"""Score the trained pellet detector on the test images, which training never used.

Run from the dataset folder after training:
    python test_pellets.py
Change the run folder below if your best run has another name.
"""
from ultralytics import YOLO

if __name__ == "__main__":
    model = YOLO(r"runs/detect/train-2/weights/best.pt")
    model.val(data="data.yaml", split="test", imgsz=640)
