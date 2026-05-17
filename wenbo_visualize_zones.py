#!/usr/bin/env python3
"""
python wenbo_visualize_zones.py --image <input_image> --out-prefix <output_prefix>

Generate two clear zone-visualization images from one screenshot.

Outputs:
1) *_table_seats.png: table ROI + seat ownership zones
2) *_table_hand.png : table ROI + hand area

Geometry is kept consistent with current runtime code:
- recognize_card_ranks.find_hand_card_edges
- recognize_card_ranks.detect_card_tops_for_edge
- recognize_card_ranks.detect_table_ranks
- realtime_card_events.detect_seat_for_table_card
- realtime_card_events.split_table_by_seat
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
from PIL import Image, ImageDraw

from recognize_card_ranks import (
    find_hand_card_edges,
    get_hand_top_candidate_y_bounds,
    get_table_candidate_roi_bounds,
)
from realtime_card_events import get_seat_zone_bounds, get_table_hand_split_y


def load_image(path: Path) -> Image.Image:
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {path}")
    return Image.open(path).convert("RGB")


def zone_geometry(img: Image.Image) -> Dict[str, int]:
    w, h = img.size
    img_np = np.array(img)

    # Derive hand-edge ROI directly from recognizer path.
    _, hand_roi_y0, hand_roi_y1, _ = find_hand_card_edges(img_np)
    hand_top_band_y0, hand_top_band_y1 = get_hand_top_candidate_y_bounds(h)

    table_x0, table_y0, table_x1, table_y1 = get_table_candidate_roi_bounds(w, h)

    seat_bounds = get_seat_zone_bounds(w, h)
    seat_left_x1 = seat_bounds["left_x_max"]
    seat_right_x0 = seat_bounds["right_x_min"]
    seat_top_y1 = seat_bounds["top_y_max"]
    seat_bottom_y1 = seat_bounds["seat_y_max"]

    table_hand_split_y = get_table_hand_split_y(h)

    return {
        "hand_roi_y0": hand_roi_y0,
        "hand_roi_y1": hand_roi_y1,
        "hand_top_band_y0": hand_top_band_y0,
        "hand_top_band_y1": hand_top_band_y1,
        "table_x0": table_x0,
        "table_x1": table_x1,
        "table_y0": table_y0,
        "table_y1": table_y1,
        "seat_left_x1": seat_left_x1,
        "seat_right_x0": seat_right_x0,
        "seat_top_y1": seat_top_y1,
        "seat_bottom_y1": seat_bottom_y1,
        "table_hand_split_y": table_hand_split_y,
    }


def make_dim_canvas(img: Image.Image, dim_alpha: int = 58) -> Tuple[Image.Image, Image.Image, ImageDraw.ImageDraw]:
    canvas = img.convert("RGBA")
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    w, h = canvas.size
    draw.rectangle((0, 0, w - 1, h - 1), fill=(0, 0, 0, dim_alpha))
    return canvas, overlay, draw


def draw_legend(draw: ImageDraw.ImageDraw, items: list[Tuple[str, Tuple[int, int, int, int]]]) -> None:
    x0 = 14
    y = 14
    for label, color in items:
        draw.rectangle((x0, y, x0 + 18, y + 12), fill=color, outline=(255, 255, 255, 220), width=1)
        draw.text((x0 + 24, y - 1), label, fill=(245, 245, 245, 255))
        y += 18


def draw_shadow_text(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, color=(235, 235, 235, 255)) -> None:
    draw.text((x + 1, y + 1), text, fill=(0, 0, 0, 220))
    draw.text((x, y), text, fill=color)


def draw_table_seats_view(img: Image.Image, g: Dict[str, int]) -> Image.Image:
    w, h = img.size
    canvas = img.convert("RGBA")
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    # Match reference style: seat zones filled, table ROI red outline only on top.
    left_fill = (240, 220, 140, 72)
    left_outline = (250, 210, 40, 220)
    top_fill = (150, 235, 170, 72)
    top_outline = (80, 235, 120, 230)
    right_fill = (165, 230, 255, 72)
    right_outline = (90, 185, 255, 230)
    self_fill = (180, 160, 255, 55)
    self_outline = (170, 120, 245, 225)

    # Lower layer: seat zones
    draw.rectangle((0, 0, g["seat_left_x1"], g["seat_bottom_y1"]), fill=left_fill, outline=left_outline, width=3)
    draw.rectangle((g["seat_left_x1"], 0, g["seat_right_x0"], g["seat_top_y1"]), fill=top_fill, outline=top_outline, width=3)
    draw.rectangle((g["seat_right_x0"], 0, w - 1, g["seat_bottom_y1"]), fill=right_fill, outline=right_outline, width=3)
    draw.rectangle((g["seat_left_x1"], g["seat_top_y1"], g["seat_right_x0"], g["seat_bottom_y1"]), fill=self_fill, outline=self_outline, width=3)

    draw_shadow_text(draw, 8, 8, "left zone")
    draw_shadow_text(draw, g["seat_left_x1"] + 6, 8, "top zone")
    draw_shadow_text(draw, g["seat_right_x0"] + 6, 8, "right zone")
    draw_shadow_text(draw, g["seat_left_x1"] + 6, g["seat_top_y1"] + 6, "self zone")

    # Top layer: table ROI, red outline only.
    draw.rectangle((g["table_x0"], g["table_y0"], g["table_x1"], g["table_y1"]), fill=None, outline=(255, 45, 45, 255), width=5)
    ymin_ratio = g["table_y0"] / max(1, h)
    draw_shadow_text(draw, g["table_x0"] + 6, g["table_y0"] + 6, f"global table candidate range: y_min={ymin_ratio:.2f} h")

    # Bottom info strip (like reference)
    panel_y0 = max(0, h - 112)
    draw.rectangle((0, panel_y0, max(420, int(w * 0.58)), h - 1), fill=(0, 0, 0, 130), outline=(255, 255, 255, 120), width=1)
    draw_shadow_text(draw, 8, panel_y0 + 8, f"image: {w}x{h}")
    draw_shadow_text(draw, 8, panel_y0 + 28, f"candidate x:{g['table_x0']}-{g['table_x1']}, y:{g['table_y0']}-{g['table_y1']}")
    draw_shadow_text(draw, 8, panel_y0 + 48, f"left cx < {g['seat_left_x1']}, cy < {g['seat_bottom_y1']}")
    draw_shadow_text(draw, 8, panel_y0 + 68, f"top {g['seat_left_x1']} <= cx <= {g['seat_right_x0']}, cy < {g['seat_top_y1']}")
    draw_shadow_text(draw, 8, panel_y0 + 88, f"right cx > {g['seat_right_x0']}, cy < {g['seat_bottom_y1']}")
    draw_shadow_text(draw, 8, panel_y0 + 108, f"self {g['seat_left_x1']} <= cx <= {g['seat_right_x0']}, {g['seat_top_y1']} <= cy < {g['seat_bottom_y1']}")

    out = Image.alpha_composite(canvas, overlay).convert("RGB")
    return out


def draw_table_hand_view(img: Image.Image, g: Dict[str, int]) -> Image.Image:
    w, h = img.size
    canvas = img.convert("RGBA")
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    hand_roi_color = (255, 105, 175, 78)
    hand_top_band_color = (255, 65, 65, 42)

    # Fill hand-related zones first.
    draw.rectangle((0, g["hand_roi_y0"], w - 1, g["hand_roi_y1"]), fill=hand_roi_color, outline=(255, 95, 175, 230), width=3)
    draw.rectangle((0, g["hand_top_band_y0"], w - 1, g["hand_top_band_y1"]), fill=hand_top_band_color, outline=(255, 65, 65, 190), width=2)

    y = g["table_hand_split_y"]
    draw.line((0, y, w - 1, y), fill=(255, 255, 255, 235), width=2)

    # Table ROI on top, red outline only (same as first figure).
    draw.rectangle((g["table_x0"], g["table_y0"], g["table_x1"], g["table_y1"]), fill=None, outline=(255, 45, 45, 255), width=5)
    draw_shadow_text(draw, g["table_x0"] + 6, g["table_y0"] + 6, "table ROI")
    draw_legend(
        draw,
        [
            ("table ROI (red, no fill)", (255, 45, 45, 170)),
            ("hand ROI", hand_roi_color),
            ("hand top band", hand_top_band_color),
            ("table_hand_split_y", (255, 255, 255, 200)),
        ],
    )

    out = Image.alpha_composite(canvas, overlay).convert("RGB")
    return out


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Generate table-seat and table-hand zone visualization images.")
    ap.add_argument("--image", required=True, help="Input screenshot path.")
    ap.add_argument(
        "--out",
        default="",
        help="Backward-compatible single output path. Script will derive prefix from this path stem.",
    )
    ap.add_argument(
        "--out-prefix",
        default="",
        help="Output prefix path. Two files will be written: <prefix>_table_seats.png and <prefix>_table_hand.png",
    )
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    image_path = Path(args.image)
    img = load_image(image_path)
    w, h = img.size
    g = zone_geometry(img)

    if args.out_prefix:
        prefix = Path(args.out_prefix)
    elif args.out:
        prefix = Path(args.out).with_suffix("")
    else:
        prefix = image_path.with_suffix("")

    out1 = prefix.parent / f"{prefix.name}_table_seats.png"
    out2 = prefix.parent / f"{prefix.name}_table_hand.png"
    out1.parent.mkdir(parents=True, exist_ok=True)

    draw_table_seats_view(img, g).save(out1)
    draw_table_hand_view(img, g).save(out2)

    print("saved:", out1)
    print("saved:", out2)
    print(
        "zones:",
        {
            "table_roi": [g["table_x0"], g["table_y0"], g["table_x1"], g["table_y1"]],
            "seat_center_zones": {
                "left": [0, 0, g["seat_left_x1"], g["seat_bottom_y1"]],
                "right": [g["seat_right_x0"], 0, w - 1, g["seat_bottom_y1"]],
                "top": [g["seat_left_x1"], 0, g["seat_right_x0"], g["seat_top_y1"]],
                "self": [g["seat_left_x1"], g["seat_top_y1"], g["seat_right_x0"], g["seat_bottom_y1"]],
            },
            "hand_roi": [0, g["hand_roi_y0"], w - 1, g["hand_roi_y1"]],
            "hand_top_band": [0, g["hand_top_band_y0"], w - 1, g["hand_top_band_y1"]],
            "table_hand_split_y": g["table_hand_split_y"],
        },
    )


if __name__ == "__main__":
    main()
