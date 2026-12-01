"""Builds the README's row of phone screenshots from the ones the runner saved:

    python3 demo/phone_row.py                      # live, meal, forecast, alerts
    python3 demo/phone_row.py live gate broker     # any names from docs/assets/app/

Each screenshot is scaled to the same height, given rounded corners, and placed side by side on a
white background in docs/assets/app-screens.jpg. Needs Pillow (python3 -m pip install pillow).
"""
import os, sys
from PIL import Image, ImageDraw

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "docs", "assets", "app")
OUT = os.path.join(REPO, "docs", "assets", "app-screens.jpg")
H, GAP, RADIUS = 900, 36, 36

def rounded(im):
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, im.width - 1, im.height - 1), RADIUS, fill=255)
    out = Image.new("RGBA", im.size, (0, 0, 0, 0)); out.paste(im, (0, 0), mask)
    return out

def main(names):
    shots = []
    for n in names:
        found = [os.path.join(SRC, f"{n}{ext}") for ext in (".png", ".jpg") if os.path.exists(os.path.join(SRC, f"{n}{ext}"))]
        if not found:
            sys.exit(f"missing docs/assets/app/{n}.png or .jpg: run ./record.sh dry first, or copy phone screenshots there")
        path = found[0]
        im = Image.open(path).convert("RGB")
        shots.append(rounded(im.resize((round(im.width * H / im.height), H), Image.LANCZOS)))
    width = sum(s.width for s in shots) + GAP * (len(shots) + 1)
    row = Image.new("RGBA", (width, H + 2 * GAP), (255, 255, 255, 255))
    x = GAP
    for s in shots:
        row.alpha_composite(s, (x, GAP)); x += s.width + GAP
    row.convert("RGB").save(OUT, quality=88, optimize=True)
    print("wrote", os.path.relpath(OUT, REPO), f"({width}x{H + 2 * GAP})")

if __name__ == "__main__":
    main(sys.argv[1:] or ["live", "meal", "forecast", "alerts"])
