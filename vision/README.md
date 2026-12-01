# Vision

Two models that watch the tank from above:

| Model | Folder | Job | Test result |
|---|---|---|---|
| Feeding intensity (MobileNetV3, kept) | `clips/` | Scores each 2 s clip as none, weak, medium or strong feeding; says when to stop the meal | 78.3 % accuracy on sessions never seen; stop precision 81.5 %, stop recall 96.6 % |
| Feeding intensity (R(2+1)D-18, compared) | `clips/` | Same job, 3D network | 73.0 %; stop precision 76.7 %, recall 92.0 % |
| Uneaten pellets (YOLO26s) | `pellets/` | Draws a box around each uneaten pellet | Test: precision 0.62, recall 0.61, mAP50 0.61 (target: 8 pellets out of 10) |

Training runs on a laptop GPU (RTX 5070, 8 GB). The Pi 5 only runs the exported models.

## Setup (laptop, once)

PyTorch has no wheels for very new Python versions, so use Python 3.12.

Windows (PowerShell):
```
py -3.12 -m venv venv
venv\Scripts\Activate.ps1
python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
python -m pip install opencv-python numpy onnx onnxruntime ultralytics
```
Linux:
```
python3.12 -m venv venv
source venv/bin/activate
python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
python -m pip install opencv-python numpy onnx onnxruntime ultralytics
```
Check the GPU: `python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"`

## Feeding-intensity clips (`clips/`)

Data: AV-FFIA (Cui et al., arXiv:2309.05058), video part, downloaded from Zenodo. Not stored here.

```
cd clips
python make_fake_clips.py fake_clips --per-label 40              # optional: test the chain on fake clips
python index_clips.py <path-to-AV-FFIA-video> --out index.csv     # 1. find clips and labels
python cache_clips.py index.csv --cache cache --per-class 1190    # 2. balance, split by session, decode once
python train_clips.py --cache cache --arch frames                 # 3. train, test, export runs/frames/model.onnx
python train_clips.py --cache cache --arch r2plus1d               #    optional: the 3D model, to compare
```

On the Pi 5 (needs only numpy, OpenCV, onnxruntime):
```
python -m pip install numpy opencv-python-headless onnxruntime
python run_clip.py runs/frames/model.onnx some_clips/
```
It prints, for each clip, the label, the activity score (0 to 1), the stop flag and the time per step.

## Uneaten pellets (`pellets/`)

Data: a Roboflow export in YOLO format (`data.yaml`, `train/`, `valid/`, `test/`). Not stored here. Copy the three scripts into the dataset folder, then:

```
python fix_labels.py      # once: polygon rows to boxes, or YOLO silently drops those images
python train_pellets.py   # runs/detect/train*/weights/best.pt
python test_pellets.py    # score on the test images (edit the run folder name inside if needed)
```

For the Pi 5, export to NCNN, which is faster there than PyTorch:
```
python -c "from ultralytics import YOLO; YOLO('runs/detect/train-2/weights/best.pt').export(format='ncnn')"
```
