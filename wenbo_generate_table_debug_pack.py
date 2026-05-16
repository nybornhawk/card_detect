'''
python wenbo_generate_table_debug_pack.py --image <你的图片路径> --out <输出目录>
python wenbo_generate_table_debug_pack.py --image replay/raw/frame_000043.png --out later_to_analyse/frame_000043_table_debug_pack
'''

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

import recognize_card_ranks as r


def overlay_mask(img: np.ndarray, mask: np.ndarray, color: Tuple[int, int, int], alpha: float = 0.65) -> np.ndarray:
    out = img.astype(np.float32).copy()
    m = mask.astype(bool)
    if m.any():
        c = np.array(color, dtype=np.float32)
        out[m] = out[m] * (1.0 - alpha) + c * alpha
    return np.clip(out, 0, 255).astype(np.uint8)


def save_binary(path: Path, mask: np.ndarray) -> None:
    arr = (mask.astype(np.uint8) * 255)
    Image.fromarray(arr, mode="L").save(path)


def draw_table_roi(draw: ImageDraw.ImageDraw, w: int, h: int) -> Tuple[int, int, int, int]:
    x_min = int(w * 0.11)
    x_max = int(w * 0.89)
    y_min = int(h * 0.22)
    y_max = int(h * 0.46)
    draw.rectangle((x_min, y_min, x_max, y_max), outline=(80, 170, 255), width=2)
    draw.text((x_min + 2, max(0, y_min - 14)), "table ROI", fill=(80, 170, 255))
    return x_min, y_min, x_max, y_max


def comp_matches_detection(comp_bbox: Tuple[int, int, int, int], detections: List[r.DetectResult]) -> bool:
    x0, y0, x1, y1 = comp_bbox
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    for det in detections:
        dx0, dy0, dx1, dy1 = det.bbox
        if dx0 <= cx <= dx1 and dy0 <= cy <= dy1:
            return True
        ix0 = max(x0, dx0)
        iy0 = max(y0, dy0)
        ix1 = min(x1, dx1)
        iy1 = min(y1, dy1)
        if ix1 > ix0 and iy1 > iy0:
            return True
    return False


