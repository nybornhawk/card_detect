from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

import recognize_card_ranks as r


def overlay_mask(img: np.ndarray, mask: np.ndarray, color=(255, 80, 80), alpha=0.65) -> np.ndarray:
    out = img.astype(np.float32).copy()
    m = mask.astype(bool)
    if m.any():
        c = np.array(color, dtype=np.float32)
        out[m] = out[m] * (1.0 - alpha) + c * alpha
    return np.clip(out, 0, 255).astype(np.uint8)


def draw_cross(draw: ImageDraw.ImageDraw, x: int, y: int, color=(255, 255, 0), r0: int = 8) -> None:
    draw.line((x - r0, y, x + r0, y), fill=color, width=2)
    draw.line((x, y - r0, x, y + r0), fill=color, width=2)


def save_img(path: Path, arr: np.ndarray) -> None:
    Image.fromarray(arr).save(path)


def add_mask_contour(base: np.ndarray, mask: np.ndarray, color: Tuple[int, int, int]) -> np.ndarray:
    out = base.copy()
    m = mask.astype(bool)
    if not m.any():
        return out
    eroded = ndi.binary_erosion(m, structure=np.ones((3, 3), dtype=bool))
    contour = m & (~eroded)
    out[contour] = np.array(color, dtype=np.uint8)
    return out


