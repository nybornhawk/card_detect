#!/usr/bin/env python3
"""
Realtime event stream for Guandan card recognition.

It reuses the rank/wildcard recognizer and emits de-duplicated events:
  - init_hand: one-time stable self hand capture
  - play: a seat's table cards become stable and differ from last emitted
  - clear: a seat's previously emitted table cards disappear stably

Examples:
  python realtime_card_events.py --jsonl events.jsonl
  python realtime_card_events.py --frame-dir d:\\frames --jsonl events.jsonl
"""

from __future__ import annotations

import argparse
import glob
import json
import shutil
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageGrab

from recognize_card_ranks import (
    DEFAULT_NEGATIVE_TEMPLATE_DIR,
    DEFAULT_TRUMP_TEMPLATE_DIR,
    DetectResult,
    TRUMP_RANKS,
    detect_hand_ranks,
    detect_trump_rank,
    detect_table_ranks,
    ensure_negative_templates,
    ensure_trump_templates,
    ensure_templates,
    load_negative_templates,
    load_templates,
    load_trump_templates,
    mark_wildcards,
    normalize_rank_text,
    smooth_column_predictions,
)


SEATS = ("left", "top", "right", "self")
RANK_ORDER = {
    "2": 2,
    "3": 3,
    "4": 4,
    "5": 5,
    "6": 6,
    "7": 7,
    "8": 8,
    "9": 9,
    "10": 10,
    "J": 11,
    "Q": 12,
    "K": 13,
    "A": 14,
    "BLACK_JOKER": 29,
    "RED_JOKER": 30,
    "JOKER": 30,
}
NON_JOKER_RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]
JOKER_RANKS = {"BLACK_JOKER", "RED_JOKER", "JOKER"}
SEQ_ORDERS = [
    ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"],
    ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"],
]
PATTERN_PRIORITY = {
    "single": 10,
    "pair": 20,
    "triplet": 30,
    "triplet_with_pair": 40,
    "straight5": 50,
    "triple_pairs": 60,
    "steel_plate": 70,
    "bomb": 80,
    "tianwang_bomb": 90,
}
PATTERN_TARGET_CACHE: Dict[int, List[Tuple[str, Dict[str, int]]]] = {}


@dataclass
class CardItem:
    rank: str
    wildcard: bool


@dataclass
class Event:
    ts: float
    frame_id: int
    event_id: int
    frame_event_idx: int
    type: str
    player: str
    cards: List[CardItem]
    signature: str
    confidence: float
    trump_rank: str = ""
    hand_snapshot_frame_id: Optional[int] = None


def draw_debug_split_sources(
    img: np.ndarray,
    hand_results: Iterable[DetectResult],
    table_results: Iterable[DetectResult],
    output_path: Path,
) -> None:
    pil = Image.fromarray(img)
    draw = ImageDraw.Draw(pil)

    def draw_group(items: Iterable[DetectResult], box_color: Tuple[int, int, int], label_prefix: str) -> None:
        for item in items:
            x0, y0, x1, y1 = item.bbox
            draw.rectangle([x0, y0, x1, y1], outline=box_color, width=2)
            suffix = "*" if item.is_wildcard else ""
            label = f"{label_prefix}:{item.rank}{suffix}:{item.score:.2f}"
            draw.text((x0, max(0, y0 - 14)), label, fill=box_color)

    # Red for hand OCR, cyan for table OCR.
    draw_group(hand_results, (255, 0, 0), "H")
    draw_group(table_results, (0, 255, 255), "T")
    pil.save(output_path)


def card_sort_key(card: CardItem) -> Tuple[int, int, str]:
    return (RANK_ORDER.get(card.rank, 99), 1 if card.wildcard else 0, card.rank)


def cards_from_results(results: Iterable[DetectResult]) -> List[CardItem]:
    cards = [CardItem(rank=r.rank, wildcard=r.is_wildcard) for r in results]
    cards.sort(key=card_sort_key)
    return cards


def cards_from_results_in_table_order(results: Iterable[DetectResult]) -> List[CardItem]:
    return [CardItem(rank=r.rank, wildcard=r.is_wildcard) for r in results]


def cards_signature(cards: List[CardItem]) -> str:
    if not cards:
        return ""
    parts = [f"{c.rank}{'*' if c.wildcard else ''}" for c in cards]
    return " ".join(parts)


def init_hand_display_sort_key(card: CardItem, trump_rank: str) -> Tuple[int, int]:
    rank = normalize_rank_text(card.rank)
    trump = normalize_rank_text(trump_rank) if trump_rank else ""
    if rank == "RED_JOKER":
        return (0, 0)
    if rank in {"BLACK_JOKER", "JOKER"}:
        return (1, 0)
    if card.wildcard:
        return (2, 0)
    if trump and rank == trump:
        return (3, 0)
    return (4, -RANK_ORDER.get(rank, 0))


def init_hand_display_signature(cards: List[CardItem], trump_rank: str) -> str:
    return cards_signature(sorted(cards, key=lambda c: init_hand_display_sort_key(c, trump_rank)))


def cards_rank_signature(cards: List[CardItem]) -> str:
    if not cards:
        return ""
    return " ".join(c.rank for c in cards)


def merge_wildcard_flags_from_current(
    snapshot_cards: List[CardItem], current_cards: List[CardItem], trump_rank: str
) -> List[CardItem]:
    """
    Keep the frozen rank snapshot, but refresh wildcard markers from current frame.

    This is used for init_hand emission: snapshot may be frozen before trump rank is
    ready, yet wildcard metadata must be updated once trump becomes available.
    """
    trump_norm = normalize_rank_text(trump_rank) if trump_rank else ""
    if not trump_norm:
        return [CardItem(rank=c.rank, wildcard=False) for c in snapshot_cards]

    current_wc = sum(
        1
        for c in current_cards
        if c.wildcard and normalize_rank_text(c.rank) == trump_norm
    )

    out: List[CardItem] = []
    remaining_wc = current_wc
    for c in snapshot_cards:
        is_trump = normalize_rank_text(c.rank) == trump_norm
        is_wc = is_trump and remaining_wc > 0
        if is_wc:
            remaining_wc -= 1
        out.append(CardItem(rank=c.rank, wildcard=is_wc))
    return out


def mean_confidence(results: Iterable[DetectResult]) -> float:
    values = [r.score for r in results]
    return float(sum(values) / len(values)) if values else 0.0