def draw_legend_bottom_right(
    draw: ImageDraw.ImageDraw,
    img_w: int,
    img_h: int,
    title: str,
    items: Sequence[Tuple[str, Tuple[int, int, int]]],
) -> None:
    box_w = 640
    box_h = 28 + 24 * len(items)
    margin = 12
    box_x0 = max(0, img_w - box_w - margin)
    box_y0 = max(0, img_h - box_h - margin)
    draw.rectangle((box_x0, box_y0, box_x0 + box_w, box_y0 + box_h), fill=(0, 0, 0))
    draw.text((box_x0 + 8, box_y0 + 6), title, fill=(255, 255, 255))
    y = box_y0 + 28
    for label, c in items:
        draw.rectangle((box_x0 + 8, y + 3, box_x0 + 24, y + 19), fill=c)
        draw.rectangle((box_x0 + 8, y + 3, box_x0 + 24, y + 19), outline=(255, 255, 255), width=1)
        draw.text((box_x0 + 32, y + 3), label, fill=(230, 230, 230))
        y += 24


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate table-detection debug pack for one frame.")
    ap.add_argument("--image", required=True, help="Input image path.")
    ap.add_argument("--out", required=True, help="Output directory.")
    ap.add_argument("--templates", default="templates", help="Rank templates directory.")
    ap.add_argument("--negative-templates", default="negative_templates", help="Negative templates directory.")
    args = ap.parse_args()

    image_path = Path(args.image)
    if not image_path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    img = np.array(Image.open(image_path).convert("RGB"))
    h, w = img.shape[:2]

    # 1) white mask + ROI
    white = (img[:, :, 0] > 205) & (img[:, :, 1] > 205) & (img[:, :, 2] > 205)
    white_overlay = overlay_mask(img, white, color=(120, 255, 120), alpha=0.58)
    im1 = Image.fromarray(white_overlay)
    d1 = ImageDraw.Draw(im1)
    x_min, y_min, x_max, y_max = draw_table_roi(d1, w, h)
    im1.save(out_dir / "01_white_mask_with_table_roi.png")

    # 2) global card_zone dilation union
    card_zone = ndi.binary_dilation(white, structure=np.ones((9, 9), dtype=bool))
    card_zone_overlay = overlay_mask(img, card_zone, color=(0, 210, 255), alpha=0.45)
    im2 = Image.fromarray(card_zone_overlay)
    d2 = ImageDraw.Draw(im2)
    draw_table_roi(d2, w, h)
    im2.save(out_dir / "02_global_card_zone_dilation_union.png")

    # 3) text mask near cards (m0) overlay
    m0 = r.build_text_mask_near_cards(img).astype(bool)
    m0_overlay = overlay_mask(img, m0, color=(255, 80, 80), alpha=0.70)
    im3 = Image.fromarray(m0_overlay)
    d3 = ImageDraw.Draw(im3)
    draw_table_roi(d3, w, h)
    im3.save(out_dir / "03_text_mask_near_cards_overlay.png")

    # 4) binary m0
    save_binary(out_dir / "04_text_mask_near_cards_binary.png", m0)

    # 5) full cleanup binaries
    m1, removed_prompt = r.suppress_action_prompt_buttons(m0.astype(np.uint8), img, return_removed=True)
    m2 = r.suppress_right_jiabei_button(m1, img)
    m3 = r.suppress_thin_horizontal_bridges(m2)
    save_binary(out_dir / "05a_after_prompt_button_suppression_binary.png", m1.astype(bool))
    save_binary(out_dir / "05b_removed_prompt_delta_binary.png", removed_prompt.astype(bool))
    save_binary(out_dir / "05c_after_right_jiabei_suppression_binary.png", m2.astype(bool))
    save_binary(out_dir / "05d_after_thin_bridge_suppression_binary_m3.png", m3.astype(bool))

    # 6) connected components visuals on m3
    m3b = m3.astype(bool)
    labels, n = ndi.label(m3b)
    objs = ndi.find_objects(labels)

    rng = np.random.default_rng(43)
    palette = rng.integers(40, 255, size=(n + 1, 3), dtype=np.uint8)
    palette[0] = np.array([0, 0, 0], dtype=np.uint8)
    label_rgb = palette[labels]
    Image.fromarray(label_rgb, mode="RGB").save(out_dir / "06a_m3_connected_components_colored.png")

    overlay = img.astype(np.float32).copy()
    mask = labels > 0
    overlay[mask] = overlay[mask] * 0.35 + label_rgb[mask].astype(np.float32) * 0.65
    overlay = np.clip(overlay, 0, 255).astype(np.uint8)
    im6b = Image.fromarray(overlay)
    d6b = ImageDraw.Draw(im6b)
    draw_table_roi(d6b, w, h)

    components: List[Tuple[int, int, int, int, int, int, int, int]] = []
    for cid in range(1, n + 1):
        sl = objs[cid - 1]
        if sl is None:
            continue
        y0, y1 = sl[0].start, sl[0].stop
        x0, x1 = sl[1].start, sl[1].stop
        area = int((labels[sl] == cid).sum())
        bw = x1 - x0
        bh = y1 - y0
        components.append((cid, x0, y0, x1, y1, bw, bh, area))
        d6b.rectangle((x0, y0, x1, y1), outline=(255, 255, 255), width=1)
        d6b.text((x0 + 1, max(0, y0 - 11)), f"#{cid}", fill=(255, 255, 255))

    im6b.save(out_dir / "06b_m3_components_bbox_id_overlay.png")

    # 7) shape-gate reason mapping + csv + readme
    min_bw = max(8, r.scaled(10, w))
    max_bw = max(min_bw + 1, r.scaled(32, w))
    min_bh = max(16, r.scaled(24, w))
    max_bh = max(min_bh + 1, r.scaled(38, w))
    min_area = max(60, r.scaled(80, w))
    center_self_x_min = int(w * 0.40)
    center_self_x_max = int(w * 0.60)

    roi_components: List[Tuple[int, int, int, int, int, int, int, int]] = []
    for cid, x0, y0, x1, y1, bw, bh, area in components:
        cx = (x0 + x1) / 2.0
        allow_center_self_joker_fragment = (
            y_max < y0 <= int(h * 0.53)
            and center_self_x_min <= cx <= center_self_x_max
            and bw <= max(22, r.scaled(24, w))
            and bh <= max(42, r.scaled(44, w))
        )
        if y0 < y_min or (y0 > y_max and not allow_center_self_joker_fragment) or x0 < x_min or x1 > x_max:
            continue
        roi_components.append((cid, x0, y0, x1, y1, bw, bh, area))

    rows: List[Dict[str, object]] = []
    for cid, x0, y0, x1, y1, bw, bh, area in roi_components:
        reasons: List[str] = []
        if bw < min_bw:
            reasons.append(f"bw<{min_bw}")
        if bw > max_bw:
            reasons.append(f"bw>{max_bw}")
        if bh < min_bh:
            reasons.append(f"bh<{min_bh}")
        if bh > max_bh:
            reasons.append(f"bh>{max_bh}")
        if area < min_area:
            reasons.append(f"area<{min_area}")

        rows.append(
            {
                "cid": cid,
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y1,
                "bw": bw,
                "bh": bh,
                "area": area,
                "shape_pass": len(reasons) == 0,
                "drop_reasons": ";".join(reasons) if reasons else "PASS",
            }
        )

    csv_path = out_dir / "07_shape_gate_component_reasons.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        fieldnames = ["cid", "x0", "y0", "x1", "y1", "bw", "bh", "area", "shape_pass", "drop_reasons"]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in sorted(rows, key=lambda d: int(d["cid"])):
            writer.writerow(row)

    color_map = {
        "PASS": (70, 220, 100),
        f"bw<{min_bw};bh<{min_bh};area<{min_area}": (255, 80, 80),
        f"bh<{min_bh};area<{min_area}": (255, 165, 60),
        f"bh<{min_bh}": (80, 170, 255),
        f"bw>{max_bw}": (180, 100, 255),
        f"bw>{max_bw};bh<{min_bh};area<{min_area}": (220, 150, 70),
    }

    def color_for(reason: str) -> Tuple[int, int, int]:
        return color_map.get(reason, (255, 255, 255))

    # 7a all components pass+drop
    base7a = img.astype(np.float32).copy()
    for row in rows:
        x0 = int(row["x0"])
        y0 = int(row["y0"])
        x1 = int(row["x1"])
        y1 = int(row["y1"])
        c = np.array(color_for(str(row["drop_reasons"])), dtype=np.float32)
        base7a[y0:y1, x0:x1] = base7a[y0:y1, x0:x1] * 0.45 + c * 0.55
    img7a = np.clip(base7a, 0, 255).astype(np.uint8)
    im7a = Image.fromarray(img7a)
    d7a = ImageDraw.Draw(im7a)
    draw_table_roi(d7a, w, h)
    for row in rows:
        x0 = int(row["x0"])
        y0 = int(row["y0"])
        x1 = int(row["x1"])
        y1 = int(row["y1"])
        cid = int(row["cid"])
        c = color_for(str(row["drop_reasons"]))
        d7a.rectangle((x0, y0, x1, y1), outline=c, width=2)
        d7a.text((x0 + 1, max(0, y0 - 12)), f"#{cid}", fill=c)

    legend_all = [
        ("PASS (shape gate pass)", color_map["PASS"]),
        (f"drop: bw<{min_bw};bh<{min_bh};area<{min_area}", color_map[f"bw<{min_bw};bh<{min_bh};area<{min_area}"]),
        (f"drop: bh<{min_bh};area<{min_area}", color_map[f"bh<{min_bh};area<{min_area}"]),
        (f"drop: bh<{min_bh}", color_map[f"bh<{min_bh}"]),
        (f"drop: bw>{max_bw}", color_map[f"bw>{max_bw}"]),
        (f"drop: bw>{max_bw};bh<{min_bh};area<{min_area}", color_map[f"bw>{max_bw};bh<{min_bh};area<{min_area}"]),
    ]
    draw_legend_bottom_right(d7a, w, h, "Shape-gate reason colors", legend_all)
    im7a.save(out_dir / "07a_shape_gate_reasons_overlay_all.png")

    # 7b dropped only
    base7b = img.astype(np.float32).copy()
    dropped_rows = [row for row in rows if not bool(row["shape_pass"])]
    for row in dropped_rows:
        x0 = int(row["x0"])
        y0 = int(row["y0"])
        x1 = int(row["x1"])
        y1 = int(row["y1"])
        c = np.array(color_for(str(row["drop_reasons"])), dtype=np.float32)
        base7b[y0:y1, x0:x1] = base7b[y0:y1, x0:x1] * 0.35 + c * 0.65
    img7b = np.clip(base7b, 0, 255).astype(np.uint8)
    im7b = Image.fromarray(img7b)
    d7b = ImageDraw.Draw(im7b)
    draw_table_roi(d7b, w, h)
    for row in dropped_rows:
        x0 = int(row["x0"])
        y0 = int(row["y0"])
        x1 = int(row["x1"])
        y1 = int(row["y1"])
        cid = int(row["cid"])
        c = color_for(str(row["drop_reasons"]))
        d7b.rectangle((x0, y0, x1, y1), outline=c, width=2)
        d7b.text((x0 + 1, max(0, y0 - 12)), f"#{cid}", fill=c)
    draw_legend_bottom_right(d7b, w, h, "Dropped components only", legend_all[1:])
    im7b.save(out_dir / "07b_shape_gate_reasons_overlay_dropped_only.png")

    # README_about_drop
    reason_counts: Dict[str, int] = {}
    combo_counts: Dict[str, int] = {}
    for row in dropped_rows:
        combo = str(row["drop_reasons"])
        combo_counts[combo] = combo_counts.get(combo, 0) + 1
        for reason in combo.split(";"):
            reason_counts[reason] = reason_counts.get(reason, 0) + 1

    readme_lines = [
        "Drop Reason Summary",
        "",
        f"image={image_path}",
        f"table_roi=(x:{x_min}-{x_max}, y:{y_min}-{y_max})",
        f"roi_components={len(rows)}",
        f"shape_pass={len(rows) - len(dropped_rows)}",
        f"shape_drop={len(dropped_rows)}",
        "",
        f"thresholds: min_bw={min_bw}, max_bw={max_bw}, min_bh={min_bh}, max_bh={max_bh}, min_area={min_area}",
        "",
        "Color mapping:",
    ]
    for label, _ in legend_all:
        readme_lines.append(f"- {label}")
    readme_lines.extend(["", "Drop reason frequency:"])
    for k, v in sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        readme_lines.append(f"- {k}: {v}")
    readme_lines.extend(["", "Drop reason combination frequency:"])
    for k, v in sorted(combo_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        readme_lines.append(f"- {k}: {v}")
    readme_lines.extend(["", "Dropped components detail:"])
    for row in sorted(dropped_rows, key=lambda d: int(d["cid"])):
        readme_lines.append(
            f"- cid={row['cid']}, bbox=({row['x0']},{row['y0']},{row['x1']},{row['y1']}), "
            f"bw={row['bw']}, bh={row['bh']}, area={row['area']}, reasons={row['drop_reasons']}"
        )

    (out_dir / "README_about_drop.txt").write_text("\n".join(readme_lines), encoding="utf-8")

    # 8) final dets back-label pos/neg on ROI components
    templates = r.load_templates(Path(args.templates))
    negatives = r.load_negative_templates(Path(args.negative_templates))
    final_dets = r.detect_table_ranks(img, templates, negative_templates=negatives)

    base8 = overlay_mask(img, m3b, color=(255, 210, 80), alpha=0.68)
    im8 = Image.fromarray(base8)
    d8 = ImageDraw.Draw(im8)
    draw_table_roi(d8, w, h)

    for row in rows:
        bbox = (int(row["x0"]), int(row["y0"]), int(row["x1"]), int(row["y1"]))
        is_pos = comp_matches_detection(bbox, final_dets)
        color = (0, 220, 80) if is_pos else (255, 80, 80)
        label = "pos" if is_pos else "neg"
        d8.rectangle(bbox, outline=color, width=2)
        if is_pos:
            # Keep POS label below bbox to avoid overlapping yellow rank text above dets.
            pos_y = bbox[1] + 2
            if pos_y > h - 12:
                pos_y = max(0, bbox[1] - 12)
            d8.text((bbox[0] + 1, pos_y), f"#{row['cid']}", fill=color)
        else:
            d8.text((bbox[0] + 1, max(0, bbox[1] - 12)), f"#{row['cid']} {label}", fill=color)

    for det in final_dets:
        x0, y0, x1, y1 = det.bbox
        d8.rectangle((x0, y0, x1, y1), outline=(255, 230, 30), width=2)
        d8.text((x0 + 1, max(0, y0 - 14)), f"{det.rank}:{det.score:.2f}", fill=(255, 230, 30))

    draw_legend_bottom_right(
        d8,
        w,
        h,
        "ROI components vs final dets",
        [
            ("pos (matched final det)", (0, 220, 80)),
            ("neg (not matched)", (255, 80, 80)),
            ("final det bbox + rank", (255, 230, 30)),
        ],
    )
    im8.save(out_dir / "08_pos_neg_and_final_dets_overlay.png")

    # 9) all matched components (pos by overlap/center-hit) + final dets
    base9 = overlay_mask(img, m3b, color=(255, 210, 80), alpha=0.55)
    im9 = Image.fromarray(base9)
    d9 = ImageDraw.Draw(im9)
    draw_table_roi(d9, w, h)

    pos_rows: List[Dict[str, object]] = []
    for row in rows:
        bbox = (int(row["x0"]), int(row["y0"]), int(row["x1"]), int(row["y1"]))
        is_pos = comp_matches_detection(bbox, final_dets)
        if is_pos:
            pos_rows.append(row)

    # Assign a distinct color per POS component (avoid yellow reserved for final dets).
    pos_palette: List[Tuple[int, int, int]] = [
        (0, 220, 80),
        (80, 170, 255),
        (255, 80, 80),
        (180, 100, 255),
        (255, 165, 60),
        (60, 220, 220),
        (255, 110, 190),
        (120, 220, 120),
        (255, 120, 40),
        (120, 160, 255),
        (255, 90, 140),
        (90, 230, 150),
    ]
    pos_rows_sorted = sorted(pos_rows, key=lambda d: int(d["cid"]))
    pos_color_map: Dict[int, Tuple[int, int, int]] = {}
    for idx, row in enumerate(pos_rows_sorted):
        cid = int(row["cid"])
        pos_color_map[cid] = pos_palette[idx % len(pos_palette)]

    for row in pos_rows_sorted:
        bbox = (int(row["x0"]), int(row["y0"]), int(row["x1"]), int(row["y1"]))
        cid = int(row["cid"])
        d9.rectangle(bbox, outline=pos_color_map[cid], width=2)

    for det in final_dets:
        x0, y0, x1, y1 = det.bbox
        d9.rectangle((x0, y0, x1, y1), outline=(255, 230, 30), width=2)
        d9.text((x0 + 1, max(0, y0 - 14)), f"{det.rank}:{det.score:.2f}", fill=(255, 230, 30))

    pos_legend_items: List[Tuple[str, Tuple[int, int, int]]] = [
        (f"pos #{int(row['cid'])}", pos_color_map[int(row["cid"])]) for row in pos_rows_sorted
    ]
    pos_legend_items.append(("final det bbox + rank", (255, 230, 30)))
    draw_legend_bottom_right(
        d9,
        w,
        h,
        "All matched components + final dets",
        pos_legend_items,
    )
    im9.save(out_dir / "09_all_matched_components_vs_final_dets.png")

    # 10) strict: shape-pass AND matched-final-det components + final dets
    base10 = overlay_mask(img, m3b, color=(255, 210, 80), alpha=0.55)
    im10 = Image.fromarray(base10)
    d10 = ImageDraw.Draw(im10)
    draw_table_roi(d10, w, h)

    strict_rows: List[Dict[str, object]] = []
    for row in rows:
        bbox = (int(row["x0"]), int(row["y0"]), int(row["x1"]), int(row["y1"]))
        is_matched = comp_matches_detection(bbox, final_dets)
        is_shape_pass = bool(row["shape_pass"])
        if is_matched and is_shape_pass:
            strict_rows.append(row)

    strict_rows_sorted = sorted(strict_rows, key=lambda d: int(d["cid"]))
    strict_color_map: Dict[int, Tuple[int, int, int]] = {}
    for idx, row in enumerate(strict_rows_sorted):
        cid = int(row["cid"])
        strict_color_map[cid] = pos_palette[idx % len(pos_palette)]

    def comp_matches_single_det(
        comp_bbox: Tuple[int, int, int, int], det_bbox: Tuple[int, int, int, int]
    ) -> bool:
        x0, y0, x1, y1 = comp_bbox
        dx0, dy0, dx1, dy1 = det_bbox
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        if dx0 <= cx <= dx1 and dy0 <= cy <= dy1:
            return True
        ix0 = max(x0, dx0)
        iy0 = max(y0, dy0)
        ix1 = min(x1, dx1)
        iy1 = min(y1, dy1)
        return ix1 > ix0 and iy1 > iy0

    for row in strict_rows_sorted:
        bbox = (int(row["x0"]), int(row["y0"]), int(row["x1"]), int(row["y1"]))
        cid = int(row["cid"])
        d10.rectangle(bbox, outline=strict_color_map[cid], width=2)
        # Put shape-pass component id on the right side of the box.
        label_x = bbox[2] + 2
        if label_x > w - 36:
            label_x = max(0, bbox[0] - 34)
        label_y = max(0, min(h - 12, bbox[1]))
        d10.text((label_x, label_y), f"#{cid}", fill=strict_color_map[cid])

    for det in final_dets:
        x0, y0, x1, y1 = det.bbox
        d10.rectangle((x0, y0, x1, y1), outline=(255, 230, 30), width=2)
        strict_matched_ids: List[int] = []
        for row in strict_rows_sorted:
            comp_bbox = (int(row["x0"]), int(row["y0"]), int(row["x1"]), int(row["y1"]))
            if comp_matches_single_det(comp_bbox, det.bbox):
                strict_matched_ids.append(int(row["cid"]))

        all_matched_ids: List[int] = []
        for row in rows:
            comp_bbox = (int(row["x0"]), int(row["y0"]), int(row["x1"]), int(row["y1"]))
            if comp_matches_single_det(comp_bbox, det.bbox):
                all_matched_ids.append(int(row["cid"]))

        strict_suffix = "/".join(str(x) for x in sorted(set(strict_matched_ids))) if strict_matched_ids else "NA"
        all_suffix = "/".join(str(x) for x in sorted(set(all_matched_ids))) if all_matched_ids else "NA"
        d10.text(
            (x0 + 1, max(0, y0 - 14)),
            f"{det.rank}:{det.score:.2f} sp#{strict_suffix} all#{all_suffix}",
            fill=(255, 230, 30),
        )

    strict_legend_items: List[Tuple[str, Tuple[int, int, int]]] = [
        (f"shape-pass + matched pos #{int(row['cid'])}", strict_color_map[int(row["cid"])])
        for row in strict_rows_sorted
    ]
    strict_legend_items.append(("final det bbox + rank", (255, 230, 30)))
    draw_legend_bottom_right(
        d10,
        w,
        h,
        "Strict pass components + final dets",
        strict_legend_items,
    )
    im10.save(out_dir / "10_shape_pass_matched_components_vs_final_dets.png")

    # global readme
    summary = [
        "Table Debug Pack Outputs",
        "",
        f"image={image_path}",
        f"size={w}x{h}",
        "",
        "1) 01_white_mask_with_table_roi.png",
        "2) 02_global_card_zone_dilation_union.png",
        "3) 03_text_mask_near_cards_overlay.png",
        "4) 04_text_mask_near_cards_binary.png",
        "5) 05a/05b/05c/05d cleanup binary masks",
        "6) 06a/06b connected components views",
        "7) 07a/07b reason-color views + 07_shape_gate_component_reasons.csv + README_about_drop.txt",
        "8) 08_pos_neg_and_final_dets_overlay.png",
        "9) 09_all_matched_components_vs_final_dets.png",
        "10) 10_shape_pass_matched_components_vs_final_dets.png",
        "",
        f"m3_connected_components_total={n}",
        f"roi_components={len(rows)}",
        f"shape_pass={len(rows)-len(dropped_rows)}",
        f"shape_drop={len(dropped_rows)}",
        f"final_dets={len(final_dets)}",
        f"strict_shape_pass_and_matched={len(strict_rows_sorted)}",
    ]
    (out_dir / "README.txt").write_text("\n".join(summary), encoding="utf-8")

    print(f"saved: {out_dir}")


if __name__ == "__main__":
    main()