def overlay_layers_with_legend(
    img: np.ndarray,
    layers: Sequence[Tuple[str, np.ndarray, Tuple[int, int, int], float]],
    title: str,
) -> np.ndarray:
    out = img.astype(np.float32).copy()
    for _, mask, color, alpha in layers:
        m = mask.astype(bool)
        if not m.any():
            continue
        c = np.array(color, dtype=np.float32)
        out[m] = out[m] * (1.0 - alpha) + c * alpha
    merged = np.clip(out, 0, 255).astype(np.uint8)

    for _, mask, color, _ in layers:
        merged = add_mask_contour(merged, mask, color)

    im = Image.fromarray(merged)
    d = ImageDraw.Draw(im)
    d.rectangle((8, 8, 560, 34 + 24 * (len(layers) + 1)), fill=(0, 0, 0))
    d.text((16, 12), title, fill=(255, 255, 255))
    y = 36
    for name, _, color, _ in layers:
        d.rectangle((16, y, 36, y + 16), fill=color)
        d.rectangle((16, y, 36, y + 16), outline=(255, 255, 255), width=1)
        d.text((44, y), name, fill=(255, 255, 255))
        y += 24
    return np.array(im)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default="replay/raw/frame_000043.png")
    ap.add_argument("--out", default="later_to_analyse/first_white_step_demo")
    ap.add_argument(
        "--first-white-scope",
        default="global",
        choices=["global", "table_roi"],
        help="Choose first white pixel from full image or from table ROI.",
    )
    args = ap.parse_args()

    img_path = Path(args.image)
    if not img_path.exists():
        raise FileNotFoundError(img_path)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    img = np.array(Image.open(img_path).convert("RGB"))
    h, w = img.shape[:2]

    rr = img[:, :, 0]
    gg = img[:, :, 1]
    bb = img[:, :, 2]

    # Step A: white mask used by build_text_mask_near_cards.
    white = (rr > 205) & (gg > 205) & (bb > 205)
    # Same table candidate ROI used in detect_table_ranks.
    roi_y_min = int(h * 0.22)
    roi_y_max = int(h * 0.46)
    roi_x_min = int(w * 0.11)
    roi_x_max = int(w * 0.89)
    table_roi_mask = np.zeros_like(white, dtype=bool)
    table_roi_mask[roi_y_min:roi_y_max, roi_x_min:roi_x_max] = True

    if args.first_white_scope == "table_roi":
        scoped_white = white & table_roi_mask
    else:
        scoped_white = white

    ys, xs = np.where(scoped_white)
    if xs.size == 0:
        raise RuntimeError(
            f"No white pixel found in scope={args.first_white_scope} under threshold r/g/b > 205"
        )

    # "first white pixel" in row-major order under selected scope.
    first_y = int(ys[0])
    first_x = int(xs[0])

    # Step B: single-point 9x9 dilation demo.
    single = np.zeros_like(white, dtype=bool)
    single[first_y, first_x] = True
    single_dilated = ndi.binary_dilation(single, structure=np.ones((9, 9), dtype=bool))

    # Step C: global card_zone (all white points dilated by 9x9 and unioned).
    card_zone = ndi.binary_dilation(white, structure=np.ones((9, 9), dtype=bool))

    # Step D: m0 from build_text_mask_near_cards formula.
    mx = np.maximum.reduce([rr, gg, bb])
    mn = np.minimum.reduce([rr, gg, bb])
    black = (mx < 170) & ((mx - mn) < 65)
    red = (rr > 110) & ((rr - gg) > 16) & ((rr - bb) > 14) & (mx < 245)
    m0 = (black | red) & card_zone
    m0 = ndi.binary_opening(m0, structure=np.ones((2, 2)))
    m0 = ndi.binary_closing(m0, structure=np.ones((2, 2)))

    # Step E/F/G: later cleanup stages in detect_table_ranks.
    m1, removed_prompt = r.suppress_action_prompt_buttons(m0.astype(np.uint8), img, return_removed=True)
    m2 = r.suppress_right_jiabei_button(m1, img)
    m3 = r.suppress_thin_horizontal_bridges(m2)

    # Save main step visuals.
    base = Image.fromarray(img.copy())
    d = ImageDraw.Draw(base)
    draw_cross(d, first_x, first_y)
    d.text(
        (first_x + 10, max(0, first_y - 20)),
        f"first white[{args.first_white_scope}]=({first_x},{first_y})",
        fill=(255, 255, 0),
    )
    base.save(out_dir / "01_original_with_first_white_pixel.png")

    white_overlay = overlay_mask(img, white, color=(120, 255, 120), alpha=0.58)
    im = Image.fromarray(white_overlay)
    d = ImageDraw.Draw(im)
    draw_cross(d, first_x, first_y)
    d.text((first_x + 10, max(0, first_y - 20)), "white mask", fill=(255, 255, 0))
    im.save(out_dir / "02_white_mask_rgt205_ggt205_bgt205.png")

    single_overlay = overlay_mask(img, single_dilated, color=(0, 210, 255), alpha=0.70)
    im = Image.fromarray(single_overlay)
    d = ImageDraw.Draw(im)
    draw_cross(d, first_x, first_y)
    # draw exact 9x9 box around center point
    x0 = max(0, first_x - 4)
    y0 = max(0, first_y - 4)
    x1 = min(w - 1, first_x + 4)
    y1 = min(h - 1, first_y + 4)
    d.rectangle((x0, y0, x1, y1), outline=(255, 255, 255), width=2)
    d.text((first_x + 10, max(0, first_y - 20)), "single-point 9x9 dilation", fill=(255, 255, 0))
    im.save(out_dir / "03_single_point_dilation_9x9_overlay.png")

    card_zone_overlay = overlay_mask(img, card_zone, color=(0, 210, 255), alpha=0.45)
    im = Image.fromarray(card_zone_overlay)
    d = ImageDraw.Draw(im)
    draw_cross(d, first_x, first_y)
    d.text((first_x + 10, max(0, first_y - 20)), "card_zone = dilation(all white)", fill=(255, 255, 0))
    im.save(out_dir / "04_global_card_zone_dilation_union.png")

    m0_overlay = overlay_mask(img, m0, color=(255, 80, 80), alpha=0.70)
    save_img(out_dir / "05_m0_text_mask_build_text_mask_near_cards.png", m0_overlay)

    m1_overlay = overlay_mask(img, m1.astype(bool), color=(255, 170, 70), alpha=0.68)
    save_img(out_dir / "06_m1_after_prompt_button_suppression.png", m1_overlay)

    removed_overlay = overlay_mask(img, removed_prompt.astype(bool), color=(220, 80, 255), alpha=0.75)
    save_img(out_dir / "07_prompt_removed_delta.png", removed_overlay)

    m2_overlay = overlay_mask(img, m2.astype(bool), color=(120, 255, 60), alpha=0.68)
    save_img(out_dir / "08_m2_after_right_jiabei_suppression.png", m2_overlay)

    m3_overlay = overlay_mask(img, m3.astype(bool), color=(255, 220, 60), alpha=0.68)
    save_img(out_dir / "09_m3_after_thin_bridge_suppression.png", m3_overlay)

    # Zoom patch around first white pixel for easier understanding.
    pad = 30
    zx0 = max(0, first_x - pad)
    zy0 = max(0, first_y - pad)
    zx1 = min(w, first_x + pad + 1)
    zy1 = min(h, first_y + pad + 1)

    zoom_src = img[zy0:zy1, zx0:zx1]
    zoom_single = single_dilated[zy0:zy1, zx0:zx1]
    zoom_card = card_zone[zy0:zy1, zx0:zx1]

    z1 = Image.fromarray(overlay_mask(zoom_src, zoom_single, color=(0, 210, 255), alpha=0.75)).resize((480, 480), Image.NEAREST)
    d1 = ImageDraw.Draw(z1)
    d1.text((8, 8), "zoom: single-point dilation", fill=(255, 255, 0))
    z1.save(out_dir / "10_zoom_single_point_dilation.png")

    z2 = Image.fromarray(overlay_mask(zoom_src, zoom_card, color=(0, 210, 255), alpha=0.55)).resize((480, 480), Image.NEAREST)
    d2 = ImageDraw.Draw(z2)
    d2.text((8, 8), "zoom: global card_zone", fill=(255, 255, 0))
    z2.save(out_dir / "11_zoom_global_card_zone.png")

    layers = [
        ("table ROI", table_roi_mask, (80, 170, 255), 0.18),
        ("white", white, (120, 255, 120), 0.25),
        ("global card_zone", card_zone, (0, 210, 255), 0.20),
        ("m0 build_text_mask", m0, (255, 80, 80), 0.62),
        ("m1 prompt-suppressed", m1.astype(bool), (255, 170, 70), 0.50),
        ("m2 jiabei-suppressed", m2.astype(bool), (120, 255, 60), 0.40),
        ("m3 thin-bridge-suppressed", m3.astype(bool), (255, 220, 60), 0.30),
    ]
    multi = overlay_layers_with_legend(img, layers, "Mask Layers (all in one)")
    im_multi = Image.fromarray(multi)
    d_multi = ImageDraw.Draw(im_multi)
    draw_cross(d_multi, first_x, first_y)
    d_multi.text((first_x + 10, max(0, first_y - 20)), f"first white=({first_x},{first_y})", fill=(255, 255, 0))
    im_multi.save(out_dir / "12_multilayer_overlay_with_legend.png")

    readme = [
        "First-White-Pixel Step Demo",
        "",
        f"image={img_path}",
        f"image_size={w}x{h}",
        f"first_white_scope={args.first_white_scope}",
        f"first_white_pixel=(x={first_x}, y={first_y})",
        f"table_roi=(x:{roi_x_min}-{roi_x_max}, y:{roi_y_min}-{roi_y_max})",
        "",
        "Pipeline:",
        "1) white = (r>205)&(g>205)&(b>205)",
        "2) single-point dilation demo: dilate(mask with only first white pixel)",
        "3) global card_zone = dilate(white, 9x9)",
        "4) m0 = (black|red) & card_zone",
        "5) m1 = suppress_action_prompt_buttons(m0)",
        "6) m2 = suppress_right_jiabei_button(m1)",
        "7) m3 = suppress_thin_horizontal_bridges(m2)",
        "8) 12_multilayer_overlay_with_legend.png: all masks in different colors",
        "",
        f"white_sum={int(white.sum())}",
        f"single_dilated_sum={int(single_dilated.sum())}",
        f"card_zone_sum={int(card_zone.sum())}",
        f"m0_sum={int(m0.sum())}",
        f"m1_sum={int(m1.sum())}",
        f"removed_prompt_sum={int(removed_prompt.sum())}",
        f"m2_sum={int(m2.sum())}",
        f"m3_sum={int(m3.sum())}",
    ]
    (out_dir / "README.txt").write_text("\n".join(readme), encoding="utf-8")

    print("saved:", out_dir)


if __name__ == "__main__":
    main()