def detect_action_prompt_overlay(frame: np.ndarray) -> Tuple[bool, float, float]:
    """
    Detect central action buttons ("不出/提示/出牌") overlay.

    When present, left/right table cards may be partially occluded by the buttons.
    """
    h, w = frame.shape[:2]
    x0 = int(w * 0.22)
    x1 = int(w * 0.80)
    y0 = int(h * 0.36)
    y1 = int(h * 0.52)
    if x1 <= x0 or y1 <= y0:
        return False, 0.0, 0.0

    roi = frame[y0:y1, x0:x1]
    r = roi[:, :, 0]
    g = roi[:, :, 1]
    b = roi[:, :, 2]

    # Blue buttons ("不出"/"提示")
    blue_mask = (b > 150) & (r < 150) & (g < 200)
    # Yellow/orange button ("出牌")
    yellow_mask = (r > 170) & (g > 130) & (b < 130)

    blue_frac = float(blue_mask.mean()) if blue_mask.size else 0.0
    yellow_frac = float(yellow_mask.mean()) if yellow_mask.size else 0.0

    has_overlay = blue_frac >= 0.04 and yellow_frac >= 0.03
    return has_overlay, blue_frac, yellow_frac


def get_seat_zone_bounds(width: int, height: int) -> Dict[str, int]:
    """Return seat-zone boundary parameters used by seat assignment."""
    return {
        "left_x_max": int(width * 0.30),
        "right_x_min": int(width * 0.70),
        "top_y_max": int(height * 0.36),
        "seat_y_max": int(height * 0.72),
    }


def get_table_hand_split_y(height: int) -> int:
    """Return split line used to reject hand-area leakage in table seats."""
    return int(round(height * 0.43))


def detect_seat_for_table_card(bbox: Tuple[int, int, int, int], width: int, height: int) -> str:
    x0, y0, x1, y1 = bbox
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0

    b = get_seat_zone_bounds(width, height)
    # Keep top boundary a bit lower (in screen coordinates) to absorb
    # top-seat rank+level overlays that may extend down.
    top_y_max = b["top_y_max"]
    if cx < b["left_x_max"] and cy < b["seat_y_max"]:
        return "left"
    if cx > b["right_x_min"] and cy < b["seat_y_max"]:
        return "right"
    if cy < top_y_max:
        return "top"
    if b["left_x_max"] <= cx <= b["right_x_min"] and top_y_max <= cy < b["seat_y_max"]:
        return "self"
    return "unknown"


def repair_singleton_row_split(by_seat: Dict[str, List[DetectResult]], width: int, height: int) -> None:
    """Fix one-card seat split on the same row caused by hard seat boundaries."""
    all_items: List[Tuple[str, DetectResult]] = []
    for seat in SEATS:
        all_items.extend((seat, d) for d in by_seat[seat])
    if len(all_items) < 4:
        return

    row_band = max(20, int(round(height * 0.045)))
    all_items.sort(key=lambda sd: (sd[1].bbox[1], sd[1].bbox[0]))

    rows: List[List[Tuple[str, DetectResult]]] = []
    row_anchor_y: List[int] = []
    row_y_bounds: List[Tuple[int, int]] = []
    for seat, item in all_items:
        y0, y1 = item.bbox[1], item.bbox[3]
        if not rows:
            rows.append([(seat, item)])
            row_anchor_y.append(y0)
            row_y_bounds.append((y0, y1))
            continue

        last_y0, last_y1 = row_y_bounds[-1]
        overlap = min(y1, last_y1) - max(y0, last_y0)
        curr_h = max(1, y1 - y0)
        row_h = max(1, last_y1 - last_y0)
        min_overlap = max(4, int(round(min(curr_h, row_h) * 0.22)))
        same_row = (y0 - row_anchor_y[-1] <= row_band) and (overlap >= min_overlap)

        if not same_row:
            rows.append([(seat, item)])
            row_anchor_y.append(y0)
            row_y_bounds.append((y0, y1))
            continue

        rows[-1].append((seat, item))
        if y0 < row_anchor_y[-1]:
            row_anchor_y[-1] = y0
        row_y_bounds[-1] = (min(last_y0, y0), max(last_y1, y1))

    for row in rows:
        if len(row) < 4:
            continue
        counts = Counter(seat for seat, _ in row)
        if len(counts) < 2:
            continue
        ordered = sorted(row, key=lambda sd: sd[1].bbox[0])
        top_y_max = get_seat_zone_bounds(width, height)["top_y_max"]
        max_merge_gap = max(44, int(round(width * 0.09)))
        support_gap = max(max_merge_gap, int(round(width * 0.12)))

        # Generalized repair:
        # if a seat contributes exactly one card on this row, reassign it to the nearest
        # neighboring seat when spatial support is strong enough. This works for both
        # 2-seat rows and 3-seat rows (e.g. left + self + right).
        singleton_seats = [seat for seat, c in counts.items() if c == 1]
        for singleton_seat in singleton_seats:
            singleton_idx = next((i for i, (s, _) in enumerate(ordered) if s == singleton_seat), -1)
            if singleton_idx < 0:
                continue

            _, singleton_item = ordered[singleton_idx]
            sx0, sy0, sx1, sy1 = singleton_item.bbox
            scx = (sx0 + sx1) / 2.0
            scy = (sy0 + sy1) / 2.0

            neighbors: List[Tuple[float, int, str, DetectResult]] = []
            for j, (seat_j, item_j) in enumerate(ordered):
                if j == singleton_idx:
                    continue
                jx0, _, jx1, _ = item_j.bbox
                jcx = (jx0 + jx1) / 2.0
                neighbors.append((abs(jcx - scx), j, seat_j, item_j))
            if not neighbors:
                continue
            neighbors.sort(key=lambda x: x[0])

            nearest_dist, _, target_seat, target_item = neighbors[0]
            if target_seat == singleton_seat:
                continue
            if counts[target_seat] < 2:
                continue
            if nearest_dist > max_merge_gap:
                continue

            tx0, ty0, tx1, ty1 = target_item.bbox
            tcx = (tx0 + tx1) / 2.0
            direction = 1.0 if tcx >= scx else -1.0

            # Need at least one additional same-seat neighbor on the same side,
            # indicating a local seat cluster instead of isolated coincidence.
            directional_support = 0
            for _, _, seat_j, item_j in neighbors:
                if seat_j != target_seat:
                    continue
                jx0, _, jx1, _ = item_j.bbox
                jcx = (jx0 + jx1) / 2.0
                delta = jcx - scx
                if delta * direction <= 0:
                    continue
                if abs(delta) <= support_gap:
                    directional_support += 1
            if directional_support < 1:
                continue

            # Keep top-lane cards in top lane; avoid cross-lane reassignment.
            singleton_is_top = scy < top_y_max
            target_is_top = ((ty0 + ty1) / 2.0) < top_y_max
            if singleton_is_top != target_is_top:
                continue

            by_seat[singleton_seat].remove(singleton_item)
            by_seat[target_seat].append(singleton_item)
            break


