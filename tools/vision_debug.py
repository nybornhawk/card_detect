"""Run the single-frame detector on screenshots and write annotated overlays.

    python tools/vision_debug.py shots/frame_000140.png [more.png ...] --out debug_out
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tally.vision import Detector, draw_observation, normalise_frame  # noqa: E402


def summarise(obs) -> str:
    if not obs.ok:
        return "not in game"
    hand = " ".join(str(h.card) + ("*" if h.wild else "") for h in obs.hand)
    parts = [f"hand[{len(obs.hand)}]: {hand}"]
    for seat, hits in obs.seats.items():
        if hits or obs.passed.get(seat):
            cards = " ".join(str(h.card) + ("*" if h.wild else "") for h in hits)
            parts.append(f"{seat}: {cards}{' (不出)' if obs.passed.get(seat) else ''}")
    parts.append(f"level votes: {obs.level_votes}")
    return "\n  ".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="+")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    det = Detector()
    out = Path(args.out) if args.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    for p in args.images:
        img = cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)
        t = time.perf_counter()
        canvas = normalise_frame(img)
        obs = det.detect(canvas)
        ms = (time.perf_counter() - t) * 1000
        print(f"{p}  ({ms:.0f} ms)\n  {summarise(obs)}")
        if out and canvas is not None:
            cv2.imwrite(str(out / Path(p).name), draw_observation(canvas, obs))


if __name__ == "__main__":
    main()
