#!/usr/bin/env python3
"""
Recognize card ranks from Tencent Guandan screenshots.

Usage:
  python recognize_card_ranks.py --image card1.png
  python recognize_card_ranks.py --image card1.png --debug-out debug_result.png
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi


REFERENCE_W = 1125
REFERENCE_H = 699

# Fixed window on card top-left used for both template extraction and inference.
RANK_WIN_W = 34
RANK_WIN_H = 46

# Bootstrap seeds from the provided screenshot style.
# start-seed is (rank, card_left_edge_x, card_top_y)
BOOTSTRAP_START_SEEDS = [
    ("K", 438, 429),
    ("K", 438, 471),
    ("K", 438, 513),
    ("Q", 520, 429),
    ("Q", 520, 471),
    ("Q", 520, 513),
    ("J", 602, 513),
    ("8", 683, 471),
    ("8", 683, 513),
    ("10", 765, 387),
    ("9", 765, 429),
    ("8", 765, 471),
    ("7", 765, 513),
    ("JOKER", 274, 513),
    ("JOKER", 356, 513),
]

# bbox-seed is (rank, x0, y0, x1, y1)
BOOTSTRAP_BBOX_SEEDS = [
    ("3", 827, 240, 844, 268),
    ("3", 861, 240, 878, 268),
    ("5", 894, 241, 911, 268),
    ("5", 466, 273, 484, 301),
    ("6", 500, 273, 518, 301),
    ("9", 601, 273, 619, 301),
]


@dataclass
class DetectResult:
    rank: str
    score: float
    bbox: Tuple[int, int, int, int]


def load_rgb(path: Path) -> np.ndarray:
    return np.array(Image.open(path).convert("RGB"))


def save_mask(path: Path, mask: np.ndarray) -> None:
    img = Image.fromarray((mask.astype(np.uint8) * 255), mode="L")
    img.save(path)


def ensure_uint8_binary(mask: np.ndarray) -> np.ndarray:
    return (mask > 0).astype(np.uint8)


def extract_foreground_mask(crop_rgb: np.ndarray) -> np.ndarray | None:
    if crop_rgb.size == 0:
        return None
    r = crop_rgb[:, :, 0]
    g = crop_rgb[:, :, 1]
    b = crop_rgb[:, :, 2]
    mx = np.maximum.reduce([r, g, b])
    mn = np.minimum.reduce([r, g, b])

    # Black-ish ink and red-ish ink on white cards.
    black = (mx < 170) & ((mx - mn) < 65)
    red = (r > 85) & ((r - g) > 8) & ((r - b) > 8)
    fg = black | red
    fg = ndi.binary_opening(fg, structure=np.ones((2, 2)))
    fg = ndi.binary_closing(fg, structure=np.ones((2, 2)))
    fg = ndi.binary_fill_holes(fg)

    ys, xs = np.where(fg)
    if xs.size == 0:
        return None
    fg = fg[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    return ensure_uint8_binary(fg)


def normalize_mask(mask: np.ndarray, out_w: int = 48, out_h: int = 64) -> np.ndarray:
    img = Image.fromarray((ensure_uint8_binary(mask) * 255), mode="L")
    img = img.resize((out_w, out_h), Image.Resampling.NEAREST)
    arr = np.array(img)
    return ensure_uint8_binary(arr > 127)


def iou_score(a: np.ndarray, b: np.ndarray) -> float:
    a = a.astype(bool)
    b = b.astype(bool)
    inter = np.logical_and(a, b).sum()
    union = np.logical_or(a, b).sum()
    if union == 0:
        return 0.0
    return float(inter / union)


def scaled(value: int, width: int) -> int:
    return max(1, int(round(value * (width / REFERENCE_W))))


def bootstrap_templates(reference_image: Path, template_dir: Path) -> None:
    img = load_rgb(reference_image)
    h, w = img.shape[:2]
    sx = w / REFERENCE_W
    sy = h / REFERENCE_H

    template_dir.mkdir(parents=True, exist_ok=True)
    index = defaultdict(int)

    for rank, edge_x, top_y in BOOTSTRAP_START_SEEDS:
        x0 = int(round((edge_x + 2) * sx))
        y0 = int(round((top_y + 2) * sy))
        x1 = min(w, x0 + int(round(RANK_WIN_W * sx)))
        y1 = min(h, y0 + int(round(RANK_WIN_H * sy)))
        fg = extract_foreground_mask(img[y0:y1, x0:x1])
        if fg is None:
            continue
        index[rank] += 1
        save_mask(template_dir / f"{rank}_{index[rank]}.png", fg)

    for rank, x0_ref, y0_ref, x1_ref, y1_ref in BOOTSTRAP_BBOX_SEEDS:
        x0 = int(round(x0_ref * sx))
        y0 = int(round(y0_ref * sy))
        x1 = int(round(x1_ref * sx))
        y1 = int(round(y1_ref * sy))
        fg = extract_foreground_mask(img[y0:y1, x0:x1])
        if fg is None:
            continue
        index[rank] += 1
        save_mask(template_dir / f"{rank}_{index[rank]}.png", fg)


def load_templates(template_dir: Path) -> Dict[str, List[np.ndarray]]:
    templates: Dict[str, List[np.ndarray]] = defaultdict(list)
    for p in sorted(template_dir.glob("*.png")):
        rank = p.stem.split("_", 1)[0].upper()
        arr = np.array(Image.open(p).convert("L"))
        mask = normalize_mask(arr > 127)
        templates[rank].append(mask)
    return dict(templates)


def find_hand_card_edges(img: np.ndarray) -> Tuple[np.ndarray, int, int, List[int]]:
    h, w = img.shape[:2]
    y0 = int(h * 0.45)
    y1 = int(h * 0.92)
    roi = img[y0:y1]

    white = (roi[:, :, 0] > 210) & (roi[:, :, 1] > 210) & (roi[:, :, 2] > 210)
    left = np.zeros_like(white, dtype=bool)
    left[:, 1:] = white[:, 1:] & (~white[:, :-1])
    score = left.sum(axis=0)

    min_peak = max(45, int(np.percentile(score, 98)))
    peaks = [
        (x, int(score[x]))
        for x in range(2, w - 2)
        if score[x] >= min_peak and score[x] >= score[x - 1] and score[x] >= score[x + 1]
    ]
    peaks.sort(key=lambda t: t[1], reverse=True)

    min_gap = max(18, scaled(35, w))
    selected: List[int] = []
    for x, _ in peaks:
        if all(abs(x - xx) > min_gap for xx in selected):
            selected.append(x)
    selected.sort()

    x_min = int(w * 0.22)
    x_max = int(w * 0.78)
    selected = [x for x in selected if x_min <= x <= x_max]
    return white, y0, y1, selected


def detect_card_tops_for_edge(
    white_mask: np.ndarray, edge_x: int, y_offset: int, img_h: int, img_w: int
) -> List[int]:
    offsets_ref = [8, 12, 16, 20, 24, 28, 32]
    offsets = sorted({scaled(v, img_w) for v in offsets_ref})
    strip_w = max(4, scaled(8, img_w))
    dedupe_gap = max(10, scaled(18, img_w))
    expected_step = max(24, scaled(42, img_w))

    y_low = int(img_h * 0.49)
    y_high = int(img_h * 0.82)

    best_key = None
    best_starts: List[int] = []
    for off in offsets:
        x0 = min(img_w - 1, edge_x + off)
        x1 = min(img_w, x0 + strip_w)
        if x1 <= x0:
            continue

        row_score = white_mask[:, x0:x1].mean(axis=1)
        starts = []
        if row_score.size > 0 and row_score[0] >= 0.75:
            lookahead0 = row_score[: min(len(row_score), scaled(70, img_w))]
            if lookahead0.size > 0 and lookahead0.mean() > 0.55:
                starts.append(y_offset)
        for y in range(1, len(row_score) - 1):
            if row_score[y - 1] < 0.35 and row_score[y] >= 0.75:
                lookahead = row_score[y : min(len(row_score), y + scaled(70, img_w))]
                if lookahead.size > 0 and lookahead.mean() > 0.55:
                    starts.append(y + y_offset)

        deduped = []
        for yy in starts:
            if not deduped or yy - deduped[-1] >= dedupe_gap:
                deduped.append(yy)
        deduped = [yy for yy in deduped if y_low <= yy <= y_high]

        if len(deduped) >= 2:
            diffs = np.diff(deduped)
            regularity = -float(np.mean(np.abs(diffs - expected_step)))
        else:
            regularity = 0.0

        first_y = deduped[0] if deduped else 10**9
        key = (len(deduped), regularity, -first_y)
        if best_key is None or key > best_key:
            best_key = key
            best_starts = deduped

    return best_starts


def classify_rank(
    crop_rgb: np.ndarray, templates: Dict[str, List[np.ndarray]]
) -> Tuple[str, float] | None:
    fg = extract_foreground_mask(crop_rgb)
    if fg is None:
        return None
    feat = normalize_mask(fg)

    best_rank = ""
    best_score = -1.0
    for rank, tpl_list in templates.items():
        score = max(iou_score(feat, tpl) for tpl in tpl_list)
        if score > best_score:
            best_score = score
            best_rank = rank
    if best_rank == "":
        return None
    return best_rank, best_score


def build_text_mask_near_cards(img: np.ndarray) -> np.ndarray:
    r = img[:, :, 0]
    g = img[:, :, 1]
    b = img[:, :, 2]
    white = (r > 205) & (g > 205) & (b > 205)
    card_zone = ndi.binary_dilation(white, structure=np.ones((9, 9)))

    mx = np.maximum.reduce([r, g, b])
    mn = np.minimum.reduce([r, g, b])
    black = (mx < 170) & ((mx - mn) < 65)
    red = (r > 85) & ((r - g) > 8) & ((r - b) > 8)

    text = (black | red) & card_zone
    text = ndi.binary_opening(text, structure=np.ones((2, 2)))
    text = ndi.binary_closing(text, structure=np.ones((2, 2)))
    text = ndi.binary_fill_holes(text)
    return text


def detect_table_ranks(
    img: np.ndarray, templates: Dict[str, List[np.ndarray]], min_score: float = 0.40
) -> List[DetectResult]:
    h, w = img.shape[:2]
    text = build_text_mask_near_cards(img)

    labels, n = ndi.label(text)
    objects = ndi.find_objects(labels)
    out: List[DetectResult] = []

    min_bw = max(8, scaled(10, w))
    max_bw = max(min_bw + 1, scaled(32, w))
    min_bh = max(16, scaled(24, w))
    max_bh = max(min_bh + 1, scaled(38, w))
    min_area = max(60, scaled(80, w))

    y_min = int(h * 0.30)
    y_max = int(h * 0.48)
    x_min = int(w * 0.40)
    x_max = int(w * 0.92)

    for i in range(1, n + 1):
        sl = objects[i - 1]
        if sl is None:
            continue
        y0, y1 = sl[0].start, sl[0].stop
        x0, x1 = sl[1].start, sl[1].stop
        bw = x1 - x0
        bh = y1 - y0
        area = int((labels[sl] == i).sum())
        if bw < min_bw or bw > max_bw or bh < min_bh or bh > max_bh or area < min_area:
            continue
        if y0 < y_min or y0 > y_max or x0 < x_min or x1 > x_max:
            continue

        pad = max(1, scaled(1, w))
        xx0 = max(0, x0 - pad)
        yy0 = max(0, y0 - pad)
        xx1 = min(w, x1 + pad)
        yy1 = min(h, y1 + pad)
        pred = classify_rank(img[yy0:yy1, xx0:xx1], templates)
        if pred is None:
            continue
        rank, score = pred
        if score < min_score:
            continue
        out.append(DetectResult(rank=rank, score=score, bbox=(xx0, yy0, xx1, yy1)))

    # De-duplicate near identical hits
    final: List[DetectResult] = []
    for item in sorted(out, key=lambda x: x.score, reverse=True):
        x0, y0, x1, y1 = item.bbox
        cx = (x0 + x1) / 2
        cy = (y0 + y1) / 2
        if any(
            abs(cx - (a.bbox[0] + a.bbox[2]) / 2) < scaled(10, w)
            and abs(cy - (a.bbox[1] + a.bbox[3]) / 2) < scaled(10, w)
            for a in final
        ):
            continue
        final.append(item)
    final.sort(key=lambda x: (x.bbox[1], x.bbox[0]))
    return final


def smooth_column_predictions(results: List[DetectResult]) -> List[DetectResult]:
    grouped: Dict[int, List[DetectResult]] = defaultdict(list)
    for r in results:
        grouped[r.bbox[0]].append(r)

    out: List[DetectResult] = []
    for _, items in grouped.items():
        items.sort(key=lambda x: x.bbox[1])
        ranks = [x.rank for x in items if x.rank != "JOKER"]
        mode_rank = ""
        mode_count = 0
        if len(ranks) >= 3:
            mode_rank, mode_count = Counter(ranks).most_common(1)[0]
        for item in items:
            rank = item.rank
            if mode_count >= 2 and rank != mode_rank and item.score < 0.76:
                # Helps stacked same-rank columns (e.g. K/K/K, Q/Q/Q).
                rank = mode_rank
            out.append(DetectResult(rank=rank, score=item.score, bbox=item.bbox))
    out.sort(key=lambda x: (x.bbox[0], x.bbox[1]))
    return out


def detect_hand_ranks(
    img: np.ndarray, templates: Dict[str, List[np.ndarray]], min_score: float = 0.42
) -> List[DetectResult]:
    h, w = img.shape[:2]
    white_mask, y0, _, edges = find_hand_card_edges(img)
    if not edges:
        return []

    starts: List[Tuple[int, int]] = []
    for edge_x in edges:
        tops = detect_card_tops_for_edge(white_mask, edge_x, y0, h, w)
        starts.extend((edge_x, yy) for yy in tops)

    win_w = max(16, scaled(RANK_WIN_W, w))
    win_h = max(24, scaled(RANK_WIN_H, w))

    results: List[DetectResult] = []
    for edge_x, top_y in starts:
        x0 = min(w - 1, edge_x + scaled(2, w))
        y0_abs = min(h - 1, top_y + scaled(2, w))
        x1 = min(w, x0 + win_w)
        y1 = min(h, y0_abs + win_h)
        pred = classify_rank(img[y0_abs:y1, x0:x1], templates)
        if pred is None:
            continue
        rank, score = pred
        if score < min_score:
            continue
        results.append(DetectResult(rank=rank, score=score, bbox=(x0, y0_abs, x1, y1)))

    if not results:
        return []
    return smooth_column_predictions(results)


def draw_debug(img: np.ndarray, results: Iterable[DetectResult], output_path: Path) -> None:
    pil = Image.fromarray(img)
    draw = ImageDraw.Draw(pil)
    for r in results:
        x0, y0, x1, y1 = r.bbox
        draw.rectangle([x0, y0, x1, y1], outline=(255, 0, 0), width=2)
        draw.text((x0, max(0, y0 - 14)), f"{r.rank}:{r.score:.2f}", fill=(255, 255, 0))
    pil.save(output_path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Recognize hand card ranks from Guandan screenshot.")
    parser.add_argument("--image", required=True, help="Input screenshot path.")
    parser.add_argument(
        "--templates",
        default="templates",
        help="Template directory (PNG masks, name prefix as rank, e.g., K_1.png).",
    )
    parser.add_argument(
        "--bootstrap-ref",
        default="card1.png",
        help="Reference image used only when templates are missing.",
    )
    parser.add_argument("--debug-out", default="", help="Optional output path for debug visualization.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    image_path = Path(args.image)
    template_dir = Path(args.templates)
    bootstrap_ref = Path(args.bootstrap_ref)

    if not image_path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    if not template_dir.exists() or not list(template_dir.glob("*.png")):
        if bootstrap_ref.exists():
            bootstrap_templates(bootstrap_ref, template_dir)
        else:
            raise FileNotFoundError(
                f"Template dir is empty and bootstrap reference is missing: {bootstrap_ref}"
            )

    templates = load_templates(template_dir)
    if not templates:
        raise RuntimeError("No templates loaded. Check template directory.")

    img = load_rgb(image_path)
    results = detect_hand_ranks(img, templates)
    table_results = detect_table_ranks(img, templates)

    hand_ranks = [r.rank for r in results]
    table_ranks = [r.rank for r in table_results]
    counts = dict(sorted(Counter(hand_ranks).items()))
    table_counts = dict(sorted(Counter(table_ranks).items()))
    output = {
        "image": str(image_path),
        "detected_count": len(results) + len(table_results),
        "hand_detected_count": len(results),
        "table_detected_count": len(table_results),
        "hand_ranks": hand_ranks,
        "table_ranks": table_ranks,
        "rank_counts": counts,
        "table_rank_counts": table_counts,
        "detections": [
            {"rank": r.rank, "score": round(r.score, 4), "bbox": list(r.bbox)} for r in results
        ],
        "table_detections": [
            {"rank": r.rank, "score": round(r.score, 4), "bbox": list(r.bbox)}
            for r in table_results
        ],
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))

    if args.debug_out:
        draw_debug(img, [*results, *table_results], Path(args.debug_out))


if __name__ == "__main__":
    main()