def split_table_by_seat(results: List[DetectResult], width: int, height: int) -> Dict[str, List[DetectResult]]:
    by_seat: Dict[str, List[DetectResult]] = {seat: [] for seat in SEATS}
    for r in results:
        seat = detect_seat_for_table_card(r.bbox, width, height)
        if seat in by_seat:
            by_seat[seat].append(r)

    # Guard against hand-area leakage near the lower table boundary.
    # Side seats and self seat should stay above the hand-top split line.
    table_hand_split_y = get_table_hand_split_y(height)
    by_seat["self"] = [d for d in by_seat["self"] if d.bbox[1] < table_hand_split_y]
    by_seat["left"] = [d for d in by_seat["left"] if d.bbox[1] < table_hand_split_y]
    by_seat["right"] = [d for d in by_seat["right"] if d.bbox[1] < table_hand_split_y]

    repair_singleton_row_split(by_seat, width, height)

    # Any table play for a seat should stay on a single horizontal row.
    # Drop low outliers that often come from suit/level marks near the cards.
    row_band = max(24, int(round(height * 0.05)))
    for seat in SEATS:
        items = by_seat[seat]
        if len(items) < 2:
            continue
        min_y = min(d.bbox[1] for d in items)
        filtered = [d for d in items if d.bbox[1] <= min_y + row_band]
        if filtered:
            by_seat[seat] = filtered

    for seat in SEATS:
        by_seat[seat].sort(key=lambda d: (d.bbox[0], d.bbox[1]))
    return by_seat


def repair_singleton_rank_outlier(results: List[DetectResult]) -> List[DetectResult]:
    """Fix one low-confidence outlier rank inside a mostly uniform play group."""
    if len(results) < 4:
        return results
    if any(r.is_wildcard for r in results):
        # Red wildcard can legally represent other ranks; don't rewrite mixed groups.
        return results

    counts = Counter(r.rank for r in results)
    if len(counts) != 2:
        return results
    major_rank, major_count = counts.most_common(1)[0]
    minor_rank, minor_count = min(counts.items(), key=lambda kv: kv[1])
    if major_count < 3 or minor_count != 1:
        return results

    major_scores = [r.score for r in results if r.rank == major_rank]
    minor_items = [r for r in results if r.rank == minor_rank]
    if not major_scores or len(minor_items) != 1:
        return results
    major_avg = float(sum(major_scores) / len(major_scores))
    minor_item = minor_items[0]

    # Require a clear confidence gap to avoid rewriting legitimate mixed combos.
    if major_avg < 0.80 or minor_item.score >= major_avg - 0.12:
        return results

    patched: List[DetectResult] = []
    for r in results:
        if r is minor_item:
            patched.append(
                DetectResult(
                    rank=major_rank,
                    score=r.score,
                    bbox=r.bbox,
                    is_wildcard=r.is_wildcard,
                )
            )
        else:
            patched.append(r)
    return patched


def suppress_vertical_same_rank_duplicates(results: List[DetectResult]) -> List[DetectResult]:
    """
    Table plays should lie on one horizontal row per seat.
    If two same-rank candidates appear on nearly the same vertical line, keep upper one.
    """
    if len(results) < 2:
        return results

    kept = list(results)
    removed_ids: set[int] = set()

    for i in range(len(kept)):
        if i in removed_ids:
            continue
        a = kept[i]
        ax0, ay0, ax1, ay1 = a.bbox
        acx = (ax0 + ax1) / 2.0
        aw = max(1, ax1 - ax0)

        for j in range(i + 1, len(kept)):
            if j in removed_ids:
                continue
            b = kept[j]
            if a.rank != b.rank or a.is_wildcard != b.is_wildcard:
                continue
            bx0, by0, bx1, by1 = b.bbox
            bcx = (bx0 + bx1) / 2.0
            bw = max(1, bx1 - bx0)

            # "same vertical line": x centers are very close.
            x_close_thr = max(8, int(round(min(aw, bw) * 0.85)))
            if abs(acx - bcx) > x_close_thr:
                continue

            # Need clear vertical separation to avoid touching same-row pairs.
            if abs(ay0 - by0) < max(10, int(round(min(ay1 - ay0, by1 - by0) * 0.28))):
                continue

            # Remove lower one (bigger y0).
            if ay0 <= by0:
                removed_ids.add(j)
            else:
                removed_ids.add(i)
                break

    return [x for idx, x in enumerate(kept) if idx not in removed_ids]


def build_pattern_targets(card_count: int) -> List[Tuple[str, Dict[str, int]]]:
    cached = PATTERN_TARGET_CACHE.get(card_count)
    if cached is not None:
        return cached

    targets: List[Tuple[str, Dict[str, int]]] = []
    if card_count == 1:
        for r in [*NON_JOKER_RANKS, "BLACK_JOKER", "RED_JOKER"]:
            targets.append(("single", {r: 1}))
    elif card_count == 2:
        for r in [*NON_JOKER_RANKS, "BLACK_JOKER", "RED_JOKER"]:
            targets.append(("pair", {r: 2}))
    elif card_count == 3:
        for r in [*NON_JOKER_RANKS, "BLACK_JOKER", "RED_JOKER"]:
            targets.append(("triplet", {r: 3}))
    elif card_count == 5:
        # three with pair
        for trip in [*NON_JOKER_RANKS, "BLACK_JOKER", "RED_JOKER"]:
            for pair in [*NON_JOKER_RANKS, "BLACK_JOKER", "RED_JOKER"]:
                if pair == trip:
                    continue
                targets.append(("triplet_with_pair", {trip: 3, pair: 2}))
        # straight of exactly 5, with A usable as low/high
        seen = set()
        for order in SEQ_ORDERS:
            for i in range(0, len(order) - 5 + 1):
                seq = tuple(order[i : i + 5])
                if seq in seen:
                    continue
                seen.add(seq)
                targets.append(("straight5", {r: 1 for r in seq}))
    elif card_count == 6:
        # three consecutive pairs
        seen_pairs = set()
        for order in SEQ_ORDERS:
            for i in range(0, len(order) - 3 + 1):
                seq = tuple(order[i : i + 3])
                if seq in seen_pairs:
                    continue
                seen_pairs.add(seq)
                targets.append(("triple_pairs", {seq[0]: 2, seq[1]: 2, seq[2]: 2}))
        # steel plate: two consecutive triplets
        seen_trip = set()
        for order in SEQ_ORDERS:
            for i in range(0, len(order) - 2 + 1):
                seq = tuple(order[i : i + 2])
                if seq in seen_trip:
                    continue
                seen_trip.add(seq)
                targets.append(("steel_plate", {seq[0]: 3, seq[1]: 3}))

    # bomb: four or more same rank
    if card_count >= 4:
        for r in NON_JOKER_RANKS:
            targets.append(("bomb", {r: card_count}))

    PATTERN_TARGET_CACHE[card_count] = targets
    return targets


