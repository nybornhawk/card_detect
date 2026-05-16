"""
Visualize how table_context_ok computes "full white" and "top white".

Usage:
  python wenbo_visualize_white_context.py \
    --image replay/raw/frame_000068.png \
    --bbox 268,243,294,273 \
    --out later_to_analyse/frame_000068_white_context_vis
"""

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import recognize_card_ranks as r


def boom_red_light_mask(crop_rgb: np.ndarray) -> np.ndarray:
    if crop_rgb.size == 0:
        return np.zeros((0, 0), dtype=bool)
    rr = crop_rgb[:, :, 0]
    gg = crop_rgb[:, :, 1]
    bb = crop_rgb[:, :, 2]
    mx = np.maximum.reduce([rr, gg, bb])
    mn = np.minimum.reduce([rr, gg, bb])
    return (
        (mx > 175)
        & (mn > 145)
        & ((mx - mn) < 60)
        & (rr > 120)
        & (gg > 130)
        & (bb > 135)
        & ((rr - gg) > 10)
        & ((rr - gg) < 50)
        & ((rr - bb) > -4)
        & ((rr - bb) < 35)
    )


def parse_bbox(text: str) -> tuple[int, int, int, int]:
    vals = [int(x.strip()) for x in text.split(",")]
    if len(vals) != 4:
        raise ValueError("bbox must be x0,y0,x1,y1")
    x0, y0, x1, y1 = vals
    if x1 <= x0 or y1 <= y0:
        raise ValueError("bbox must satisfy x1>x0 and y1>y0")
    return x0, y0, x1, y1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--bbox", required=True, help="x0,y0,x1,y1")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    img_path = Path(args.image)
    if not img_path.exists():
        raise FileNotFoundError(f"Image not found: {img_path}")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    x0, y0, x1, y1 = parse_bbox(args.bbox)
    img = np.array(Image.open(img_path).convert("RGB"))
    h, w = img.shape[:2]

    # Same context windows as table_context_ok.
    ctx_x1 = min(w, x1 + r.scaled(28, w))
    ctx_y1 = min(h, y1 + r.scaled(40, w))

    full_crop = img[y0:ctx_y1, x0:ctx_x1]
    top_crop = img[y0:y1, x0:ctx_x1]

    # White masks used by white_context_fraction components.
    full_white_normal = (
        (full_crop[:, :, 0] > 205)
        & (full_crop[:, :, 1] > 205)
        & (full_crop[:, :, 2] > 205)
    )
    full_white_boom = boom_red_light_mask(full_crop)
    top_white_normal = (
        (top_crop[:, :, 0] > 205)
        & (top_crop[:, :, 1] > 205)
        & (top_crop[:, :, 2] > 205)
    )
    top_white_boom = boom_red_light_mask(top_crop)

    # Fractions exactly aligned with white_context_fraction logic.
    full_normal_frac = float(full_white_normal.mean()) if full_white_normal.size else 0.0
    full_boom_frac = float(full_white_boom.mean()) if full_white_boom.size else 0.0
    full_white_frac = max(full_normal_frac, full_boom_frac)

    top_normal_frac = float(top_white_normal.mean()) if top_white_normal.size else 0.0
    top_boom_frac = float(top_white_boom.mean()) if top_white_boom.size else 0.0
    top_white_frac = max(top_normal_frac, top_boom_frac)

    # Denominators / numerators for "area fraction".
    full_area = int(full_crop.shape[0] * full_crop.shape[1])
    full_normal_cnt = int(full_white_normal.sum())
    full_boom_cnt = int(full_white_boom.sum())
    top_area = int(top_crop.shape[0] * top_crop.shape[1])
    top_normal_cnt = int(top_white_normal.sum())
    top_boom_cnt = int(top_white_boom.sum())

    # 1) Global overlay with colored windows.
    overlay = Image.fromarray(img.copy())
    d = ImageDraw.Draw(overlay)

    # Purple: detected card bbox (input bbox).
    d.rectangle((x0, y0, x1, y1), outline=(255, 0, 255), width=3)
    d.text((x0 + 2, max(0, y0 - 16)), "card bbox", fill=(255, 0, 255))

    # Yellow: full context window used by ctx_white_full.
    d.rectangle((x0, y0, ctx_x1, ctx_y1), outline=(255, 210, 0), width=3)
    d.text((x0 + 2, max(0, y0 - 34)), "full white window", fill=(255, 210, 0))

    # Cyan: top context window used by ctx_white_top.
    d.rectangle((x0, y0, ctx_x1, y1), outline=(0, 220, 255), width=2)
    d.text((x0 + 2, y1 + 2), "top white window", fill=(0, 220, 255))

    d.rectangle((0, 0, w, 26), fill=(0, 0, 0))
    d.text(
        (8, 6),
        f"full_white={full_white_frac:.4f}  top_white={top_white_frac:.4f}",
        fill=(255, 255, 255),
    )
    overlay.save(out_dir / "01_overlay_windows.png")

    # 2) Full-window crop with white pixels highlighted.
    full_vis = full_crop.copy()
    # Green: normal white; Orange: boom-red-light white.
    full_vis[full_white_normal] = (
        full_vis[full_white_normal] * 0.25 + np.array([40, 255, 60]) * 0.75
    ).astype(np.uint8)
    full_vis[full_white_boom] = (
        full_vis[full_white_boom] * 0.25 + np.array([255, 150, 40]) * 0.75
    ).astype(np.uint8)
    full_vis_img = Image.fromarray(full_vis).resize(
        (full_crop.shape[1] * 8, full_crop.shape[0] * 8), Image.NEAREST
    )
    df = ImageDraw.Draw(full_vis_img)
    df.rectangle((0, 0, full_vis_img.width - 1, full_vis_img.height - 1), outline=(255, 255, 255), width=2)
    full_vis_img.save(out_dir / "02_full_window_white_pixels.png")

    # 3) Top-window crop with white pixels highlighted.
    top_vis = top_crop.copy()
    top_vis[top_white_normal] = (
        top_vis[top_white_normal] * 0.25 + np.array([40, 255, 60]) * 0.75
    ).astype(np.uint8)
    top_vis[top_white_boom] = (
        top_vis[top_white_boom] * 0.25 + np.array([255, 150, 40]) * 0.75
    ).astype(np.uint8)
    top_vis_img = Image.fromarray(top_vis).resize(
        (top_crop.shape[1] * 8, top_crop.shape[0] * 8), Image.NEAREST
    )
    dt = ImageDraw.Draw(top_vis_img)
    dt.rectangle((0, 0, top_vis_img.width - 1, top_vis_img.height - 1), outline=(255, 255, 255), width=2)
    top_vis_img.save(out_dir / "03_top_window_white_pixels.png")

    readme_lines = [
        "How full white is computed",
        "",
        "Given input card bbox = (x0,y0,x1,y1):",
        "1) full window = img[y0:ctx_y1, x0:ctx_x1], where",
        "   ctx_x1 = min(w, x1 + scaled(28, w))",
        "   ctx_y1 = min(h, y1 + scaled(40, w))",
        "2) full_white = white_context_fraction(full_window)",
        "   white_context_fraction = max(white_card_fraction, white_with_boom_red_light_fraction)",
        "",
        "Important:",
        "- Denominator is FULL WINDOW area, not card bbox area.",
        "- So full white is 'context white ratio', not 'card white ratio'.",
        "",
        f"image={img_path}",
        f"card_bbox=({x0},{y0},{x1},{y1})",
        f"full_window=({x0},{y0},{ctx_x1},{ctx_y1}) area={full_area}",
        f"top_window=({x0},{y0},{ctx_x1},{y1}) area={top_area}",
        "",
        f"full_normal_white_count={full_normal_cnt} / {full_area} => {full_normal_frac:.6f}",
        f"full_boom_white_count={full_boom_cnt} / {full_area} => {full_boom_frac:.6f}",
        f"full_white=max(normal,boom)={full_white_frac:.6f}",
        "",
        f"top_normal_white_count={top_normal_cnt} / {top_area} => {top_normal_frac:.6f}",
        f"top_boom_white_count={top_boom_cnt} / {top_area} => {top_boom_frac:.6f}",
        f"top_white=max(normal,boom)={top_white_frac:.6f}",
    ]
    (out_dir / "README.txt").write_text("\n".join(readme_lines), encoding="utf-8")

    print("saved:", out_dir)


if __name__ == "__main__":
    main()

