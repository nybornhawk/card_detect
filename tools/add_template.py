"""Add a rank-glyph template cut from a screenshot (when a glyph isn't recognised).

Coordinates are *canvas* coordinates — the ones drawn by tools/vision_debug.py
(the game area below the title bar, normalised to 1119x630). Give the top-left
corner of the rank glyph and its size, a few pixels of white margin included.

    python tools/add_template.py shot.png --scale table --rank Q --box 137 177 23 33
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tally.vision import ASSETS, normalise_frame  # noqa: E402

RANKS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "JOKER")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--scale", choices=("hand", "table"), required=True)
    ap.add_argument("--rank", choices=RANKS, required=True)
    ap.add_argument("--box", type=int, nargs=4, metavar=("X", "Y", "W", "H"), required=True)
    args = ap.parse_args()

    img = cv2.imdecode(np.fromfile(args.image, np.uint8), cv2.IMREAD_COLOR)
    canvas = normalise_frame(img)
    if canvas is None:
        sys.exit("could not find the game canvas in this image")
    x, y, w, h = args.box
    crop = canvas[y : y + h, x : x + w, 1]  # templates live in the green channel
    out_dir = ASSETS / "glyphs" / args.scale
    n = 2
    while (out_dir / f"{args.rank}_{n}.png").exists():
        n += 1
    out = out_dir / f"{args.rank}_{n}.png"
    cv2.imencode(".png", crop)[1].tofile(str(out))
    print("saved", out)


if __name__ == "__main__":
    main()