def match_target_with_wildcards(
    fixed_counts: Counter, wildcard_count: int, target: Dict[str, int], card_count: int
) -> bool:
    if sum(target.values()) != card_count:
        return False

    # Non-wildcard jokers cannot be substituted by wildcard hearts.
    for r in JOKER_RANKS:
        if fixed_counts.get(r, 0) != target.get(r, 0):
            return False

    # Fixed non-joker cards must not exceed target.
    for r, c in fixed_counts.items():
        if r in JOKER_RANKS:
            continue
        if c > target.get(r, 0):
            return False

    needed = 0
    for r, t in target.items():
        if r in JOKER_RANKS:
            continue
        needed += max(0, t - fixed_counts.get(r, 0))
    return needed == wildcard_count


def best_pattern_match(
    fixed_counts: Counter, wildcard_count: int, card_count: int
) -> Tuple[str, Dict[str, int]] | None:
    # Tianwang bomb: 4 jokers.
    joker_total = (
        fixed_counts.get("BLACK_JOKER", 0)
        + fixed_counts.get("RED_JOKER", 0)
        + fixed_counts.get("JOKER", 0)
    )
    nonjoker_total = sum(c for r, c in fixed_counts.items() if r not in JOKER_RANKS)
    if card_count == 4 and wildcard_count == 0 and nonjoker_total == 0 and joker_total == 4:
        return ("tianwang_bomb", {"BLACK_JOKER": fixed_counts.get("BLACK_JOKER", 0), "RED_JOKER": fixed_counts.get("RED_JOKER", 0), "JOKER": fixed_counts.get("JOKER", 0)})

    best_name = ""
    best_target: Dict[str, int] = {}
    best_priority = -1
    best_support = -1
    for name, target in build_pattern_targets(card_count):
        if not match_target_with_wildcards(fixed_counts, wildcard_count, target, card_count):
            continue
        priority = PATTERN_PRIORITY.get(name, 0)
        support = sum(min(fixed_counts.get(r, 0), c) for r, c in target.items())
        if priority > best_priority or (priority == best_priority and support > best_support):
            best_priority = priority
            best_support = support
            best_name = name
            best_target = target
    if best_name == "":
        return None
    return best_name, best_target


def detect_table_play_pattern(cards: List[CardItem]) -> str:
    """Return matched play pattern name for table cards, or empty string if invalid."""
    if not cards:
        return ""
    wildcard_count = sum(1 for c in cards if c.wildcard)
    fixed_counts = Counter(c.rank for c in cards if not c.wildcard)
    matched = best_pattern_match(fixed_counts, wildcard_count, len(cards))
    if matched is None:
        return ""
    return matched[0]


def repair_low_confidence_by_pattern(
    results: List[DetectResult], low_conf_threshold: float = 0.80, max_adjustable: int = 3
) -> List[DetectResult]:
    if len(results) <= 1:
        return results

    avg_conf = mean_confidence(results)
    wildcard_count = sum(1 for r in results if r.is_wildcard)
    card_count = len(results)

    original_ranks = [r.rank for r in results]
    fixed_counts = Counter(r.rank for r in results if not r.is_wildcard)
    baseline = best_pattern_match(fixed_counts, wildcard_count, card_count)
    if baseline is not None:
        # Already forms a valid supported pattern, do not rewrite.
        return results

    adjustable_idx = [i for i, r in enumerate(results) if (not r.is_wildcard and r.score < low_conf_threshold)]
    if not adjustable_idx or len(adjustable_idx) > max_adjustable:
        return results

    rank_pool = [*NON_JOKER_RANKS, "BLACK_JOKER", "RED_JOKER"]
    per_idx_candidates: List[List[str]] = []
    for i in adjustable_idx:
        # Keep original rank first to reduce unnecessary rewrites.
        seen = {original_ranks[i]}
        candidates = [original_ranks[i]]
        for r in rank_pool:
            if r in seen:
                continue
            seen.add(r)
            candidates.append(r)
        per_idx_candidates.append(candidates)

    best_ranks: List[str] | None = None
    best_penalty = float("inf")
    best_priority = -1

    for assign in product(*per_idx_candidates):
        ranks = list(original_ranks)
        for idx, rr in zip(adjustable_idx, assign):
            ranks[idx] = rr

        assign_counts = Counter(ranks[i] for i, r in enumerate(results) if not r.is_wildcard)
        matched = best_pattern_match(assign_counts, wildcard_count, card_count)
        if matched is None:
            continue
        pat_name, _ = matched
        priority = PATTERN_PRIORITY.get(pat_name, 0)

        penalty = 0.0
        changed = 0
        for idx in adjustable_idx:
            if ranks[idx] != original_ranks[idx]:
                changed += 1
                penalty += results[idx].score
        if changed == 0:
            continue

        if penalty < best_penalty or (abs(penalty - best_penalty) <= 1e-9 and priority > best_priority):
            best_penalty = penalty
            best_priority = priority
            best_ranks = ranks

    if best_ranks is None:
        return results

    patched: List[DetectResult] = []
    for i, r in enumerate(results):
        new_rank = best_ranks[i]
        if new_rank == r.rank:
            patched.append(r)
            continue
        patched.append(
            DetectResult(
                rank=new_rank,
                score=r.score,
                bbox=r.bbox,
                is_wildcard=r.is_wildcard,
            )
        )
    return patched


def suppress_mixed_joker_with_nonjoker(results: List[DetectResult]) -> List[DetectResult]:
    """
    If a detection group mixes jokers with non-jokers, keep jokers only.

    This avoids pattern-repair rewriting cases like RED_JOKER + Q into
    RED_JOKER + RED_JOKER. Same rule applies to BLACK_JOKER/JOKER.
    """
    if len(results) <= 1:
        return results
    has_joker = any(r.rank in JOKER_RANKS for r in results)
    if not has_joker:
        return results
    has_non_joker = any(r.rank not in JOKER_RANKS for r in results)
    if not has_non_joker:
        return results
    return [r for r in results if r.rank in JOKER_RANKS]


