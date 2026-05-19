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
    ("3", 894, 241, 911, 268),
    ("5", 466, 273, 484, 301),
    ("6", 500, 273, 518, 301),
    ("9", 601, 273, 619, 301),
]

# Extra seeds from c3 layout to cover ranks that were missing/weak before.
C3_START_SEEDS = [
    ("J", 405, 473),
    ("J", 405, 515),
    ("10", 482, 515),
    ("9", 558, 473),
    ("9", 558, 515),
    ("4", 863, 473),
    ("4", 863, 515),
    ("3", 939, 473),
    ("3", 939, 515),
    ("2", 1016, 473),
    ("2", 1016, 515),
]

C3_BBOX_SEEDS: List[Tuple[str, int, int, int, int]] = [
    ("4", 865, 473, 899, 519),
    ("4", 865, 515, 899, 561),
    ("3", 941, 473, 975, 519),
    ("3", 941, 515, 975, 561),
    ("2", 1018, 473, 1052, 519),
    ("2", 1018, 515, 1052, 561),
]

# Extra joker-style seeds from c4/c5.
C4_START_SEEDS = [
    ("JOKER", 234, 513),
    ("JOKER", 315, 513),
]
C5_START_SEEDS = [
    ("JOKER", 274, 513),
    ("JOKER", 356, 513),
]

