"""Run the full pipeline (vision → tracker → engine) over saved frames.

    python tools/replay.py shots --fps 6                 # frames saved with --save-frames
    python tools/replay.py shots --snapshot-at 200       # print the engine view at a frame
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tally.cards import format_cards  # noqa: E402
from tally.session import Session  # noqa: E402
from tally.vision import Detector, normalise_frame  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("frames")
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--end", type=int, default=10**9)
    ap.add_argument("--fps", type=float, default=6.0, help="capture rate the frames were saved at")
    ap.add_argument("--snapshot-at", type=int, default=-1)
    ap.add_argument("--json", action="store_true", help="dump the final snapshot as JSON")
    args = ap.parse_args()

    files = sorted(Path(args.frames).glob("*.png"))
    files = [f for f in files if args.start <= int("".join(ch for ch in f.stem if ch.isdigit()) or 0) < args.end]
    det = Detector()
    session = Session()
    for i, f in enumerate(files):
        img = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_COLOR)
        obs = det.detect(normalise_frame(img))
        for e in session.feed(obs, i / args.fps):
            cards = format_cards(e.cards) if e.cards else ""
            print(f"{f.stem}  {e.kind:12s} {e.seat or '':5s} {cards} {e.level or ''}")
        if i == args.snapshot_at:
            break
    snap = session.snapshot()
    if args.json:
        print(json.dumps(snap, ensure_ascii=False, indent=1))
        return
    if not snap.get("game"):
        print("no game")
        return
    g = snap["game"]
    print("\nlevel", g["level"], "| warnings", g["warnings"])
    print("counter:", "  ".join(f"{r['label']}:{r['left']}" + (f"({r['bomb']:.0%})" if r["bomb"] else "") for r in g["counter"]))
    for s, info in g["seats"].items():
        st = info["stats"] or {}
        print(f"  {info['name']}: 剩{info['remaining']} {info['finishName'] or ''} "
              f"大王{st.get('bj', '-')} 小王{st.get('sj', '-')} 炸弹{st.get('bomb', '-')} 期望炸{st.get('bombs', '-')}")
    print("hand:", " ".join(c["r"] + (c["s"] or "") for c in g["hand"]["cards"]), g["hand"]["outTop"])
    for t in g["tips"]:
        print("  tip:", t["text"])


if __name__ == "__main__":
    main()