def uniform_cards_token(cards: List[CardItem]) -> str:
    """Return token when all cards have identical rank/wildcard marker."""
    if not cards:
        return ""
    first = cards[0]
    token = f"{first.rank}{'*' if first.wildcard else ''}"
    for c in cards[1:]:
        if c.rank != first.rank or c.wildcard != first.wildcard:
            return ""
    return token


def stabilize_same_rank_count_dropout(
    seat: str,
    cards: List[CardItem],
    confidence: float,
    peak_cards_by_seat: Dict[str, List[CardItem]],
    peak_conf_by_seat: Dict[str, float],
) -> Tuple[List[CardItem], float]:
    """
    Stabilize transient one-card drops under UI occlusion (e.g. 3333 -> 333).

    For a seat's ongoing single-rank table play, keep the peak count if current
    frame is short by exactly one card; this avoids emitting a smaller combo.
    """
    if not cards:
        peak_cards_by_seat[seat] = []
        peak_conf_by_seat[seat] = 0.0
        return cards, confidence

    token = uniform_cards_token(cards)
    if token == "":
        peak_cards_by_seat[seat] = list(cards)
        peak_conf_by_seat[seat] = confidence
        return cards, confidence

    peak_cards = peak_cards_by_seat.get(seat, [])
    peak_token = uniform_cards_token(peak_cards)
    peak_conf = peak_conf_by_seat.get(seat, 0.0)

    if peak_token != token:
        peak_cards_by_seat[seat] = list(cards)
        peak_conf_by_seat[seat] = confidence
        return cards, confidence

    if len(cards) > len(peak_cards):
        peak_cards_by_seat[seat] = list(cards)
        peak_conf_by_seat[seat] = confidence
        return cards, confidence

    if len(cards) == len(peak_cards):
        if confidence >= peak_conf:
            peak_cards_by_seat[seat] = list(cards)
            peak_conf_by_seat[seat] = confidence
        return cards, confidence

    # One-card drop on an otherwise same-rank combo: use peak count snapshot.
    if len(peak_cards) >= 4 and len(cards) + 1 == len(peak_cards):
        return list(peak_cards), peak_conf

    # Large drop likely means a new observation state; sync peak to current.
    if len(cards) + 1 < len(peak_cards):
        peak_cards_by_seat[seat] = list(cards)
        peak_conf_by_seat[seat] = confidence
    return cards, confidence


def grab_frame(bbox: Tuple[int, int, int, int] | None) -> np.ndarray:
    if bbox is None:
        img = ImageGrab.grab(all_screens=True)
    else:
        img = ImageGrab.grab(bbox=bbox, all_screens=True)
    return np.array(img.convert("RGB"))


class StableLatch:
    def __init__(self, seats: Iterable[str], stable_frames: int) -> None:
        self.stable_frames = max(1, stable_frames)
        self.candidate_sig = {s: "" for s in seats}
        self.candidate_cnt = {s: 0 for s in seats}
        self.emitted_sig = {s: "" for s in seats}

    def update(self, seat: str, signature: str) -> bool:
        if signature == self.candidate_sig[seat]:
            self.candidate_cnt[seat] += 1
        else:
            self.candidate_sig[seat] = signature
            self.candidate_cnt[seat] = 1

        return (
            self.candidate_cnt[seat] >= self.stable_frames
            and signature != self.emitted_sig[seat]
        )

    def mark_emitted(self, seat: str, signature: str) -> None:
        self.emitted_sig[seat] = signature


def append_line(path: Path | None, line: str) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def emit_event(
    event: Event,
    jsonl_path: Path | None,
    detail_log_path: Path | None,
    simple_log_path: Path | None,
) -> None:
    payload = {
        "ts": event.ts,
        "frame_id": event.frame_id,
        "event_id": event.event_id,
        "frame_event_idx": event.frame_event_idx,
        "type": event.type,
        "player": event.player,
        "cards": [asdict(c) for c in event.cards],
        "signature": event.signature,
        "confidence": round(event.confidence, 4),
        "trump_rank": event.trump_rank,
        "hand_snapshot_frame_id": event.hand_snapshot_frame_id,
    }
    line = json.dumps(payload, ensure_ascii=False)
    append_line(detail_log_path, line)
    append_line(jsonl_path, line)

    # Console stays concise:
    # - init_hand: include trump rank
    # - play: keep original player/signature only
    concise_line = ""
    if event.type == "init_hand":
        trump_text = event.trump_rank if event.trump_rank else "?"
        display_sig = init_hand_display_signature(event.cards, event.trump_rank)
        concise_line = f"{event.player}\t{display_sig}\ttrump={trump_text}"
    elif event.type == "play":
        concise_line = f"{event.player}\t{event.signature}"
    if concise_line:
        print(concise_line, flush=True)
        append_line(simple_log_path, concise_line)


def parse_bbox(text: str) -> Tuple[int, int, int, int]:
    parts = [int(x.strip()) for x in text.split(",")]
    if len(parts) != 4:
        raise ValueError("--bbox format must be left,top,right,bottom")
    l, t, r, b = parts
    if not (r > l and b > t):
        raise ValueError("--bbox must satisfy right>left and bottom>top")
    return l, t, r, b


def frame_paths_from_dir(frame_dir: Path) -> List[Path]:
    patterns = ["*.png", "*.jpg", "*.jpeg", "*.bmp", "*.webp"]
    paths: List[Path] = []
    for p in patterns:
        paths.extend(Path(x) for x in glob.glob(str(frame_dir / p)))
    paths = sorted(paths)
    return paths