# Ensure these ranks exist in templates.
REQUIRED_RANKS = {"2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "JOKER"}

# For selected ranks, keep at least N template variants to improve robustness.
MIN_TEMPLATE_TARGETS = {
    "2": 3,
    "3": 5,
    "4": 4,
    "A": 2,
    "9": 2,
    "10": 2,
    "J": 2,
    "JOKER": 6,
}

# Trump indicator (top-left team number) crops in REFERENCE coordinates.
# We classify this number and use it to gate wildcard detection.
TRUMP_BOX_LEFT = (73, 97, 104, 134)
TRUMP_BOX_RIGHT = (130, 97, 161, 134)
TRUMP_RANKS = {"2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"}
DEFAULT_TRUMP_TEMPLATE_DIR = "trump_rank_templates"
DEFAULT_NEGATIVE_TEMPLATE_DIR = "negative_templates"

# Negative badge seeds for known non-card overlays.
NEGATIVE_BBOX_SEEDS: List[Tuple[str, int, int, int, int]] = []


@dataclass
class DetectResult:
    rank: str
    score: float
    bbox: Tuple[int, int, int, int]
    is_wildcard: bool = False


def refine_joker_rank(crop_rgb: np.ndarray) -> str:
    """Split generic JOKER into color-specific ranks using ink color in rank window."""
    if crop_rgb.size == 0:
        return "BLACK_JOKER"
    r = crop_rgb[:, :, 0]
    g = crop_rgb[:, :, 1]
    b = crop_rgb[:, :, 2]
    nonwhite = (r < 220) | (g < 220) | (b < 220)
    if not nonwhite.any():
        return "BLACK_JOKER"

    red_ink = (r > 120) & ((r - g) > 30) & ((r - b) > 30) & nonwhite
    red_ratio = float(red_ink.sum() / nonwhite.sum())
    return "RED_JOKER" if red_ratio >= 0.30 else "BLACK_JOKER"


def normalize_rank_text(rank: str) -> str:
    text = rank.strip().upper()
    if text == "T":
        return "10"
    return text


def load_rgb(path: Path) -> np.ndarray:
    return np.array(Image.open(path).convert("RGB"))


def save_mask(path: Path, mask: np.ndarray) -> None:
    img = Image.fromarray((mask.astype(np.uint8) * 255), mode="L")
    img.save(path)


def ensure_uint8_binary(mask: np.ndarray) -> np.ndarray:
    return (mask > 0).astype(np.uint8)


def prune_rank_components(mask: np.ndarray) -> np.ndarray:
    mask = ensure_uint8_binary(mask).astype(bool)
    if mask.sum() == 0:
        return ensure_uint8_binary(mask)

    labels, n = ndi.label(mask)
    if n <= 1:
        return ensure_uint8_binary(mask)

    objs = ndi.find_objects(labels)
    h, w = mask.shape
    comps = []
    for i, sl in enumerate(objs, start=1):
        if sl is None:
            continue
        area = int((labels[sl] == i).sum())
        y0, y1 = sl[0].start, sl[0].stop
        x0, x1 = sl[1].start, sl[1].stop
        comps.append((i, area, y0, y1, x0, x1))
    if not comps:
        return ensure_uint8_binary(mask)

    # Keep original mask for tall multi-component glyphs (e.g. JOKER vertical text).
    if len(comps) >= 4 and mask.shape[0] > mask.shape[1] * 1.2:
        return ensure_uint8_binary(mask)

    max_area = max(c[1] for c in comps)
    area_thr = max(8, int(max_area * 0.22))
    y0_thr = int(h * 0.82)
    keep_ids = [cid for cid, area, y0, *_ in comps if area >= area_thr and y0 <= y0_thr]

    if not keep_ids:
        keep_ids = [max(comps, key=lambda c: c[1])[0]]

    pruned = np.isin(labels, keep_ids)
    return ensure_uint8_binary(pruned)


def extract_foreground_mask(crop_rgb: np.ndarray) -> np.ndarray | None:
    if crop_rgb.size == 0:
        return None
    r = crop_rgb[:, :, 0]
    g = crop_rgb[:, :, 1]
    b = crop_rgb[:, :, 2]
    mx = np.maximum.reduce([r, g, b])
    mn = np.minimum.reduce([r, g, b])

    # Black-ish ink and deep red ink on white cards.
    # Red gate is intentionally strict to avoid warm animation tint being
    # treated as foreground glyph strokes.
    black = (mx < 170) & ((mx - mn) < 65)
    red = (
        (r > 125)
        & ((r - g) > 36)
        & ((r - b) > 36)
        & (g < 170)
        & (b < 170)
    )
    fg = black | red
    fg = ndi.binary_opening(fg, structure=np.ones((2, 2)))
    fg = ndi.binary_closing(fg, structure=np.ones((2, 2)))
    # Keep inner holes for rank discrimination (e.g. 4/6/8/9/10/Q).
    # Filling holes tends to blur these classes and increases confusion.

    fg = prune_rank_components(fg)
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


def template_rank_counts(template_dir: Path) -> Counter:
    counts: Counter = Counter()
    if not template_dir.exists():
        return counts
    for p in template_dir.glob("*.png"):
        rank = p.stem.split("_", 1)[0].upper()
        counts[rank] += 1
    return counts


def append_templates_from_image(
    reference_image: Path,
    template_dir: Path,
    start_seeds: List[Tuple[str, int, int]],
    bbox_seeds: List[Tuple[str, int, int, int, int]],
    min_targets: Dict[str, int] | None = None,
) -> None:
    if not reference_image.exists():
        return
    min_targets = min_targets or {}

    img = load_rgb(reference_image)
    h, w = img.shape[:2]
    sx = w / REFERENCE_W
    sy = h / REFERENCE_H

    template_dir.mkdir(parents=True, exist_ok=True)
    counts = template_rank_counts(template_dir)

    for rank, edge_x, top_y in start_seeds:
        rank = rank.upper()
        target = min_targets.get(rank, 1)
        if counts.get(rank, 0) >= target:
            continue
        x0 = int(round((edge_x + 2) * sx))
        y0 = int(round((top_y + 2) * sy))
        x1 = min(w, x0 + int(round(RANK_WIN_W * sx)))
        y1 = min(h, y0 + int(round(RANK_WIN_H * sy)))
        fg = extract_foreground_mask(img[y0:y1, x0:x1])
        if fg is None:
            continue
        counts[rank] += 1
        save_mask(template_dir / f"{rank}_{counts[rank]}.png", fg)

    for rank, x0_ref, y0_ref, x1_ref, y1_ref in bbox_seeds:
        rank = rank.upper()
        target = min_targets.get(rank, 1)
        if counts.get(rank, 0) >= target:
            continue
        x0 = int(round(x0_ref * sx))
        y0 = int(round(y0_ref * sy))
        x1 = int(round(x1_ref * sx))
        y1 = int(round(y1_ref * sy))
        fg = extract_foreground_mask(img[y0:y1, x0:x1])
        if fg is None:
            continue
        counts[rank] += 1
        save_mask(template_dir / f"{rank}_{counts[rank]}.png", fg)


def bootstrap_templates(reference_image: Path, template_dir: Path) -> None:
    append_templates_from_image(
        reference_image=reference_image,
        template_dir=template_dir,
        start_seeds=BOOTSTRAP_START_SEEDS,
        bbox_seeds=BOOTSTRAP_BBOX_SEEDS,
    )


def ensure_templates(template_dir: Path, bootstrap_ref: Path) -> None:
    template_dir.mkdir(parents=True, exist_ok=True)
    if bootstrap_ref.exists():
        bootstrap_templates(bootstrap_ref, template_dir)

    # Enrich with extra known seeds when available.
    append_templates_from_image(
        reference_image=Path("card1.png"),
        template_dir=template_dir,
        start_seeds=BOOTSTRAP_START_SEEDS,
        bbox_seeds=BOOTSTRAP_BBOX_SEEDS,
    )
    append_templates_from_image(
        reference_image=Path("c3.png"),
        template_dir=template_dir,
        start_seeds=C3_START_SEEDS,
        bbox_seeds=C3_BBOX_SEEDS,
        min_targets=MIN_TEMPLATE_TARGETS,
    )
    append_templates_from_image(
        reference_image=Path("c4.png"),
        template_dir=template_dir,
        start_seeds=C4_START_SEEDS,
        bbox_seeds=[],
        min_targets=MIN_TEMPLATE_TARGETS,
    )
    append_templates_from_image(
        reference_image=Path("c5.png"),
        template_dir=template_dir,
        start_seeds=C5_START_SEEDS,
        bbox_seeds=[],
        min_targets=MIN_TEMPLATE_TARGETS,
    )
    # If required ranks are still missing, we keep running, but this helps diagnose issues.
    counts = template_rank_counts(template_dir)
    missing = sorted([r for r in REQUIRED_RANKS if counts.get(r, 0) == 0])
    if missing:
        print(
            json.dumps(
                {"warning": "missing_template_ranks", "ranks": missing},
                ensure_ascii=False,
            )
        )


def load_templates(template_dir: Path) -> Dict[str, List[np.ndarray]]:
    templates: Dict[str, List[np.ndarray]] = defaultdict(list)
    for p in sorted(template_dir.glob("*.png")):
        rank = p.stem.split("_", 1)[0].upper()
        arr = np.array(Image.open(p).convert("L"))
        mask = prune_rank_components(arr > 127)
        mask = normalize_mask(mask)
        templates[rank].append(mask)
    return dict(templates)


def ensure_negative_templates(template_dir: Path) -> None:
    template_dir.mkdir(parents=True, exist_ok=True)
    if any(template_dir.glob("*.png")):
        return

    count = 0
    for img_path, x0, y0, x1, y1 in NEGATIVE_BBOX_SEEDS:
        p = Path(img_path)
        if not p.exists():
            continue
        rgb = load_rgb(p)
        h, w = rgb.shape[:2]
        xx0 = max(0, min(w, x0))
        yy0 = max(0, min(h, y0))
        xx1 = max(0, min(w, x1))
        yy1 = max(0, min(h, y1))
        if xx1 <= xx0 or yy1 <= yy0:
            continue
        fg = extract_foreground_mask(rgb[yy0:yy1, xx0:xx1])
        if fg is None:
            continue
        count += 1
        save_mask(template_dir / f"NEG_BADGE_{count}.png", fg)


def load_negative_templates(template_dir: Path) -> List[np.ndarray]:
    out: List[np.ndarray] = []
    if not template_dir.exists():
        return out
    for p in sorted(template_dir.glob("*.png")):
        arr = np.array(Image.open(p).convert("L"))
        mask = normalize_mask(arr > 127)
        out.append(mask)
    return out


def negative_template_score(crop_rgb: np.ndarray, negative_templates: List[np.ndarray]) -> float:
    if not negative_templates:
        return 0.0
    fg = extract_foreground_mask(crop_rgb)
    if fg is None:
        return 0.0
    feat = normalize_mask(fg)
    return float(max(iou_score(feat, tpl) for tpl in negative_templates))


def extract_trump_digit_mask(crop_rgb: np.ndarray) -> np.ndarray | None:
    if crop_rgb.size == 0:
        return None
    r = crop_rgb[:, :, 0]
    g = crop_rgb[:, :, 1]
    b = crop_rgb[:, :, 2]
    mx = np.maximum.reduce([r, g, b])
    mn = np.minimum.reduce([r, g, b])

    dark = (mx < 180) & ((mx - mn) < 55)
    not_white = mx < 245
    red = (r > 115) & ((r - g) > 18) & ((r - b) > 18) & not_white
    blue = (b > 95) & ((b - r) > 12) & ((b - g) > 8) & not_white
    fg = dark | red | blue
    fg = ndi.binary_opening(fg, structure=np.ones((2, 2)))
    fg = ndi.binary_closing(fg, structure=np.ones((2, 2)))

    labels, n = ndi.label(fg)
    if n <= 0:
        return None
    objs = ndi.find_objects(labels)
    best_id = 0
    best_area = 0
    for i, sl in enumerate(objs, start=1):
        if sl is None:
            continue
        area = int((labels[sl] == i).sum())
        if area > best_area:
            best_area = area
            best_id = i
    if best_id == 0 or best_area < 30:
        return None
    if best_area > int(0.65 * fg.shape[0] * fg.shape[1]):
        return None

    keep = labels == best_id
    ys, xs = np.where(keep)
    if xs.size == 0:
        return None
    keep = keep[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    return ensure_uint8_binary(keep)


def ensure_trump_templates(template_dir: Path) -> None:
    template_dir.mkdir(parents=True, exist_ok=True)


def load_trump_templates(template_dir: Path) -> Dict[str, List[np.ndarray]]:
    templates: Dict[str, List[np.ndarray]] = defaultdict(list)
    for p in sorted(template_dir.glob("*.png")):
        rank = normalize_rank_text(p.stem.split("_", 1)[0])
        if rank not in TRUMP_RANKS:
            continue
        arr = np.array(Image.open(p).convert("L"))
        mask = normalize_mask(arr > 127)
        templates[rank].append(mask)
    return dict(templates)


def classify_trump_digit(
    crop_rgb: np.ndarray, trump_templates: Dict[str, List[np.ndarray]]
) -> Tuple[str, float] | None:
    fg = extract_trump_digit_mask(crop_rgb)
    if fg is None:
        return None
    feat = normalize_mask(fg)

    best_rank = ""
    best_score = -1.0
    for rank, tpl_list in trump_templates.items():
        score = max(iou_score(feat, tpl) for tpl in tpl_list)
        if score > best_score:
            best_score = score
            best_rank = rank
    if best_rank == "":
        return None
    return best_rank, best_score


def trump_crop_red_fraction(crop_rgb: np.ndarray) -> float:
    """Estimate red-ink dominance inside trump indicator crop."""
    if crop_rgb.size == 0:
        return 0.0
    r = crop_rgb[:, :, 0]
    g = crop_rgb[:, :, 1]
    b = crop_rgb[:, :, 2]

    # Focus on non-white pixels to avoid white background overwhelming the score.
    nonwhite = (r < 245) | (g < 245) | (b < 245)
    denom = int(nonwhite.sum())
    if denom == 0:
        return 0.0

    red = (r > 115) & ((r - g) > 18) & ((r - b) > 18) & nonwhite
    return float(red.sum() / denom)


def trump_crop_color_active_fraction(crop_rgb: np.ndarray) -> float:
    """
    Estimate active color-ink dominance (red or blue) inside trump indicator crop.

    Gray-ish indicator should score low; red/blue highlighted indicator should score high.
    """
    if crop_rgb.size == 0:
        return 0.0
    r = crop_rgb[:, :, 0]
    g = crop_rgb[:, :, 1]
    b = crop_rgb[:, :, 2]

    nonwhite = (r < 245) | (g < 245) | (b < 245)
    denom = int(nonwhite.sum())
    if denom == 0:
        return 0.0

    red = (r > 115) & ((r - g) > 18) & ((r - b) > 18) & nonwhite
    blue = (b > 95) & ((b - r) > 12) & ((b - g) > 8) & nonwhite
    active = red | blue
    return float(active.sum() / denom)


def crop_ref_bbox(img: np.ndarray, bbox_ref: Tuple[int, int, int, int]) -> np.ndarray:
    h, w = img.shape[:2]
    sx = w / REFERENCE_W
    sy = h / REFERENCE_H
    x0 = int(round(bbox_ref[0] * sx))
    y0 = int(round(bbox_ref[1] * sy))
    x1 = int(round(bbox_ref[2] * sx))
    y1 = int(round(bbox_ref[3] * sy))
    x0 = max(0, min(w, x0))
    x1 = max(0, min(w, x1))
    y0 = max(0, min(h, y0))
    y1 = max(0, min(h, y1))
    return img[y0:y1, x0:x1]


def detect_trump_rank(
    img: np.ndarray, trump_templates: Dict[str, List[np.ndarray]], min_score: float = 0.75
) -> Tuple[str | None, float]:
    if not trump_templates:
        return None, 0.0

    left_crop = crop_ref_bbox(img, TRUMP_BOX_LEFT)
    right_crop = crop_ref_bbox(img, TRUMP_BOX_RIGHT)
    left_pred = classify_trump_digit(left_crop, trump_templates)
    right_pred = classify_trump_digit(right_crop, trump_templates)
    if left_pred is None or right_pred is None:
        return None, 0.0
    l_rank, l_score = left_pred
    r_rank, r_score = right_pred
    if l_rank != r_rank:
        # Mismatch fallback:
        # one side can be active-colored (red or blue), while the other is gray-ish.
        # Prefer the more color-active side and use its own confidence.
        l_active = trump_crop_color_active_fraction(left_crop)
        r_active = trump_crop_color_active_fraction(right_crop)
        active_margin = 0.04
        active_min = 0.08
        if l_active >= active_min and l_active >= r_active + active_margin:
            return (l_rank, float(l_score)) if l_score >= min_score else (None, 0.0)
        if r_active >= active_min and r_active >= l_active + active_margin:
            return (r_rank, float(r_score)) if r_score >= min_score else (None, 0.0)
        return None, 0.0
    conf = float((l_score + r_score) / 2.0)
    if conf < min_score:
        return None, 0.0
    return l_rank, conf


def get_hand_edge_roi_bounds(img_h: int) -> Tuple[int, int]:
    """Return vertical ROI bounds used by hand-edge detection."""
    return int(img_h * 0.43), int(img_h * 0.92)


def get_hand_top_candidate_y_bounds(img_h: int) -> Tuple[int, int]:
    """Return absolute y-range used by hand top-candidate filtering."""
    return int(img_h * 0.41), int(img_h * 0.82)


def get_table_candidate_roi_bounds(img_w: int, img_h: int) -> Tuple[int, int, int, int]:
    """Return (x_min, y_min, x_max, y_max) for table candidate ROI."""
    return int(img_w * 0.11), int(img_h * 0.22), int(img_w * 0.89), int(img_h * 0.46)


def find_hand_card_edges(img: np.ndarray) -> Tuple[np.ndarray, int, int, List[int]]:
    h, w = img.shape[:2]
    y0, y1 = get_hand_edge_roi_bounds(h)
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

    # Keep almost full width so side columns are not dropped on wider hand layouts.
    x_min = int(w * 0.015)
    x_max = int(w * 0.95)
    selected = [x for x in selected if x_min <= x <= x_max]
    return white, y0, y1, selected


def detect_card_tops_for_edge(
    white_mask: np.ndarray, edge_x: int, y_offset: int, img_h: int, img_w: int
) -> List[int]:
    offsets_ref = [8, 12, 16, 20, 24, 28, 32]
    offsets = sorted({scaled(v, img_w) for v in offsets_ref})
    strip_w = max(4, scaled(8, img_w))
    dedupe_gap = max(16, scaled(30, img_w))
    expected_step = max(24, scaled(42, img_w))

    y_low, y_high = get_hand_top_candidate_y_bounds(img_h)

    candidates: List[Tuple[Tuple[float, float, float, float, float], List[int], float, int]] = []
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

        multi_flag = 1.0 if len(deduped) >= 2 else 0.0
        first_y = deduped[0] if deduped else 10**9
        # Joint score: keep regular staircase preference, but avoid dropping a valid
        # extra top card in stacked columns (e.g. 6-of-a-kind) when spacing is only
        # slightly irregular at the very top.
        # Prefer sampling strips near the rank/suit gap (around off=32 on 1119w),
        # which is usually less disturbed than the dense rank-stroke area.
        preferred_off = scaled(32, img_w)
        off_distance = abs(off - preferred_off)
        off_bias = max(0.0, 1.2 - 0.06 * float(off_distance))
        stability_score = regularity + 3.0 * float(len(deduped)) + off_bias
        key = (multi_flag, stability_score, regularity, -float(off_distance), -float(first_y))
        candidates.append((key, deduped, stability_score, first_y))

    if not candidates:
        return []
    candidates.sort(key=lambda x: x[0], reverse=True)
    best_key, best_starts, best_stability, best_first_y = candidates[0]

    # Occlusion-aware fallback:
    # top rank in a column can be partly covered by corner UI icon, producing a
    # near-tied candidate whose first top is one step higher. Prefer that
    # higher-start candidate when its stability is still close to the best one.
    if len(best_starts) >= 2:
        expected_step = max(24, scaled(42, img_w))
        stability_tol = 0.35
        min_top_gain = max(10, int(round(expected_step * 0.6)))
        higher_candidates = [
            c
            for c in candidates[1:]
            if len(c[1]) >= 2
            and c[3] <= best_first_y - min_top_gain
            and c[2] >= best_stability - stability_tol
        ]
        if higher_candidates:
            higher_candidates.sort(key=lambda c: (c[3], -c[2]))
            best_starts = higher_candidates[0][1]
    return best_starts


def classify_rank(
    crop_rgb: np.ndarray, templates: Dict[str, List[np.ndarray]]
) -> Tuple[str, float] | None:
    fg = extract_foreground_mask(crop_rgb)
    if fg is None:
        return None

    # Ignore tiny horizontal-noise blobs (usually card-border fragments).
    fg_h, fg_w = fg.shape
    fg_pixels = int(fg.sum())
    if fg_h < 10 or fg_w < 6:
        return None
    if (fg_h / max(1, fg_w)) < 0.45 and fg_pixels < 120:
        return None

    feat = normalize_mask(fg)

    best_rank = ""
    best_score = -1.0
    joker_score = -1.0
    rank_scores: Dict[str, float] = {}
    for rank, tpl_list in templates.items():
        score = max(iou_score(feat, tpl) for tpl in tpl_list)
        rank_scores[rank] = score
        if rank == "JOKER":
            joker_score = score
        if score > best_score:
            best_score = score
            best_rank = rank
    if best_rank == "":
        return None

    # Table joker text can be mistaken as number ranks. If the glyph is very tall/narrow
    # and JOKER score is close, prefer JOKER then refine by color.
    glyph_aspect = float(fg.shape[0] / max(1, fg.shape[1]))
    if (
        best_rank != "JOKER"
        and joker_score >= 0.42
        and (best_score - joker_score) <= 0.05
        and glyph_aspect >= 2.05
    ):
        best_rank = "JOKER"
        best_score = joker_score

    # Fallback for tiny/partially occluded small-joker glyphs:
    # they may produce low confidence and be misread as "2/8/K".
    # Only trigger under weak-score conditions to avoid overriding normal ranks.
    if (
        best_rank != "JOKER"
        and best_score < 0.56
        and joker_score >= 0.30
        and (best_score - joker_score) <= 0.18
        and glyph_aspect >= 1.85
        and fg.shape[1] <= 16
        and fg.shape[0] >= 24
    ):
        best_rank = "JOKER"

    # Sticky-bridge rescue for 3 vs 8:
    # if 8 only wins by a small margin, try a light vertical opening to break
    # accidental horizontal bridges, then re-score 3/8.
    if best_rank == "8":
        s8 = rank_scores.get("8", -1.0)
        s3 = rank_scores.get("3", -1.0)
        if s3 >= 0 and s8 >= 0 and (s8 - s3) <= 0.08 and s8 < 0.86:
            fg_db = ndi.binary_opening(fg.astype(bool), structure=np.ones((2, 1)))
            fg_db = ndi.binary_closing(fg_db, structure=np.ones((2, 1)))
            fg_db = prune_rank_components(fg_db)
            if int(fg_db.sum()) > 0 and templates.get("3") and templates.get("8"):
                feat_db = normalize_mask(fg_db)
                s3_db = max(iou_score(feat_db, t) for t in templates["3"])
                s8_db = max(iou_score(feat_db, t) for t in templates["8"])
                if s3_db > max(s3, s8_db) and (s3_db - s8_db) >= 0.01:
                    best_rank = "3"
                    best_score = float(s3_db)

    if best_rank == "JOKER":
        best_rank = refine_joker_rank(crop_rgb)
    return best_rank, best_score


def joker_template_score(crop_rgb: np.ndarray, templates: Dict[str, List[np.ndarray]]) -> float:
    tpl_list = templates.get("JOKER", [])
    if not tpl_list:
        return 0.0
    fg = extract_foreground_mask(crop_rgb)
    if fg is None:
        return 0.0
    feat = normalize_mask(fg)
    return float(max(iou_score(feat, tpl) for tpl in tpl_list))


def build_text_mask_near_cards(img: np.ndarray) -> np.ndarray:
    r = img[:, :, 0]
    g = img[:, :, 1]
    b = img[:, :, 2]
    white = (r > 205) & (g > 205) & (b > 205)
    card_zone = ndi.binary_dilation(white, structure=np.ones((9, 9)))

    mx = np.maximum.reduce([r, g, b])
    mn = np.minimum.reduce([r, g, b])
    black = (mx < 170) & ((mx - mn) < 65)
    # Keep only deep red text/suit strokes; suppress warm animation tint.
    red = (
        (r > 130)
        & ((r - g) > 34)
        & ((r - b) > 30)
        & (g < 175)
        & (b < 175)
        & (mx < 245)
    )

    text = (black | red) & card_zone
    text = ndi.binary_opening(text, structure=np.ones((2, 2)))
    text = ndi.binary_closing(text, structure=np.ones((2, 2)))
    # text = ndi.binary_fill_holes(text)
    return text


def yellow_heart_score(crop_rgb: np.ndarray) -> Tuple[int, float]:
    if crop_rgb.size == 0:
        return 0, 0.0
    r = crop_rgb[:, :, 0]
    g = crop_rgb[:, :, 1]
    b = crop_rgb[:, :, 2]
    mask = (
        (r > 180)
        & (g > 120)
        & (b < 140)
        & ((r - g) < 120)
        & ((r - g) > -10)
    )
    count = int(mask.sum())
    frac = float(mask.mean()) if mask.size else 0.0
    return count, frac


def white_card_fraction(crop_rgb: np.ndarray) -> float:
    if crop_rgb.size == 0:
        return 0.0
    r = crop_rgb[:, :, 0]
    g = crop_rgb[:, :, 1]
    b = crop_rgb[:, :, 2]
    white = (r > 205) & (g > 205) & (b > 205)
    return float(white.mean()) if white.size else 0.0


def white_with_boom_red_light_fraction(crop_rgb: np.ndarray) -> float:
    """Boom-red-light (warm-tinted white) fraction only."""
    if crop_rgb.size == 0:
        return 0.0
    r = crop_rgb[:, :, 0]
    g = crop_rgb[:, :, 1]
    b = crop_rgb[:, :, 2]

    mx = np.maximum.reduce([r, g, b])
    mn = np.minimum.reduce([r, g, b])

    # Explosion animation can leave a warm red tint on card whites for 1-2 frames.
    # Treat these bright low-saturation warm pixels as white context as well.
    boom_red_light = (
        (mx > 175)
        & (mn > 145)
        & ((mx - mn) < 60)
        & (r > 120)
        & (g > 130)
        & (b > 135)
        & ((r - g) > 10)
        & ((r - g) < 50)
        & ((r - b) > -4)
        & ((r - b) < 35)
    )
    return float(boom_red_light.mean()) if boom_red_light.size else 0.0


def white_context_fraction(crop_rgb: np.ndarray) -> float:
    """Context white score: normal white OR boom-red-light white (fallback)."""
    return max(
        white_card_fraction(crop_rgb),
        white_with_boom_red_light_fraction(crop_rgb),
    )


def suppress_right_jiabei_button(mask: np.ndarray, img: np.ndarray) -> np.ndarray:
    """
    Remove right-side "jiabei" action button pixels from table text mask.

    This is a pre-CC cleanup step: the button may touch side-seat rank glyphs
    during animations and create oversized merged components.
    """
    out = ensure_uint8_binary(mask).astype(bool)
    if out.sum() == 0:
        return ensure_uint8_binary(out)

    h, w = img.shape[:2]
    r = img[:, :, 0]
    g = img[:, :, 1]
    b = img[:, :, 2]

    # Orange/yellow button body on right side.
    orange = (
        (r > 170)
        & (g > 95)
        & (b < 150)
        & ((r - g) > -8)
        & ((r - b) > 45)
    )
    lane = np.zeros_like(orange, dtype=bool)
    # Keep jiabei suppression tighter on the far-right UI lane so it does not
    # clip nearby right-seat card text when animations shift.
    x0_lane = int(w * 0.88)
    y0_lane = int(h * 0.20)
    y1_lane = int(h * 0.50)
    lane[y0_lane:y1_lane, x0_lane:w] = True
    orange &= lane

    labels, n = ndi.label(orange)
    if n <= 0:
        return ensure_uint8_binary(out)
    objects = ndi.find_objects(labels)

    white = (r > 210) & (g > 210) & (b > 210)
    for i in range(1, n + 1):
        sl = objects[i - 1]
        if sl is None:
            continue
        yy0, yy1 = sl[0].start, sl[0].stop
        xx0, xx1 = sl[1].start, sl[1].stop
        bw = xx1 - xx0
        bh = yy1 - yy0
        area = int((labels[sl] == i).sum())
        if bw < 14 or bw > 42 or bh < 22 or bh > 80 or area < 130:
            continue

        # "jiabei" button body usually contains plenty of white text strokes.
        white_frac = float(white[yy0:yy1, xx0:xx1].mean()) if (yy1 > yy0 and xx1 > xx0) else 0.0
        if white_frac < 0.07:
            continue

        pad = max(2, scaled(2, w))
        sx0 = max(0, xx0 - pad)
        sx1 = min(w, xx1 + pad)
        sy0 = max(0, yy0 - pad)
        sy1 = min(h, yy1 + pad)
        out[sy0:sy1, sx0:sx1] = False

    return ensure_uint8_binary(out)


def suppress_center_bomb_overlay(mask: np.ndarray, img: np.ndarray) -> np.ndarray:
    """
    Remove center-lane bomb/explosion overlay fragments from table text mask.

    Explosion effects can inject large warm-color strokes over self-center cards
    for 1-2 frames, merging multiple ranks into oversized components.
    """
    out = ensure_uint8_binary(mask).astype(bool)
    if out.sum() == 0:
        return ensure_uint8_binary(out)

    h, w = img.shape[:2]
    r = img[:, :, 0]
    g = img[:, :, 1]
    b = img[:, :, 2]
    mx = np.maximum.reduce([r, g, b])

    # Warm/orange-red effect pixels around center bomb animation.
    warm = (
        (r > 150)
        & (g > 80)
        & (b < 170)
        & ((r - g) > 8)
        & ((r - b) > 20)
        & (mx > 175)
    )
    lane = np.zeros_like(warm, dtype=bool)
    lane[int(h * 0.16) : int(h * 0.50), int(w * 0.34) : int(w * 0.67)] = True
    warm &= lane

    labels, n = ndi.label(warm)
    if n <= 0:
        return ensure_uint8_binary(out)
    objects = ndi.find_objects(labels)

    for i in range(1, n + 1):
        sl = objects[i - 1]
        if sl is None:
            continue
        yy0, yy1 = sl[0].start, sl[0].stop
        xx0, xx1 = sl[1].start, sl[1].stop
        bw = xx1 - xx0
        bh = yy1 - yy0
        area = int((labels[sl] == i).sum())
        if bw < max(18, scaled(20, w)) or bh < max(12, scaled(14, w)) or area < max(140, scaled(150, w)):
            continue

        comp = labels == i
        comp = ndi.binary_dilation(comp, structure=np.ones((3, 3)))
        out[comp] = False

    return ensure_uint8_binary(out)


def suppress_action_prompt_buttons(
    mask: np.ndarray, img: np.ndarray, return_removed: bool = False
) -> np.ndarray | Tuple[np.ndarray, np.ndarray]:
    """
    Remove center action-prompt buttons ("不出/提示/出牌") from table text mask.

    This keeps overlay frames usable by reducing button/card merged components,
    instead of dropping the whole frame.
    """
    original = ensure_uint8_binary(mask).astype(bool)
    out = original.copy()
    if out.sum() == 0:
        result = ensure_uint8_binary(out)
        if return_removed:
            return result, ensure_uint8_binary(np.zeros_like(out, dtype=bool))
        return result

    h, w = img.shape[:2]
    r = img[:, :, 0]
    g = img[:, :, 1]
    b = img[:, :, 2]

    y0 = int(h * 0.34)
    y1 = int(h * 0.54)
    if y1 <= y0:
        result = ensure_uint8_binary(out)
        if return_removed:
            return result, ensure_uint8_binary(np.zeros_like(out, dtype=bool))
        return result
    # Tighter color gating so button glow/animation does not bridge all three
    # buttons into one giant connected component.
    drb = b.astype(np.int16) - r.astype(np.int16)
    dgb = b.astype(np.int16) - g.astype(np.int16)
    drg = r.astype(np.int16) - g.astype(np.int16)
    blue = (b > 145) & (drb > 25) & (dgb > 5) & (r < 165) & (g < 210)
    yellow = (r > 185) & (g > 130) & (b < 120) & (drg < 95)

    pad_x = max(4, scaled(6, w))
    pad_y = max(3, scaled(4, w))
    min_w = max(36, scaled(44, w))
    min_h = max(18, scaled(20, w))
    min_aspect = 1.2

    def carve_slot(slot_x0: int, slot_x1: int, color_mask: np.ndarray, min_frac: float) -> bool:
        sx0 = max(0, slot_x0)
        sx1 = min(w, slot_x1)
        if sx1 <= sx0:
            return False
        sub = color_mask[y0:y1, sx0:sx1]
        if sub.size == 0:
            return False
        if float(sub.mean()) < min_frac:
            return False
        sub_bin = sub.astype(bool)
        labels_sub, n_sub = ndi.label(sub_bin)
        if n_sub <= 0:
            return False
        objs_sub = ndi.find_objects(labels_sub)
        best = None
        best_area = 0
        for i in range(1, n_sub + 1):
            sl = objs_sub[i - 1]
            if sl is None:
                continue
            yy0, yy1 = sl[0].start, sl[0].stop
            xx0, xx1 = sl[1].start, sl[1].stop
            bw0 = xx1 - xx0
            bh0 = yy1 - yy0
            if bw0 <= 0 or bh0 <= 0:
                continue
            area0 = int((labels_sub[sl] == i).sum())
            if area0 < max(60, int(round(min_w * min_h * 0.12))):
                continue
            if area0 > best_area:
                best_area = area0
                best = (xx0, yy0, xx1, yy1)
        if best is None:
            return False
        bx0 = sx0 + int(best[0])
        bx1 = sx0 + int(best[2])
        by0 = y0 + int(best[1])
        by1 = y0 + int(best[3])
        bw = bx1 - bx0
        bh = by1 - by0
        if bw < min_w or bh < min_h:
            return False
        if bw < int(round(min_aspect * bh)):
            return False
        # Derive a button-centered carve window, but clamp strictly inside this
        # slot and the prompt band to avoid impacting non-button regions.
        cx_btn = (bx0 + bx1 - 1) / 2.0
        cy_btn = (by0 + by1 - 1) / 2.0
        slot_w = max(1, sx1 - sx0)
        slot_h = max(1, y1 - y0)
        # Keep carve window tightly attached to detected button body.
        target_w = min(
            int(round(slot_w * 0.80)),
            max(min_w, int(round(bw * 1.18))),
        )
        target_h = min(
            int(round(slot_h * 0.60)),
            max(min_h, int(round(bh * 1.08))),
        )
        half_w = target_w / 2.0
        half_h = target_h / 2.0
        rx0 = int(round(cx_btn - half_w))
        rx1 = int(round(cx_btn + half_w))
        ry0 = int(round(cy_btn - half_h))
        ry1 = int(round(cy_btn + half_h))
        rx0 = max(sx0, rx0)
        rx1 = min(sx1, rx1)
        ry0 = max(y0, ry0)
        ry1 = min(y1, ry1)
        # Final small inset to avoid bleeding outside rounded button edges.
        inset_x = max(0, int(round((rx1 - rx0) * 0.01)))
        inset_y = max(0, int(round((ry1 - ry0) * 0.03)))
        rx0 = min(rx1, rx0 + inset_x)
        rx1 = max(rx0, rx1 - inset_x)
        ry0 = min(ry1, ry0 + inset_y)
        ry1 = max(ry0, ry1 - inset_y)
        sub_h = ry1 - ry0
        sub_w = rx1 - rx0
        if sub_h <= 0 or sub_w <= 0:
            return False
        yy, xx = np.ogrid[:sub_h, :sub_w]
        # Rounded-rectangle carve mask: keep suppression shape aligned with UI buttons.
        rr = max(7, int(round(min(sub_w, sub_h) * 0.48)))
        inner_rect = (
            ((xx >= rr) & (xx < (sub_w - rr)))
            | ((yy >= rr) & (yy < (sub_h - rr)))
        )
        c1x, c1y = rr, rr
        c2x, c2y = sub_w - rr - 1, rr
        c3x, c3y = rr, sub_h - rr - 1
        c4x, c4y = sub_w - rr - 1, sub_h - rr - 1
        corner_tl = ((xx - c1x) ** 2 + (yy - c1y) ** 2) <= rr * rr
        corner_tr = ((xx - c2x) ** 2 + (yy - c2y) ** 2) <= rr * rr
        corner_bl = ((xx - c3x) ** 2 + (yy - c3y) ** 2) <= rr * rr
        corner_br = ((xx - c4x) ** 2 + (yy - c4y) ** 2) <= rr * rr
        carve_region = inner_rect | corner_tl | corner_tr | corner_bl | corner_br
        out[ry0:ry1, rx0:rx1] &= ~carve_region
        return True

    removed_blue = 0
    removed_yellow = 0
    # Left / middle blue buttons: "不出" / "提示"
    removed_blue += int(carve_slot(int(w * 0.24), int(w * 0.43), blue, min_frac=0.12))
    removed_blue += int(carve_slot(int(w * 0.42), int(w * 0.61), blue, min_frac=0.12))
    # Right yellow button: "出牌"
    removed_yellow += int(carve_slot(int(w * 0.60), int(w * 0.80), yellow, min_frac=0.12))

    # Two-button animation layout fallback ("提示" + "出牌"):
    # the blue/yellow buttons shift left and no "不出" button is shown.
    if removed_blue == 0:
        removed_blue += int(carve_slot(int(w * 0.31), int(w * 0.56), blue, min_frac=0.10))
    if removed_yellow == 0:
        removed_yellow += int(carve_slot(int(w * 0.55), int(w * 0.79), yellow, min_frac=0.10))

    removed_any = (removed_blue + removed_yellow) > 0

    if not removed_any:
        # Keep strict boundary safety: if slot-based detection fails, prefer no-op
        # over broad fallback that could erase non-button regions.
        pass

    result = ensure_uint8_binary(out)
    if return_removed:
        return result, ensure_uint8_binary(original & (~out))
    return result


def suppress_thin_horizontal_bridges(mask: np.ndarray) -> np.ndarray:
    """
    Break thin horizontal bridges on oversized components.

    These bridges are typically introduced by UI overlays (e.g. play button),
    causing one rank glyph to merge into a very wide connected component.
    """
    out = ensure_uint8_binary(mask).astype(bool)
    if out.sum() == 0:
        return ensure_uint8_binary(out)

    h, w = out.shape
    labels, n = ndi.label(out)
    if n == 0:
        return ensure_uint8_binary(out)
    objects = ndi.find_objects(labels)

    min_wide_bw = max(42, scaled(48, w))
    min_h = max(18, scaled(20, w))
    max_h = max(82, scaled(92, w))

    for i in range(1, n + 1):
        obj = objects[i - 1]
        if obj is None:
            continue
        y0, y1 = obj[0].start, obj[0].stop
        x0, x1 = obj[1].start, obj[1].stop
        bw = x1 - x0
        bh = y1 - y0
        if bw < min_wide_bw or bh < min_h or bh > max_h:
            continue

        comp = labels[y0:y1, x0:x1] == i
        if comp.sum() == 0:
            continue

        row_fill = comp.sum(axis=1).astype(np.float32) / max(1, bw)
        top_band_end = max(1, int(round(bh * 0.30)))
        bot_band_start = min(bh - 1, int(round(bh * 0.70)))

        bridge_rows: List[int] = []
        for yy in range(0, top_band_end):
            if row_fill[yy] >= 0.92:
                bridge_rows.append(yy)
        for yy in range(bot_band_start, bh):
            if row_fill[yy] >= 0.92:
                bridge_rows.append(yy)

        if not bridge_rows:
            continue

        bridge_rows = sorted(set(bridge_rows))
        runs: List[Tuple[int, int]] = []
        run_start = bridge_rows[0]
        run_prev = bridge_rows[0]
        for rr in bridge_rows[1:]:
            if rr == run_prev + 1:
                run_prev = rr
                continue
            runs.append((run_start, run_prev))
            run_start = rr
            run_prev = rr
        runs.append((run_start, run_prev))

        # Remove only very thin runs; keep legitimate thick glyph strokes.
        for rs, re in runs:
            if (re - rs + 1) <= 2:
                out[y0 + rs : y0 + re + 1, x0:x1] = False

    return ensure_uint8_binary(out)


def table_context_ok(
    img: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    score: float,
    strict_min_white: float,
    prompt_removed_mask: np.ndarray | None = None,
) -> bool:
    h, w = img.shape[:2]
    ctx_x1 = min(w, x1 + scaled(28, w))
    ctx_y1 = min(h, y1 + scaled(40, w))
    ctx_white_full = white_context_fraction(img[y0:ctx_y1, x0:ctx_x1])
    if ctx_white_full >= strict_min_white:
        return True

    cx = (x0 + x1) / 2.0
    is_side_lane = cx <= int(w * 0.32) or cx >= int(w * 0.68)
    is_lower_row = y0 >= int(h * 0.30)
    if not (is_side_lane and is_lower_row):
        return False

    # Side-seat lower rows are commonly affected by "play" button overlap below rank text.
    # Re-evaluate without bottom extension (only rank-height rows + right context).
    ctx_white_top = white_context_fraction(img[y0:y1, x0:ctx_x1])
    if prompt_removed_mask is not None and score >= 0.74 and ctx_white_top >= 0.50:
        prompt_overlap = int(prompt_removed_mask[y0:ctx_y1, x0:ctx_x1].sum())
        if prompt_overlap >= max(24, scaled(24, w)):
            return True
    if score >= 0.88 and ctx_white_top >= 0.48:
        return True
    if score >= 0.82 and ctx_white_top >= 0.52:
        return True
    # Fallback for mild button occlusion: slightly lower score can still be
    # trustworthy when top-row white context is very strong.
    if score >= 0.80 and ctx_white_top >= 0.60:
        return True
    # Additional tolerance for side-seat prompt-overlay frames where only the
    # lower contextual area is contaminated by button animation.
    if score >= 0.78 and ctx_white_top >= 0.62:
        return True
    # Some side-seat ranks (especially "10") become partially occluded by
    # action buttons and score lower, while the top-row card context remains
    # very strong. Allow this narrow case to avoid false card-count drop.
    if score >= 0.65 and ctx_white_top >= 0.72:
        return True
    return False


def wildcard_probe_window(
    bbox: Tuple[int, int, int, int], img_w: int, img_h: int, mode: str
) -> Tuple[int, int, int, int]:
    x0, y0, x1, y1 = bbox
    bw = x1 - x0
    bh = y1 - y0
    if mode == "hand":
        wx0 = min(img_w, x1 - scaled(2, img_w))
        wy0 = max(0, y0 + max(0, int(bh * 0.12)))
        wx1 = min(img_w, wx0 + max(12, int(bw * 1.0)))
        wy1 = min(img_h, wy0 + max(18, int(bh * 0.88)))
    else:
        wx0 = max(0, x0)
        wy0 = min(img_h, y1 - scaled(1, img_w))
        wx1 = min(img_w, wx0 + max(18, int(bw * 1.1)))
        wy1 = min(img_h, wy0 + max(18, int(bh * 0.7)))
    return wx0, wy0, wx1, wy1


def mark_wildcards(
    img: np.ndarray, results: List[DetectResult], mode: str, trump_rank: str | None = None
) -> List[DetectResult]:
    h, w = img.shape[:2]
    out: List[DetectResult] = []
    trump_rank_norm = normalize_rank_text(trump_rank) if trump_rank else None

    # For table mode, exclude central action buttons (不出/提示/出牌) from wildcard probing.
    # We intentionally derive carve geometry on an all-ones mask so removed pixels represent
    # the whole button carve region, not only text-mask pixels.
    prompt_carve_mask: np.ndarray | None = None
    if mode == "table":
        full_mask = np.ones((h, w), dtype=np.uint8)
        _, prompt_carve_mask = suppress_action_prompt_buttons(full_mask, img, return_removed=True)
        prompt_carve_mask = prompt_carve_mask.astype(bool)

    def yellow_heart_score_excluding(crop_rgb: np.ndarray, ignore_mask: np.ndarray | None) -> Tuple[int, float]:
        if crop_rgb.size == 0:
            return 0, 0.0
        rr = crop_rgb[:, :, 0]
        gg = crop_rgb[:, :, 1]
        bb = crop_rgb[:, :, 2]
        yellow = (
            (rr > 180)
            & (gg > 120)
            & (bb < 140)
            & ((rr - gg) < 120)
            & ((rr - gg) > -10)
        )
        if ignore_mask is not None:
            valid = ~ignore_mask
            valid_count = int(valid.sum())
            if valid_count <= 0:
                return 0, 0.0
            yellow &= valid
            count = int(yellow.sum())
            frac = float(count / valid_count)
            return count, frac
        count = int(yellow.sum())
        frac = float(yellow.mean()) if yellow.size else 0.0
        return count, frac

    def white_card_fraction_excluding(crop_rgb: np.ndarray, ignore_mask: np.ndarray | None) -> float:
        if crop_rgb.size == 0:
            return 0.0
        rr = crop_rgb[:, :, 0]
        gg = crop_rgb[:, :, 1]
        bb = crop_rgb[:, :, 2]
        white = (rr > 205) & (gg > 205) & (bb > 205)
        if ignore_mask is not None:
            valid = ~ignore_mask
            valid_count = int(valid.sum())
            if valid_count <= 0:
                return 0.0
            return float((white & valid).sum() / valid_count)
        return float(white.mean()) if white.size else 0.0

    for item in results:
        wx0, wy0, wx1, wy1 = wildcard_probe_window(item.bbox, w, h, mode)
        crop = img[wy0:wy1, wx0:wx1]
        ignore = None
        if mode == "table" and prompt_carve_mask is not None:
            ignore = prompt_carve_mask[wy0:wy1, wx0:wx1]
        count, frac = yellow_heart_score_excluding(crop, ignore)
        white_frac = white_card_fraction_excluding(crop, ignore)
        item_rank = normalize_rank_text(item.rank)
        is_trump_rank = trump_rank_norm is not None and item_rank == trump_rank_norm
        if mode == "hand":
            is_wildcard = is_trump_rank and count >= 80 and frac >= 0.045 and white_frac >= 0.22
        else:
            is_wildcard = is_trump_rank and count >= 80 and frac >= 0.045 and white_frac >= 0.15
        out.append(
            DetectResult(
                rank=item.rank,
                score=item.score,
                bbox=item.bbox,
                is_wildcard=is_wildcard,
            )
        )
    return out


def detect_table_ranks(
    img: np.ndarray,
    templates: Dict[str, List[np.ndarray]],
    min_score: float = 0.55,
    negative_templates: List[np.ndarray] | None = None,
    negative_min_score: float = 0.86,
) -> List[DetectResult]:
    h, w = img.shape[:2]
    text = build_text_mask_near_cards(img)
    text, prompt_removed_mask = suppress_action_prompt_buttons(text, img, return_removed=True)
    text = suppress_right_jiabei_button(text, img)
    text = suppress_center_bomb_overlay(text, img)
    text = suppress_thin_horizontal_bridges(text)

    labels, n = ndi.label(text)
    objects = ndi.find_objects(labels)
    out: List[DetectResult] = []

    min_bw = max(8, scaled(10, w))
    max_bw = max(min_bw + 1, scaled(32, w))
    near_wide_max_bw = max_bw + max(4, scaled(6, w))
    min_bh = max(16, scaled(24, w))
    max_bh = max(min_bh + 1, scaled(38, w))
    min_area = max(60, scaled(80, w))
    joker_tall_min_bw = max(10, scaled(10, w))
    joker_tall_max_bw = max(joker_tall_min_bw + 1, scaled(22, w))
    joker_tall_min_bh = max(48, scaled(58, w))
    joker_tall_max_bh = max(joker_tall_min_bh + 1, scaled(95, w))

    x_min, y_min, x_max, y_max = get_table_candidate_roi_bounds(w, h)
    top_center_joker_y_max = int(h * 0.36)
    top_center_joker_x_min = int(w * 0.36)
    top_center_joker_x_max = int(w * 0.64)
    center_self_x_min = int(w * 0.40)
    center_self_x_max = int(w * 0.60)
    center_self_y_min = int(h * 0.34)
    center_self_y_max = int(h * 0.52)

    components: List[Tuple[int, int, int, int, int, int, int, int]] = []
    for i in range(1, n + 1):
        sl = objects[i - 1]
        if sl is None:
            continue
        y0, y1 = sl[0].start, sl[0].stop
        x0, x1 = sl[1].start, sl[1].stop
        bw = x1 - x0
        bh = y1 - y0
        cx = (x0 + x1) / 2.0
        allow_center_self_joker_fragment = (
            y_max < y0 <= int(h * 0.53)
            and center_self_x_min <= cx <= center_self_x_max
            and bw <= max(22, scaled(24, w))
            and bh <= max(42, scaled(44, w))
        )
        if y0 < y_min or (y0 > y_max and not allow_center_self_joker_fragment) or x0 < x_min or x1 > x_max:
            continue
        area = int((labels[sl] == i).sum())
        components.append((i, x0, y0, x1, y1, bw, bh, area))

    consumed_component_ids: set[int] = set()

    # Some side-seat vertical JOKER texts are split into several connected components
    # (e.g. only lower "ER" survives as one fragment and gets misread as Q/6).
    # Merge narrow stacked fragments first, then classify once as a whole joker glyph.
    frag_max_bw = max(20, scaled(20, w))
    frag_max_bh = max(40, scaled(42, w))
    cluster_x_tol = max(3, scaled(5, w))
    cluster_y_span = max(45, scaled(85, w))
    merge_min_bw = max(10, scaled(10, w))
    merge_max_bw = max(18, scaled(18, w))
    merge_min_bh = max(60, scaled(60, w))
    merge_max_bh = max(100, scaled(105, w))
    side_mid_left = int(w * 0.30)
    side_mid_right = int(w * 0.70)
    merged_candidates: List[Tuple[DetectResult, set[int]]] = []

    for cid, x0, y0, x1, y1, bw, bh, area in components:
        if bw < 3 or bw > frag_max_bw or bh < 6 or bh > frag_max_bh or area < 8:
            continue
        cx = (x0 + x1) / 2.0
        members: List[Tuple[int, int, int, int, int, int, int, int]] = []
        for did, dx0, dy0, dx1, dy1, dbw, dbh, darea in components:
            if dbw > frag_max_bw or dbh > frag_max_bh or darea < 8:
                continue
            dcx = (dx0 + dx1) / 2.0
            if abs(dcx - cx) > cluster_x_tol:
                continue
            if dy1 < y0 - cluster_y_span or dy0 > y1 + cluster_y_span:
                continue
            members.append((did, dx0, dy0, dx1, dy1, dbw, dbh, darea))

        if len(members) < 4:
            continue

        ux0 = min(m[1] for m in members)
        uy0 = min(m[2] for m in members)
        ux1 = max(m[3] for m in members)
        uy1 = max(m[4] for m in members)
        ubw = ux1 - ux0
        ubh = uy1 - uy0
        if ubw < merge_min_bw or ubw > merge_max_bw or ubh < merge_min_bh or ubh > merge_max_bh:
            continue
        is_center_self_joker = (
            center_self_x_min <= ux0
            and ux1 <= center_self_x_max
            and center_self_y_min <= uy0 <= center_self_y_max
        )
        if ux0 > side_mid_left and ux1 < side_mid_right and not is_center_self_joker:
            continue

        pad = max(1, scaled(1, w))
        xx0 = max(0, ux0 - pad)
        yy0 = max(0, uy0 - pad)
        xx1 = min(w, ux1 + pad)
        yy1 = min(h, uy1 + pad)
        crop = img[yy0:yy1, xx0:xx1]
        joker_score = joker_template_score(crop, templates)
        if joker_score < 0.44:
            continue

        ctx_x1 = min(w, xx1 + scaled(26, w))
        ctx_y1 = min(h, yy1 + scaled(38, w))
        ctx_white = white_context_fraction(img[yy0:ctx_y1, xx0:ctx_x1])
        if ctx_white < 0.30:
            continue

        rank = refine_joker_rank(crop)
        member_ids = {m[0] for m in members}
        merged_candidates.append(
            (
                DetectResult(rank=rank, score=joker_score, bbox=(xx0, yy0, xx1, yy1)),
                member_ids,
            )
        )

    merged_kept: List[DetectResult] = []
    for candidate, member_ids in sorted(merged_candidates, key=lambda x: x[0].score, reverse=True):
        cx = (candidate.bbox[0] + candidate.bbox[2]) / 2
        cy = (candidate.bbox[1] + candidate.bbox[3]) / 2
        if any(
            abs(cx - (r.bbox[0] + r.bbox[2]) / 2) < scaled(8, w)
            and abs(cy - (r.bbox[1] + r.bbox[3]) / 2) < scaled(14, w)
            for r in merged_kept
        ):
            continue
        merged_kept.append(candidate)
        consumed_component_ids.update(member_ids)
        out.append(candidate)

    # In some frames, a side-seat joker may merge with neighboring pixels into
    # one oversized component and get filtered out by normal size limits.
    # Try splitting such blobs by column projection and recover a tall joker slice.
    oversized_side_min_bw = max(50, scaled(44, w))
    oversized_side_max_bw = max(oversized_side_min_bw + 1, scaled(90, w))
    oversized_side_min_bh = max(62, scaled(56, w))
    oversized_side_max_bh = max(oversized_side_min_bh + 1, scaled(110, w))
    oversized_side_y_min = int(h * 0.18)
    oversized_side_y_max = int(h * 0.55)
    oversized_side_x_left = int(w * 0.27)
    oversized_side_x_right = int(w * 0.73)
    oversized_seg_min_w = max(10, scaled(9, w))
    oversized_seg_max_w = max(22, scaled(23, w))
    for cid, x0, y0, x1, y1, bw, bh, area in components:
        if cid in consumed_component_ids:
            continue
        cx = (x0 + x1) / 2.0
        if not (oversized_side_min_bw <= bw <= oversized_side_max_bw):
            continue
        if not (oversized_side_min_bh <= bh <= oversized_side_max_bh):
            continue
        if not (oversized_side_y_min <= y0 <= oversized_side_y_max):
            continue
        if not (cx <= oversized_side_x_left or cx >= oversized_side_x_right):
            continue

        comp_mask = labels[y0:y1, x0:x1] == cid
        col_score = comp_mask.sum(axis=0)
        if col_score.size == 0:
            continue
        peak = int(col_score.max())
        if peak < 10:
            continue
        col_thr = max(10, int(round(peak * 0.20)))
        segments: List[Tuple[int, int]] = []
        in_seg = False
        seg_start = 0
        for xx, val in enumerate(col_score):
            if val >= col_thr and not in_seg:
                seg_start = xx
                in_seg = True
            elif in_seg and val < col_thr:
                if xx - seg_start >= oversized_seg_min_w:
                    segments.append((seg_start, xx))
                in_seg = False
        if in_seg and len(col_score) - seg_start >= oversized_seg_min_w:
            segments.append((seg_start, len(col_score)))

        best_candidate: DetectResult | None = None
        best_score = -1.0
        for sx0, sx1 in segments:
            sw = sx1 - sx0
            if sw < oversized_seg_min_w or sw > oversized_seg_max_w:
                continue
            pad = max(1, scaled(1, w))
            xx0 = max(0, x0 + sx0 - pad)
            xx1 = min(w, x0 + sx1 + pad)
            yy0 = max(0, y0 - pad)
            yy1 = min(h, y1 + pad)
            crop = img[yy0:yy1, xx0:xx1]
            joker_score = joker_template_score(crop, templates)
            if joker_score < 0.62:
                continue

            ctx_x1 = min(w, xx1 + scaled(26, w))
            ctx_y1 = min(h, yy1 + scaled(38, w))
            ctx_white = white_context_fraction(img[yy0:ctx_y1, xx0:ctx_x1])
            if ctx_white < 0.22:
                continue

            rank = refine_joker_rank(crop)
            if joker_score > best_score:
                best_score = joker_score
                best_candidate = DetectResult(rank=rank, score=joker_score, bbox=(xx0, yy0, xx1, yy1))

        if best_candidate is not None:
            out.append(best_candidate)
            consumed_component_ids.add(cid)

    # Top-seat vertical JOKER can also merge with surrounding pixels into one
    # oversized center blob, then get dropped by normal size/white filters.
    # Split by column projection and recover a tall/narrow joker slice.
    oversized_top_min_bw = max(46, scaled(40, w))
    oversized_top_max_bw = max(oversized_top_min_bw + 1, scaled(92, w))
    oversized_top_min_bh = max(58, scaled(54, w))
    oversized_top_max_bh = max(oversized_top_min_bh + 1, scaled(116, w))
    oversized_top_y_min = int(h * 0.15)
    oversized_top_y_max = int(h * 0.40)
    oversized_top_x_min = int(w * 0.34)
    oversized_top_x_max = int(w * 0.66)
    oversized_top_seg_min_w = max(10, scaled(8, w))
    oversized_top_seg_max_w = max(20, scaled(21, w))
    oversized_top_seg_min_aspect = 3.2
    for cid, x0, y0, x1, y1, bw, bh, area in components:
        if cid in consumed_component_ids:
            continue
        cx = (x0 + x1) / 2.0
        if not (oversized_top_min_bw <= bw <= oversized_top_max_bw):
            continue
        if not (oversized_top_min_bh <= bh <= oversized_top_max_bh):
            continue
        if not (oversized_top_y_min <= y0 <= oversized_top_y_max):
            continue
        if not (oversized_top_x_min <= cx <= oversized_top_x_max):
            continue

        comp_mask = labels[y0:y1, x0:x1] == cid
        col_score = comp_mask.sum(axis=0)
        if col_score.size == 0:
            continue
        peak = int(col_score.max())
        if peak < 10:
            continue
        col_thr = max(10, int(round(peak * 0.24)))
        segments: List[Tuple[int, int]] = []
        in_seg = False
        seg_start = 0
        for xx, val in enumerate(col_score):
            if val >= col_thr and not in_seg:
                seg_start = xx
                in_seg = True
            elif in_seg and val < col_thr:
                if xx - seg_start >= oversized_top_seg_min_w:
                    segments.append((seg_start, xx))
                in_seg = False
        if in_seg and len(col_score) - seg_start >= oversized_top_seg_min_w:
            segments.append((seg_start, len(col_score)))

        best_candidate: DetectResult | None = None
        best_score = -1.0
        for sx0, sx1 in segments:
            sw = sx1 - sx0
            if sw < oversized_top_seg_min_w or sw > oversized_top_seg_max_w:
                continue
            pad = max(1, scaled(1, w))
            xx0 = max(0, x0 + sx0 - pad)
            xx1 = min(w, x0 + sx1 + pad)
            yy0 = max(0, y0 - pad)
            yy1 = min(h, y1 + pad)
            seg_w = max(1, xx1 - xx0)
            seg_h = max(1, yy1 - yy0)
            if (seg_h / seg_w) < oversized_top_seg_min_aspect:
                continue

            crop = img[yy0:yy1, xx0:xx1]
            joker_score = joker_template_score(crop, templates)
            if joker_score < 0.62:
                continue

            ctx_x1 = min(w, xx1 + scaled(26, w))
            ctx_y1 = min(h, yy1 + scaled(38, w))
            ctx_white = white_context_fraction(img[yy0:ctx_y1, xx0:ctx_x1])
            if ctx_white < 0.28:
                continue

            rank = refine_joker_rank(crop)
            if joker_score > best_score:
                best_score = joker_score
                best_candidate = DetectResult(rank=rank, score=joker_score, bbox=(xx0, yy0, xx1, yy1))

        if best_candidate is not None:
            out.append(best_candidate)
            consumed_component_ids.add(cid)

    # Handle short-lived center overlays that merge two self-seat ranks into one wide blob
    # (e.g. "6 6" under a banner). Split by column projection and classify each slice.
    split_source_ids: set[int] = set()
    synthetic_components: List[Tuple[int, int, int, int, int, int, int, int]] = []
    synthetic_id = -1
    split_bw_max = max(120, scaled(140, w))
    split_bh_min = max(22, scaled(24, w))
    split_bh_max = max(44, scaled(52, w))
    split_y_min = int(h * 0.34)
    split_y_max = int(h * 0.50)
    split_x_min = int(w * 0.32)
    split_x_max = int(w * 0.68)
    seg_min_w = max(10, min_bw - scaled(2, w))
    seg_max_w = max_bw + scaled(4, w)
    seg_min_area = max(80, int(min_area * 0.42))
    for i, x0, y0, x1, y1, bw, bh, area in components:
        cx = (x0 + x1) / 2.0
        if not (bw > max_bw and bw <= split_bw_max):
            continue
        if not (split_bh_min <= bh <= split_bh_max):
            continue
        if not (split_y_min <= y0 <= split_y_max):
            continue
        if not (split_x_min <= cx <= split_x_max):
            continue

        comp_mask = labels[y0:y1, x0:x1] == i
        col_score = comp_mask.sum(axis=0)
        if col_score.size == 0:
            continue
        peak = int(col_score.max())
        if peak < 8:
            continue
        col_thr = max(6, int(round(peak * 0.34)))
        segments: List[Tuple[int, int]] = []
        in_seg = False
        seg_start = 0
        for xx, val in enumerate(col_score):
            if val >= col_thr and not in_seg:
                seg_start = xx
                in_seg = True
            elif in_seg and val < col_thr:
                if xx - seg_start >= seg_min_w:
                    segments.append((seg_start, xx))
                in_seg = False
        if in_seg and len(col_score) - seg_start >= seg_min_w:
            segments.append((seg_start, len(col_score)))

        seg_count = 0
        for sx0, sx1 in segments:
            sw = sx1 - sx0
            if sw < seg_min_w or sw > seg_max_w:
                continue
            seg_area = int(comp_mask[:, sx0:sx1].sum())
            if seg_area < seg_min_area:
                continue
            synthetic_components.append(
                (synthetic_id, x0 + sx0, y0, x0 + sx1, y1, sw, bh, seg_area)
            )
            synthetic_id -= 1
            seg_count += 1
        if seg_count >= 2:
            split_source_ids.add(i)

    components_for_classify = [c for c in components if c[0] not in split_source_ids]
    components_for_classify.extend(synthetic_components)
    # Animation overlays can merge rank+noise into an oversized blob.
    # In that case, try a fixed-size top-left rank crop instead of dropping it.
    oversized_rank_max_bw = max(max_bw + scaled(30, w), scaled(68, w))
    oversized_rank_max_bh = max(max_bh + scaled(34, w), scaled(76, w))

    for i, x0, y0, x1, y1, bw, bh, area in components_for_classify:
        if i in consumed_component_ids:
            continue
        is_tall_joker_shape = (
            joker_tall_min_bw <= bw <= joker_tall_max_bw and joker_tall_min_bh <= bh <= joker_tall_max_bh
        )
        is_tall_rank_with_suit = (
            min_bw <= bw <= max_bw
            and max_bh < bh < joker_tall_min_bh
            and area >= min_area
        )
        is_near_wide_rank = (
            max_bw < bw <= near_wide_max_bw
            and min_bh <= bh <= max_bh
            and area >= min_area
        )
        is_oversized_rank_merge = (
            bw > max_bw
            and bh > max_bh
            and bw <= oversized_rank_max_bw
            and bh <= oversized_rank_max_bh
            and area >= min_area
        )
        if bw < min_bw or bw > max_bw or bh < min_bh or bh > max_bh or area < min_area:
            if (
                not is_tall_joker_shape
                and not is_tall_rank_with_suit
                and not is_near_wide_rank
                and not is_oversized_rank_merge
            ):
                continue

        pad = max(1, scaled(1, w))
        xx0 = max(0, x0 - pad)
        yy0 = max(0, y0 - pad)
        xx1 = min(w, x1 + pad)
        yy1 = min(h, y1 + pad)

        if is_near_wide_rank or is_oversized_rank_merge:
            # Use compact top-left crops with a few candidate widths.
            # A single fixed width can miss side-seat ranks when merged blobs contain
            # extra suit/button pixels; select the best non-joker classification.
            rank_crop_h = max(min_bh, max_bh)
            rank_y1 = min(h, yy0 + rank_crop_h)
            crop_widths = sorted(
                {
                    max(min_bw, int(round(max_bw * 0.56))),
                    max(min_bw, int(round(max_bw * 0.66))),
                    max(min_bw, int(round(max_bw * 0.74))),
                    max(min_bw, int(round(max_bw * 0.84))),
                    max(min_bw, int(round(max_bw * 0.94))),
                    max(min_bw, int(round(max_bw * 1.00))),
                }
            )

            best_rank = ""
            best_score = -1.0
            best_x1 = xx0
            for crop_w in crop_widths:
                rank_x1 = min(w, xx0 + crop_w)
                pred = classify_rank(img[yy0:rank_y1, xx0:rank_x1], templates)
                if pred is None:
                    continue
                rank, score = pred
                if rank in {"JOKER", "BLACK_JOKER", "RED_JOKER"} or score < min_score:
                    continue
                if not table_context_ok(
                    img,
                    xx0,
                    yy0,
                    rank_x1,
                    rank_y1,
                    score,
                    strict_min_white=0.35,
                    prompt_removed_mask=prompt_removed_mask,
                ):
                    continue
                if score > best_score:
                    best_rank = rank
                    best_score = score
                    best_x1 = rank_x1

            if best_rank == "":
                continue
            out.append(DetectResult(rank=best_rank, score=best_score, bbox=(xx0, yy0, best_x1, rank_y1)))
            continue

        if is_tall_rank_with_suit:
            # Center-seat JOKER can be truncated by animation and appear as a
            # narrow/tall fragment (e.g. only lower "OKER"), which falls into
            # this branch and was previously dropped by non-joker-only logic.
            # Try a dedicated joker recovery first, then fallback to normal rank.
            center_lane = int(w * 0.40) <= ((x0 + x1) / 2.0) <= int(w * 0.62)
            glyph_aspect = float(bh / max(1, bw))
            if center_lane and glyph_aspect >= 2.6:
                crop_full = img[yy0:yy1, xx0:xx1]
                joker_score = joker_template_score(crop_full, templates)
                if joker_score >= 0.52:
                    ctx_x1 = min(w, xx1 + scaled(26, w))
                    ctx_y1 = min(h, yy1 + scaled(38, w))
                    ctx_white = white_context_fraction(img[yy0:ctx_y1, xx0:ctx_x1])
                    if ctx_white >= 0.30:
                        rank = refine_joker_rank(crop_full)
                        out.append(DetectResult(rank=rank, score=joker_score, bbox=(xx0, yy0, xx1, yy1)))
                        continue

            rank_yy1 = min(h, y0 + max_bh)
            pred = classify_rank(img[yy0:rank_yy1, xx0:xx1], templates)
            if pred is None:
                continue
            rank, score = pred
            # NOTE: Temporarily disable the strict joker-filter in this branch.
            # Original intent was to avoid UI/noise being misread as joker.
            # if rank in {"JOKER", "BLACK_JOKER", "RED_JOKER"} or score < min_score:
            #     continue
            if score < min_score:
                continue
            strict_white = 0.30 if rank in {"JOKER", "BLACK_JOKER", "RED_JOKER"} else 0.45
            if not table_context_ok(
                img,
                xx0,
                yy0,
                xx1,
                rank_yy1,
                score,
                strict_min_white=strict_white,
                prompt_removed_mask=prompt_removed_mask,
            ):
                # Side/center tall joker fragments can pass template matching
                # but fail strict white-context due to transient overlays.
                is_joker_rank = rank in {"JOKER", "BLACK_JOKER", "RED_JOKER"}
                cx = (x0 + x1) / 2.0
                is_side_lane = cx <= int(w * 0.32) or cx >= int(w * 0.68)
                if (
                    is_joker_rank
                    and (center_lane or is_side_lane)
                    and glyph_aspect >= 2.4
                    and bw <= max(24, scaled(24, w))
                ):
                    crop_full = img[yy0:yy1, xx0:xx1]
                    joker_score = joker_template_score(crop_full, templates)
                    if joker_score >= 0.50:
                        ctx_x1 = min(w, xx1 + scaled(26, w))
                        ctx_y1 = min(h, yy1 + scaled(38, w))
                        ctx_white = white_context_fraction(img[yy0:ctx_y1, xx0:ctx_x1])
                        if ctx_white >= 0.30:
                            rank = refine_joker_rank(crop_full)
                            out.append(
                                DetectResult(rank=rank, score=max(score, joker_score), bbox=(xx0, yy0, xx1, yy1))
                            )
                            continue
                continue
            out.append(DetectResult(rank=rank, score=score, bbox=(xx0, yy0, xx1, rank_yy1)))
            continue

        if is_tall_joker_shape:
            crop = img[yy0:yy1, xx0:xx1]
            joker_score = joker_template_score(crop, templates)
            if joker_score < 0.42:
                continue

            # Keep tall vertical JOKER rank text on table cards.
            ctx_x1 = min(w, xx1 + scaled(26, w))
            ctx_y1 = min(h, yy1 + scaled(38, w))
            ctx_white = white_context_fraction(img[yy0:ctx_y1, xx0:ctx_x1])
            if ctx_white < 0.30:
                continue

            rank = refine_joker_rank(crop)
            out.append(DetectResult(rank=rank, score=joker_score, bbox=(xx0, yy0, xx1, yy1)))
            continue

        pred = classify_rank(img[yy0:yy1, xx0:xx1], templates)
        if pred is None:
            continue
        rank, score = pred
        if score < min_score:
            continue
        strict_white = 0.30 if rank in {"JOKER", "BLACK_JOKER", "RED_JOKER"} else 0.45

        # Rank text on a real table card should be accompanied by enough white card background
        # to its right/bottom. This removes false hits on center UI texts/countdown badges.
        if not table_context_ok(
            img,
            xx0,
            yy0,
            xx1,
            yy1,
            score,
            strict_min_white=strict_white,
            prompt_removed_mask=prompt_removed_mask,
        ):
            # Top-center vertical JOKER can be split into narrow fragments that still
            # classify well as JOKER, but fail full-context white checks.
            # Allow only high-confidence joker-like fragments in top-center lane.
            is_joker_rank = rank in {"BLACK_JOKER", "RED_JOKER", "JOKER"}
            bw0 = xx1 - xx0
            bh0 = yy1 - yy0
            cx0 = (xx0 + xx1) / 2.0
            if not is_joker_rank:
                continue
            if score < 0.72:
                continue
            if not (yy0 <= top_center_joker_y_max and top_center_joker_x_min <= cx0 <= top_center_joker_x_max):
                continue
            if bw0 > max(20, scaled(22, w)):
                continue
            if bh0 < max(24, scaled(26, w)):
                continue
            if (bh0 / max(1, bw0)) < 1.8:
                continue

            ctx_x1 = min(w, xx1 + scaled(26, w))
            ctx_top = white_context_fraction(img[yy0:yy1, xx0:ctx_x1])
            joker_score = joker_template_score(img[yy0:yy1, xx0:xx1], templates)
            if joker_score < 0.52:
                continue
            # Tight fallback for top-center joker:
            # keep the default white-context floor, but allow a slightly lower one
            # for very high-confidence joker matches.
            ctx_top_min = 0.50
            if score >= 0.90 and joker_score >= 0.90:
                ctx_top_min = 0.40
            if ctx_top < ctx_top_min:
                continue

        out.append(DetectResult(rank=rank, score=score, bbox=(xx0, yy0, xx1, yy1)))

    # Generic wide-blob rank-slice rescue:
    # Some rank glyphs merge with adjacent UI/edge pixels into a wide component,
    # so normal width gates drop them. For any such blob, split by column
    # projection and classify compact vertical slices as rank candidates.
    wide_blob_min_score = 0.70
    wide_blob_min_white = 0.56
    wide_blob_min_bw = max(max_bw + scaled(6, w), scaled(40, w))
    wide_blob_max_bw = max(wide_blob_min_bw + 1, scaled(96, w))
    wide_blob_min_bh = max(18, min_bh - scaled(6, w))
    wide_blob_max_bh = max(wide_blob_min_bh + 1, scaled(48, w))
    wide_blob_seg_min_w = max(10, scaled(10, w))
    wide_blob_seg_max_w = max(24, scaled(24, w))
    wide_blob_seg_min_aspect = 1.20
    wide_blob_local_gap = max(12, scaled(14, w))
    # Detect center warm explosion activity (e.g., bomb animation) and only
    # then relax wide-blob rescue for self-center merged components.
    rr = img[:, :, 0]
    gg = img[:, :, 1]
    bb = img[:, :, 2]
    mm = np.maximum.reduce([rr, gg, bb])
    warm_center = (
        (rr > 150)
        & (gg > 80)
        & (bb < 170)
        & ((rr - gg) > 8)
        & ((rr - bb) > 20)
        & (mm > 175)
    )
    warm_lane = np.zeros_like(warm_center, dtype=bool)
    warm_lane[int(h * 0.16) : int(h * 0.50), int(w * 0.34) : int(w * 0.67)] = True
    bomb_center_active = float((warm_center & warm_lane).mean()) >= 0.006

    def has_local_detection_for_blob(x0: int, y0: int, x1: int, y1: int) -> bool:
        for it in out:
            cx = (it.bbox[0] + it.bbox[2]) / 2.0
            cy = (it.bbox[1] + it.bbox[3]) / 2.0
            if (x0 - wide_blob_local_gap) <= cx <= (x1 + wide_blob_local_gap) and (
                (y0 - wide_blob_local_gap) <= cy <= (y1 + wide_blob_local_gap)
            ):
                return True
        return False

    def best_wide_blob_slice_candidate(
        cid: int, x0: int, y0: int, x1: int, y1: int, bw: int, bh: int
    ) -> DetectResult | None:
        if cid in consumed_component_ids:
            return None
        cx_blob = (x0 + x1) / 2.0
        center_blob = (
            int(w * 0.38) <= cx_blob <= int(w * 0.62)
            and int(h * 0.22) <= y0 <= int(h * 0.46)
        )
        local_max_bw = wide_blob_max_bw
        local_min_score = wide_blob_min_score
        local_min_white = wide_blob_min_white
        if bomb_center_active and center_blob:
            local_max_bw = max(local_max_bw, scaled(128, w))
            local_min_score = min(local_min_score, 0.66)
            local_min_white = min(local_min_white, 0.34)

        if bw < wide_blob_min_bw or bw > local_max_bw:
            return None
        if bh < wide_blob_min_bh or bh > wide_blob_max_bh:
            return None
        if has_local_detection_for_blob(x0, y0, x1, y1):
            return None

        comp_mask = labels[y0:y1, x0:x1] == cid
        col_score = comp_mask.sum(axis=0)
        if col_score.size == 0:
            return None
        peak = int(col_score.max())
        if peak < 8:
            return None

        col_thr = max(8, int(round(peak * 0.24)))
        segments: List[Tuple[int, int]] = []
        in_seg = False
        seg_start = 0
        for xx, val in enumerate(col_score):
            if val >= col_thr and not in_seg:
                seg_start = xx
                in_seg = True
            elif in_seg and val < col_thr:
                if xx - seg_start >= wide_blob_seg_min_w:
                    segments.append((seg_start, xx))
                in_seg = False
        if in_seg and len(col_score) - seg_start >= wide_blob_seg_min_w:
            segments.append((seg_start, len(col_score)))

        best: DetectResult | None = None
        for sx0, sx1 in segments:
            sw = sx1 - sx0
            seg_max_w = wide_blob_seg_max_w
            if bomb_center_active and center_blob:
                seg_max_w = max(seg_max_w, scaled(30, w))
            if sw < wide_blob_seg_min_w or sw > seg_max_w:
                continue
            pad = max(1, scaled(1, w))
            xx0 = max(0, x0 + sx0 - pad)
            xx1 = min(w, x0 + sx1 + pad)
            yy0 = max(0, y0 - pad)
            yy1 = min(h, y1 + pad)
            seg_w = max(1, xx1 - xx0)
            seg_h = max(1, yy1 - yy0)
            if (seg_h / seg_w) < wide_blob_seg_min_aspect:
                continue

            pred = classify_rank(img[yy0:yy1, xx0:xx1], templates)
            if pred is None:
                continue
            rank, score = pred
            if rank in {"JOKER", "BLACK_JOKER", "RED_JOKER"} or score < local_min_score:
                continue

            if not table_context_ok(
                img,
                xx0,
                yy0,
                xx1,
                    yy1,
                    score,
                    strict_min_white=local_min_white,
                    prompt_removed_mask=prompt_removed_mask,
                ):
                continue

            cand = DetectResult(rank=rank, score=score, bbox=(xx0, yy0, xx1, yy1))
            if best is None or cand.score > best.score:
                best = cand
        return best

    for cid, x0, y0, x1, y1, bw, bh, _ in components:
        cand = best_wide_blob_slice_candidate(cid, x0, y0, x1, y1, bw, bh)
        if cand is not None:
            out.append(cand)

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

    negatives = negative_templates or []
    if negatives:
        filtered: List[DetectResult] = []
        for item in final:
            x0, y0, x1, y1 = item.bbox
            score = negative_template_score(img[y0:y1, x0:x1], negatives)
            if score >= negative_min_score:
                # Explosion frames can tint top-center joker cards with warm red light.
                # In this narrow case, negative templates may over-match and wrongly
                # suppress a real joker. Allow a context-aware bypass.
                is_joker = item.rank in {"JOKER", "BLACK_JOKER", "RED_JOKER"}
                cx = (x0 + x1) / 2.0
                is_top_center = (
                    y0 <= int(h * 0.40)
                    and int(w * 0.34) <= cx <= int(w * 0.66)
                )
                if is_joker and is_top_center:
                    ctx_x1 = min(w, x1 + scaled(26, w))
                    ctx_y1 = min(h, y1 + scaled(38, w))
                    ctx_white_ctx = white_context_fraction(img[y0:ctx_y1, x0:ctx_x1])
                    joker_score = joker_template_score(img[y0:y1, x0:x1], templates)
                    if ctx_white_ctx >= 0.42 and joker_score >= 0.70:
                        filtered.append(item)
                continue
            filtered.append(item)
        final = filtered

    return final


def smooth_column_predictions(results: List[DetectResult]) -> List[DetectResult]:
    grouped: Dict[int, List[DetectResult]] = defaultdict(list)
    for r in results:
        grouped[r.bbox[0]].append(r)

    def force_singleton_outlier_to_mode(items: List[DetectResult]) -> List[DetectResult]:
        """
        In one x-column, stacked cards are expected to share the same rank.
        If a dense column has only one non-joker outlier, rewrite it to mode.
        """
        if len(items) < 4:
            return items

        normal_items = [
            x
            for x in items
            if x.rank not in {"JOKER", "BLACK_JOKER", "RED_JOKER"} and not x.is_wildcard
        ]
        if len(normal_items) < 4:
            return items

        rank_counts = Counter(x.rank for x in normal_items)
        if len(rank_counts) != 2:
            return items
        major_rank, major_count = rank_counts.most_common(1)[0]
        minor_rank, minor_count = min(rank_counts.items(), key=lambda kv: kv[1])
        if major_count < len(normal_items) - 1 or minor_count != 1:
            return items

        major_scores = [x.score for x in normal_items if x.rank == major_rank]
        minor_items = [x for x in normal_items if x.rank == minor_rank]
        if not major_scores or len(minor_items) != 1:
            return items
        major_avg = float(sum(major_scores) / len(major_scores))
        minor_item = minor_items[0]

        # Only rewrite when the singleton is clearly weaker than the column mode.
        # This prevents overriding high-confidence top cards (e.g. 8* over 7/7/7).
        if major_avg < 0.80:
            return items
        if minor_item.score >= 0.84:
            return items
        if minor_item.score >= major_avg - 0.10:
            return items

        patched: List[DetectResult] = []
        patched_once = False
        for item in items:
            if (
                not patched_once
                and item.rank == minor_rank
                and item.rank not in {"JOKER", "BLACK_JOKER", "RED_JOKER"}
                and not item.is_wildcard
            ):
                patched.append(
                    DetectResult(
                        rank=major_rank,
                        score=item.score,
                        bbox=item.bbox,
                        is_wildcard=item.is_wildcard,
                    )
                )
                patched_once = True
            else:
                patched.append(item)
        return patched

    out: List[DetectResult] = []
    for _, items in grouped.items():
        items.sort(key=lambda x: x.bbox[1])
        items = force_singleton_outlier_to_mode(items)
        ranks = [x.rank for x in items if x.rank not in {"JOKER", "BLACK_JOKER", "RED_JOKER"}]
        mode_rank = ""
        mode_count = 0
        if len(ranks) >= 3:
            mode_rank, mode_count = Counter(ranks).most_common(1)[0]
        for item in items:
            rank = item.rank
            if mode_count >= 2 and rank != mode_rank and item.score < 0.76 and not item.is_wildcard:
                # Helps stacked same-rank columns (e.g. K/K/K, Q/Q/Q).
                rank = mode_rank
            out.append(
                DetectResult(
                    rank=rank,
                    score=item.score,
                    bbox=item.bbox,
                    is_wildcard=item.is_wildcard,
                )
            )

        # For two-card stacked columns, top rank is often partially occluded.
        # If top confidence is weak and bottom is strong, trust bottom rank.
        if len(items) == 2:
            top, bottom = items[0], items[1]
            y_gap = bottom.bbox[1] - top.bbox[1]
            if (
                24 <= y_gap <= 60
                and bottom.score >= 0.72
                and top.rank != bottom.rank
                and not top.is_wildcard
                and not bottom.is_wildcard
                and (top.score < 0.70 or top.score + 0.15 < bottom.score)
            ):
                out = [
                    DetectResult(
                        rank=bottom.rank,
                        score=top.score,
                        bbox=top.bbox,
                        is_wildcard=top.is_wildcard,
                    )
                    if (r.bbox == top.bbox)
                    else r
                    for r in out
                ]
    out.sort(key=lambda x: (x.bbox[0], x.bbox[1]))
    return out


def detect_hand_ranks(
    img: np.ndarray,
    templates: Dict[str, List[np.ndarray]],
    min_score: float = 0.42,
    negative_templates: List[np.ndarray] | None = None,
    negative_min_score: float = 0.86,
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

    negatives = negative_templates or []
    results: List[DetectResult] = []
    for edge_x, top_y in starts:
        x0 = min(w - 1, edge_x + scaled(2, w))
        y0_abs = min(h - 1, top_y + scaled(2, w))
        x1 = min(w, x0 + win_w)
        y1 = min(h, y0_abs + win_h)
        crop = img[y0_abs:y1, x0:x1]
        pred = classify_rank(crop, templates)
        if pred is None:
            continue
        rank, score = pred
        if score < min_score:
            continue
        if negatives:
            neg_score = negative_template_score(crop, negatives)
            if neg_score >= negative_min_score:
                continue
        results.append(DetectResult(rank=rank, score=score, bbox=(x0, y0_abs, x1, y1)))

    return results


def draw_debug(img: np.ndarray, results: Iterable[DetectResult], output_path: Path) -> None:
    pil = Image.fromarray(img)
    draw = ImageDraw.Draw(pil)
    for r in results:
        x0, y0, x1, y1 = r.bbox
        draw.rectangle([x0, y0, x1, y1], outline=(255, 0, 0), width=2)
        suffix = "*" if r.is_wildcard else ""
        draw.text((x0, max(0, y0 - 14)), f"{r.rank}{suffix}:{r.score:.2f}", fill=(255, 255, 0))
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
    parser.add_argument(
        "--trump-rank",
        default="",
        help="Optional trump rank override: 2-10,J,Q,K,A.",
    )
    parser.add_argument(
        "--trump-templates",
        default=DEFAULT_TRUMP_TEMPLATE_DIR,
        help="Template directory for top-left trump indicator OCR (pre-cropped templates).",
    )
    parser.add_argument(
        "--trump-min-score",
        type=float,
        default=0.75,
        help="Min confidence for automatic trump indicator recognition.",
    )
    parser.add_argument(
        "--negative-templates",
        default=DEFAULT_NEGATIVE_TEMPLATE_DIR,
        help="Negative template directory used to reject known false overlays.",
    )
    parser.add_argument(
        "--negative-min-score",
        type=float,
        default=0.86,
        help="Min negative-template IoU to reject a table candidate.",
    )
    parser.add_argument("--debug-out", default="", help="Optional output path for debug visualization.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    image_path = Path(args.image)
    template_dir = Path(args.templates)
    bootstrap_ref = Path(args.bootstrap_ref)
    trump_template_dir = Path(args.trump_templates)
    negative_template_dir = Path(args.negative_templates)

    if not image_path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    if not bootstrap_ref.exists() and (not template_dir.exists() or not list(template_dir.glob("*.png"))):
        raise FileNotFoundError(
            f"Template dir is empty and bootstrap reference is missing: {bootstrap_ref}"
        )
    ensure_templates(template_dir, bootstrap_ref)

    templates = load_templates(template_dir)
    if not templates:
        raise RuntimeError("No templates loaded. Check template directory.")
    ensure_negative_templates(negative_template_dir)
    negative_templates = load_negative_templates(negative_template_dir)

    img = load_rgb(image_path)
    trump_rank = normalize_rank_text(args.trump_rank) if args.trump_rank else None
    trump_confidence = 1.0 if trump_rank else 0.0
    if trump_rank is not None and trump_rank not in TRUMP_RANKS:
        raise ValueError(f"--trump-rank must be one of {sorted(TRUMP_RANKS)}")
    if trump_rank is None:
        ensure_trump_templates(trump_template_dir)
        trump_templates = load_trump_templates(trump_template_dir)
        trump_rank, trump_confidence = detect_trump_rank(
            img, trump_templates, min_score=args.trump_min_score
        )

    hand_base_results = detect_hand_ranks(
        img,
        templates,
        negative_templates=negative_templates,
        negative_min_score=args.negative_min_score,
    )
    results = smooth_column_predictions(
        mark_wildcards(img, hand_base_results, mode="hand", trump_rank=trump_rank)
    )
    table_results = mark_wildcards(
        img,
        detect_table_ranks(
            img,
            templates,
            negative_templates=negative_templates,
            negative_min_score=args.negative_min_score,
        ),
        mode="table",
        trump_rank=trump_rank,
    )

    hand_ranks = [r.rank for r in results]
    table_ranks = [r.rank for r in table_results]
    hand_cards = [{"rank": r.rank, "wildcard": r.is_wildcard} for r in results]
    table_cards = [{"rank": r.rank, "wildcard": r.is_wildcard} for r in table_results]
    counts = dict(sorted(Counter(hand_ranks).items()))
    table_counts = dict(sorted(Counter(table_ranks).items()))
    wildcard_count = sum(1 for r in [*results, *table_results] if r.is_wildcard)
    output = {
        "image": str(image_path),
        "detected_count": len(results) + len(table_results),
        "hand_detected_count": len(results),
        "table_detected_count": len(table_results),
        "trump_rank": trump_rank,
        "trump_confidence": round(trump_confidence, 4),
        "wildcard_count": wildcard_count,
        "hand_ranks": hand_ranks,
        "table_ranks": table_ranks,
        "hand_cards": hand_cards,
        "table_cards": table_cards,
        "rank_counts": counts,
        "table_rank_counts": table_counts,
        "detections": [
            {
                "rank": r.rank,
                "wildcard": r.is_wildcard,
                "score": round(r.score, 4),
                "bbox": list(r.bbox),
            }
            for r in results
        ],
        "table_detections": [
            {
                "rank": r.rank,
                "wildcard": r.is_wildcard,
                "score": round(r.score, 4),
                "bbox": list(r.bbox),
            }
            for r in table_results
        ],
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))

    if args.debug_out:
        draw_debug(img, [*results, *table_results], Path(args.debug_out))


if __name__ == "__main__":
    main()