def clear_replay_contents() -> None:
    """Remove all existing contents under the local replay directory."""
    replay_dir = Path("replay").resolve()
    workspace = Path.cwd().resolve()
    if replay_dir == workspace or workspace not in replay_dir.parents:
        raise RuntimeError(f"Refusing to clear unsafe replay path: {replay_dir}")
    if not replay_dir.exists():
        return
    if not replay_dir.is_dir():
        raise RuntimeError(f"Replay path is not a directory: {replay_dir}")

    for p in replay_dir.iterdir():
        try:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
        except FileNotFoundError:
            continue


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Realtime Guandan card events.")
    p.add_argument("--templates", default="templates", help="Template directory.")
    p.add_argument(
        "--trump-templates",
        default=DEFAULT_TRUMP_TEMPLATE_DIR,
        help="Trump indicator template directory (pre-cropped templates).",
    )
    p.add_argument(
        "--negative-templates",
        default=DEFAULT_NEGATIVE_TEMPLATE_DIR,
        help="Negative template directory used to reject known false overlays.",
    )
    p.add_argument(
        "--negative-min-score",
        type=float,
        default=0.86,
        help="Min negative-template IoU to reject a table candidate.",
    )
    p.add_argument("--bootstrap-ref", default="card1.png", help="Bootstrap reference image.")
    p.add_argument("--trump-rank", default="", help="Optional trump rank override: 2-10,J,Q,K,A.")
    p.add_argument(
        "--trump-min-score",
        type=float,
        default=0.75,
        help="Min confidence for automatic trump-rank recognition.",
    )
    p.add_argument(
        "--trump-detect-delay-sec",
        type=float,
        default=2.3,
        help="Delay seconds before reading top-left trump indicator (avoid opening animation noise).",
    )
    p.add_argument(
        "--trump-stable-frames",
        type=int,
        default=2,
        help="Frames required before accepting detected trump rank.",
    )
    p.add_argument("--fps", type=float, default=3.0, help="Capture fps in screen mode.")
    p.add_argument("--stable-frames", type=int, default=2, help="Frames required for stable event.")
    p.add_argument("--min-init-hand", type=int, default=17, help="Minimum hand cards to emit init_hand.")
    p.add_argument(
        "--init-hand-target-count",
        type=int,
        default=27,
        help=(
            "Target self-hand card count required before emitting init_hand. "
            "Default 27 (full hand)."
        ),
    )
    p.add_argument(
        "--init-hand-min-frame",
        type=int,
        default=5,
        help="Do not emit init_hand before this frame index (set 0 to disable).",
    )
    p.add_argument(
        "--init-hand-max-wait-frames",
        type=int,
        default=10,
        help=(
            "After snapshot is frozen, emit init_hand even if trump is unknown after this many frames "
            "(set <0 to disable timeout fallback)."
        ),
    )
    p.add_argument(
        "--log-hand-signatures",
        action="store_true",
        help="Write per-frame self hand signature probes to detail log for debugging.",
    )
    p.add_argument("--jsonl", default="events.jsonl", help="Append events to JSONL file. Use '-' to disable.")
    p.add_argument(
        "--detail-log",
        default="detail_log.txt",
        help="Detailed event log filename/path. Use '-' to disable.",
    )
    p.add_argument(
        "--simple-log",
        default="replay/debug/simple_log.txt",
        help="Concise console-like log path. Use '-' to disable.",
    )
    p.add_argument("--bbox", default="", help="Optional capture bbox: left,top,right,bottom.")
    p.add_argument("--frame-dir", default="", help="Offline mode: read frames from directory.")
    p.add_argument(
        "--save-frame-dir",
        default="./replay/raw",
        help="Optional directory to save raw frames used for recognition.",
    )
    p.add_argument(
        "--save-debug-dir",
        default="./replay/debug",
        help="Optional directory to save debug frames with detection boxes.",
    )
    p.add_argument("--max-frames", type=int, default=0, help="Stop after N frames (0 means unlimited).")
    p.add_argument(
        "--keep-replay",
        action="store_true",
        help="Compatibility no-op: replay contents are kept by default.",
    )
    p.add_argument(
        "--clear-replay",
        action="store_true",
        help="Delete all existing contents under replay/ before running.",
    )
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if args.clear_replay:
        clear_replay_contents()
    template_dir = Path(args.templates)
    bootstrap_ref = Path(args.bootstrap_ref)
    if not bootstrap_ref.exists() and not template_dir.exists():
        raise FileNotFoundError(
            f"Template dir and bootstrap ref both missing: {template_dir} / {bootstrap_ref}"
        )

    ensure_templates(template_dir, bootstrap_ref)
    templates = load_templates(template_dir)
    if not templates:
        raise RuntimeError("No templates loaded.")
    trump_template_dir = Path(args.trump_templates)
    negative_template_dir = Path(args.negative_templates)
    ensure_negative_templates(negative_template_dir)
    negative_templates = load_negative_templates(negative_template_dir)
    jsonl_path = None if args.jsonl == "-" else Path(args.jsonl)
    save_frame_dir = Path(args.save_frame_dir) if args.save_frame_dir else None
    save_debug_dir = Path(args.save_debug_dir) if args.save_debug_dir else None
    detail_log_path: Path | None = None
    if args.detail_log != "-":
        detail_log_name = Path(args.detail_log)
        if detail_log_name.is_absolute() or detail_log_name.parent != Path("."):
            detail_log_path = detail_log_name
        else:
            detail_dir = save_debug_dir or save_frame_dir or (jsonl_path.parent if jsonl_path else Path("."))
            detail_log_path = detail_dir / detail_log_name.name
    simple_log_path: Path | None = None
    if args.simple_log != "-":
        simple_log_path = Path(args.simple_log)
    if detail_log_path is not None:
        detail_log_path.parent.mkdir(parents=True, exist_ok=True)
        detail_log_path.write_text("", encoding="utf-8")
    if simple_log_path is not None:
        simple_log_path.parent.mkdir(parents=True, exist_ok=True)
        simple_log_path.write_text("", encoding="utf-8")

    trump_templates: Dict[str, List[np.ndarray]] = {}
    trump_rank = normalize_rank_text(args.trump_rank) if args.trump_rank else None
    if trump_rank is not None and trump_rank not in TRUMP_RANKS:
        raise ValueError(f"--trump-rank must be one of {sorted(TRUMP_RANKS)}")
    if trump_rank is None:
        ensure_trump_templates(trump_template_dir)
        trump_templates = load_trump_templates(trump_template_dir)
        if not trump_templates:
            append_line(
                detail_log_path,
                json.dumps(
                    {
                        "warning": "missing_trump_templates",
                        "message": "Wildcard detection requires trump rank; use --trump-rank to override.",
                    },
                    ensure_ascii=False,
                ),
            )

    bbox = parse_bbox(args.bbox) if args.bbox else None
    if save_frame_dir is not None:
        save_frame_dir.mkdir(parents=True, exist_ok=True)
    if save_debug_dir is not None:
        save_debug_dir.mkdir(parents=True, exist_ok=True)
    if detail_log_path is not None:
        detail_log_path.parent.mkdir(parents=True, exist_ok=True)
    if simple_log_path is not None:
        simple_log_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = "python " + subprocess.list2cmdline(sys.argv)
        append_line(simple_log_path, f"# cmd: {cmd}")

    # init_hand should keep at least one-frame debounce even when --stable-frames=1.
    hand_latch = StableLatch(["self"], max(2, args.stable_frames))
    seat_latch = StableLatch(SEATS, args.stable_frames)
    seat_peak_cards: Dict[str, List[CardItem]] = {s: [] for s in SEATS}
    seat_peak_conf: Dict[str, float] = {s: 0.0 for s in SEATS}
    seat_pending_clear_hits: Dict[str, int] = {s: 0 for s in SEATS}
    trump_candidate = trump_rank or ""
    trump_candidate_cnt = 0
    trump_delay_frames = int(round(max(0.0, args.trump_detect_delay_sec) * max(0.1, args.fps)))
    earliest_trump_stable_frame = trump_delay_frames + max(1, args.trump_stable_frames) - 1
    init_hand_done = False
    pending_init: Event | None = None
    pending_init_frame: np.ndarray | None = None
    pending_init_hand_base_results: List[DetectResult] | None = None
    init_hand_target_count = max(args.min_init_hand, min(27, args.init_hand_target_count))
    init_incomplete_log_every_frames = max(6, int(round(max(0.1, args.fps) * 2.0)))
    last_init_incomplete_log_frame = -10**9
    last_init_incomplete_count = -1
    frame_id = 0
    event_id = 0

    frame_paths: List[Path] = []
    offline_mode = bool(args.frame_dir)
    if offline_mode:
        frame_paths = frame_paths_from_dir(Path(args.frame_dir))
        if not frame_paths:
            raise FileNotFoundError(f"No frames found in {args.frame_dir}")

    while True:
        frame_event_idx = 0

        def emit_with_ids(event: Event) -> None:
            nonlocal event_id, frame_event_idx
            event_id += 1
            frame_event_idx += 1
            event.event_id = event_id
            event.frame_event_idx = frame_event_idx
            emit_event(event, jsonl_path, detail_log_path, simple_log_path)

        if args.max_frames > 0 and frame_id >= args.max_frames:
            break

        if offline_mode:
            if frame_id >= len(frame_paths):
                break
            frame = np.array(Image.open(frame_paths[frame_id]).convert("RGB"))
        else:
            frame = grab_frame(bbox)
        if save_frame_dir is not None:
            Image.fromarray(frame).save(save_frame_dir / f"frame_{frame_id:06d}.png")

        if (
            args.trump_rank == ""
            and trump_templates
            and trump_rank is None
            and frame_id >= trump_delay_frames
        ):
            detected_rank, _ = detect_trump_rank(
                frame, trump_templates, min_score=args.trump_min_score
            )
            if detected_rank:
                if detected_rank == trump_candidate:
                    trump_candidate_cnt += 1
                else:
                    trump_candidate = detected_rank
                    trump_candidate_cnt = 1
                if (
                    trump_candidate_cnt >= max(1, args.trump_stable_frames)
                    and detected_rank != trump_rank
                ):
                    trump_rank = detected_rank

        hand_base_results = detect_hand_ranks(
            frame,
            templates,
            negative_templates=negative_templates,
            negative_min_score=args.negative_min_score,
        )
        hand_results = smooth_column_predictions(
            mark_wildcards(frame, hand_base_results, mode="hand", trump_rank=trump_rank)
        )
        table_results = mark_wildcards(
            frame,
            detect_table_ranks(
                frame,
                templates,
                negative_templates=negative_templates,
                negative_min_score=args.negative_min_score,
            ),
            mode="table",
            trump_rank=trump_rank,
        )
        if save_debug_dir is not None:
            draw_debug_split_sources(
                frame,
                hand_results,
                table_results,
                save_debug_dir / f"frame_{frame_id:06d}.png",
            )

        hand_cards = cards_from_results(hand_results)
        hand_sig = cards_signature(hand_cards)
        if args.log_hand_signatures:
            append_line(
                detail_log_path,
                json.dumps(
                    {
                        "type": "hand_signature_probe",
                        "frame_id": frame_id,
                        "count": len(hand_cards),
                        "signature": hand_sig,
                        "confidence": round(mean_confidence(hand_results), 4),
                    },
                    ensure_ascii=False,
                ),
            )

        if not init_hand_done and len(hand_cards) >= args.min_init_hand:
            if hand_latch.update("self", hand_sig):
                should_replace_snapshot = pending_init is None
                if pending_init is not None:
                    prev_count = len(pending_init.cards)
                    curr_count = len(hand_cards)
                    # While waiting for full hand, prefer a newer stable snapshot
                    # that captures more cards (e.g. user adjusts hand overlap).
                    should_replace_snapshot = curr_count > prev_count
                if should_replace_snapshot:
                    pending_init = Event(
                        ts=time.time(),
                        frame_id=frame_id,
                        event_id=0,
                        frame_event_idx=0,
                        type="init_hand",
                        player="self",
                        cards=hand_cards,
                        signature=hand_sig,
                        confidence=mean_confidence(hand_results),
                        trump_rank=trump_rank or "",
                        hand_snapshot_frame_id=frame_id,
                    )
                    pending_init_frame = frame.copy()
                    pending_init_hand_base_results = list(hand_base_results)
                    append_line(
                        detail_log_path,
                        json.dumps(
                            {
                                "type": "init_hand_snapshot_selected",
                                "frame_id": frame_id,
                                "count": len(hand_cards),
                                "target_count": init_hand_target_count,
                                "signature": hand_sig,
                                "reason": "stable_snapshot",
                            },
                            ensure_ascii=False,
                        ),
                    )

        if not init_hand_done and pending_init is not None:
            # Wait until UI settles and trump rank is reliable enough to attach.
            # If trump is user-overridden, it's ready from start.
            trump_ready = bool(args.trump_rank) or bool(trump_rank)
            frame_ready = frame_id >= max(0, args.init_hand_min_frame)
            hand_count_ready = len(pending_init.cards) >= init_hand_target_count
            if not hand_count_ready:
                waited_frames = frame_id - (pending_init.hand_snapshot_frame_id or frame_id)
                should_log_wait = (
                    len(pending_init.cards) != last_init_incomplete_count
                    or frame_id - last_init_incomplete_log_frame >= init_incomplete_log_every_frames
                )
                if should_log_wait:
                    msg = (
                        f"init_hand delayed: current self hand count={len(pending_init.cards)} "
                        f"< target={init_hand_target_count}. Please adjust hand layout and keep it stable."
                    )
                    append_line(
                        detail_log_path,
                        json.dumps(
                            {
                                "type": "init_hand_wait_incomplete",
                                "frame_id": frame_id,
                                "hand_snapshot_frame_id": pending_init.hand_snapshot_frame_id,
                                "waited_frames": waited_frames,
                                "count": len(pending_init.cards),
                                "target_count": init_hand_target_count,
                                "signature": pending_init.signature,
                                "message": msg,
                            },
                            ensure_ascii=False,
                        ),
                    )
                    print(msg, flush=True)
                    last_init_incomplete_log_frame = frame_id
                    last_init_incomplete_count = len(pending_init.cards)
                frame_id += 1
                if not offline_mode:
                    time.sleep(max(0.0, 1.0 / max(0.1, args.fps)))
                continue
            wait_timeout = False
            if args.init_hand_max_wait_frames >= 0 and pending_init.hand_snapshot_frame_id is not None:
                timeout_frame = pending_init.hand_snapshot_frame_id + args.init_hand_max_wait_frames
                if not bool(args.trump_rank):
                    timeout_frame = max(timeout_frame, earliest_trump_stable_frame)
                wait_timeout = (
                    frame_id >= timeout_frame
                )
            if frame_ready and (trump_ready or wait_timeout):
                if wait_timeout and not trump_ready:
                    append_line(
                        detail_log_path,
                        json.dumps(
                            {
                                "type": "init_hand_timeout_fallback",
                                "frame_id": frame_id,
                                "hand_snapshot_frame_id": pending_init.hand_snapshot_frame_id,
                                "waited_frames": frame_id - (pending_init.hand_snapshot_frame_id or frame_id),
                                "trump_rank": trump_rank or "",
                                "message": "emit init_hand without trump because trump is not ready",
                            },
                            ensure_ascii=False,
                        ),
                    )
                pending_init.ts = time.time()
                pending_init.frame_id = frame_id
                pending_init.trump_rank = trump_rank or ""
                if cards_rank_signature(pending_init.cards) == cards_rank_signature(hand_cards):
                    pending_init.cards = hand_cards
                if trump_ready:
                    # Prefer recomputing wildcard flags on the frozen snapshot frame.
                    # This avoids losing wildcard count when current frame is partially occluded.
                    snapshot_cards: List[CardItem] | None = None
                    if pending_init_frame is not None and pending_init_hand_base_results is not None:
                        snap_marked = smooth_column_predictions(
                            mark_wildcards(
                                pending_init_frame,
                                pending_init_hand_base_results,
                                mode="hand",
                                trump_rank=trump_rank,
                            )
                        )
                        snapshot_cards = cards_from_results(snap_marked)
                    if snapshot_cards is not None and (
                        cards_rank_signature(snapshot_cards) == cards_rank_signature(pending_init.cards)
                    ):
                        pending_init.cards = snapshot_cards
                    else:
                        pending_init.cards = merge_wildcard_flags_from_current(
                            pending_init.cards, hand_cards, trump_rank or ""
                        )
                pending_init.signature = cards_signature(pending_init.cards)
                pending_init.confidence = mean_confidence(hand_results)
                emit_with_ids(pending_init)
                init_hand_done = True
                hand_latch.mark_emitted("self", pending_init.signature)
                pending_init = None
                pending_init_frame = None
                pending_init_hand_base_results = None

        by_seat = split_table_by_seat(table_results, frame.shape[1], frame.shape[0])
        has_prompt_overlay, prompt_blue_frac, prompt_yellow_frac = detect_action_prompt_overlay(frame)
        if has_prompt_overlay:
            append_line(
                detail_log_path,
                json.dumps(
                    {
                        "type": "seat_overlay_detected",
                        "frame_id": frame_id,
                        "action": "mask_only",
                        "reason": "action_prompt_buttons",
                        "blue_frac": round(prompt_blue_frac, 4),
                        "yellow_frac": round(prompt_yellow_frac, 4),
                    },
                    ensure_ascii=False,
                ),
            )
        if not init_hand_done:
            frame_id += 1
            if not offline_mode:
                time.sleep(max(0.0, 1.0 / max(0.1, args.fps)))
            continue
        for seat in SEATS:
            seat_results = repair_singleton_rank_outlier(by_seat[seat])
            seat_results = suppress_vertical_same_rank_duplicates(seat_results)
            seat_results = suppress_mixed_joker_with_nonjoker(seat_results)
            seat_results = repair_low_confidence_by_pattern(seat_results)
            seat_results = suppress_vertical_same_rank_duplicates(seat_results)
            seat_cards = cards_from_results_in_table_order(seat_results)
            seat_conf = mean_confidence(seat_results)
            seat_cards, seat_conf = stabilize_same_rank_count_dropout(
                seat,
                seat_cards,
                seat_conf,
                seat_peak_cards,
                seat_peak_conf,
            )
            seat_sig = cards_signature(seat_cards)
            if seat_sig != "":
                pattern_name = detect_table_play_pattern(seat_cards)
                if pattern_name == "":
                    append_line(
                        detail_log_path,
                        json.dumps(
                            {
                                "type": "seat_play_dropped_invalid_pattern",
                                "frame_id": frame_id,
                                "seat": seat,
                                "signature": seat_sig,
                                "cards": [asdict(c) for c in seat_cards],
                                "confidence": round(seat_conf, 4),
                            },
                            ensure_ascii=False,
                        ),
                    )
                    continue
            if not seat_latch.update(seat, seat_sig):
                continue

            prev_sig = seat_latch.emitted_sig[seat]
            if seat_sig == "":
                if prev_sig != "":
                    seat_pending_clear_hits[seat] = seat_pending_clear_hits.get(seat, 0) + 1
                    prev_tokens = [t for t in prev_sig.split(" ") if t]
                    prev_uniform_token = prev_tokens[0] if prev_tokens else ""
                    prev_is_uniform = bool(prev_tokens) and all(t == prev_uniform_token for t in prev_tokens)
                    # Extra one-shot grace for same-rank 4+ combos to reduce
                    # transient false clear under short animation occlusions.
                    clear_hold_hits = 2 if (prev_is_uniform and len(prev_tokens) >= 4) else 1
                    if seat_pending_clear_hits[seat] >= clear_hold_hits:
                        event = Event(
                            ts=time.time(),
                            frame_id=frame_id,
                            event_id=0,
                            frame_event_idx=0,
                            type="clear",
                            player=seat,
                            cards=[],
                            signature="",
                            confidence=0.0,
                            trump_rank=trump_rank or "",
                        )
                        emit_with_ids(event)
                    else:
                        continue
                seat_peak_cards[seat] = []
                seat_peak_conf[seat] = 0.0
                seat_pending_clear_hits[seat] = 0
                seat_latch.mark_emitted(seat, seat_sig)
                continue

            seat_pending_clear_hits[seat] = 0
            event = Event(
                ts=time.time(),
                frame_id=frame_id,
                event_id=0,
                frame_event_idx=0,
                type="play",
                player=seat,
                cards=seat_cards,
                signature=seat_sig,
                confidence=seat_conf,
                trump_rank=trump_rank or "",
            )
            emit_with_ids(event)
            seat_latch.mark_emitted(seat, seat_sig)

        frame_id += 1
        if not offline_mode:
            time.sleep(max(0.0, 1.0 / max(0.1, args.fps)))


if __name__ == "__main__":
    main()
