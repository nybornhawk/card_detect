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
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

import numpy as np
from PIL import Image, ImageGrab

from recognize_card_ranks import (
    DEFAULT_TRUMP_TEMPLATE_DIR,
    DetectResult,
    TRUMP_RANKS,
    detect_hand_ranks,
    detect_trump_rank,
    detect_table_ranks,
    draw_debug,
    ensure_trump_templates,
    ensure_templates,
    load_templates,
    load_trump_templates,
    mark_wildcards,
    normalize_rank_text,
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


def card_sort_key(card: CardItem) -> Tuple[int, int, str]:
    return (RANK_ORDER.get(card.rank, 99), 1 if card.wildcard else 0, card.rank)


def cards_from_results(results: Iterable[DetectResult]) -> List[CardItem]:
    cards = [CardItem(rank=r.rank, wildcard=r.is_wildcard) for r in results]
    cards.sort(key=card_sort_key)
    return cards


def cards_signature(cards: List[CardItem]) -> str:
    if not cards:
        return ""
    parts = [f"{c.rank}{'*' if c.wildcard else ''}" for c in cards]
    return " ".join(parts)


def mean_confidence(results: Iterable[DetectResult]) -> float:
    values = [r.score for r in results]
    return float(sum(values) / len(values)) if values else 0.0


def detect_seat_for_table_card(bbox: Tuple[int, int, int, int], width: int, height: int) -> str:
    x0, y0, x1, y1 = bbox
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0

    top_y_max = height * 0.34
    if cx < width * 0.30 and cy < height * 0.72:
        return "left"
    if cx > width * 0.70 and cy < height * 0.72:
        return "right"
    if cy < top_y_max:
        return "top"
    if width * 0.30 <= cx <= width * 0.70 and cy < height * 0.72:
        return "self"
    return "unknown"


def repair_singleton_row_split(by_seat: Dict[str, List[DetectResult]], height: int) -> None:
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
    for seat, item in all_items:
        y0 = item.bbox[1]
        if not rows or y0 - row_anchor_y[-1] > row_band:
            rows.append([(seat, item)])
            row_anchor_y.append(y0)
            continue
        rows[-1].append((seat, item))
        if y0 < row_anchor_y[-1]:
            row_anchor_y[-1] = y0

    for row in rows:
        if len(row) < 4:
            continue
        counts = Counter(seat for seat, _ in row)
        if len(counts) != 2:
            continue
        major_seat, major_count = counts.most_common(1)[0]
        minor_seat, minor_count = min(counts.items(), key=lambda kv: kv[1])
        if minor_count != 1 or major_count < 3:
            continue

        ordered = sorted(row, key=lambda sd: sd[1].bbox[0])
        edge_match = ordered[0][0] == minor_seat or ordered[-1][0] == minor_seat
        if not edge_match:
            continue

        # The minority seat has only one edge card in this row; merge it into majority seat.
        reassign_item = next(item for seat, item in ordered if seat == minor_seat)
        by_seat[minor_seat].remove(reassign_item)
        by_seat[major_seat].append(reassign_item)


def split_table_by_seat(results: List[DetectResult], width: int, height: int) -> Dict[str, List[DetectResult]]:
    by_seat: Dict[str, List[DetectResult]] = {seat: [] for seat in SEATS}
    for r in results:
        seat = detect_seat_for_table_card(r.bbox, width, height)
        if seat in by_seat:
            by_seat[seat].append(r)

    repair_singleton_row_split(by_seat, height)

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


def emit_event(event: Event, jsonl_path: Path | None) -> None:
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
    }
    line = json.dumps(payload, ensure_ascii=False)
    print(line, flush=True)
    if jsonl_path is not None:
        jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        with jsonl_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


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


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Realtime Guandan card events.")
    p.add_argument("--templates", default="templates", help="Template directory.")
    p.add_argument(
        "--trump-templates",
        default=DEFAULT_TRUMP_TEMPLATE_DIR,
        help="Trump indicator template directory (pre-cropped templates).",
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
        default=6.0,
        help="Delay seconds before reading top-left trump indicator (avoid opening animation noise).",
    )
    p.add_argument(
        "--trump-stable-frames",
        type=int,
        default=2,
        help="Frames required before accepting detected trump rank.",
    )
    p.add_argument("--fps", type=float, default=2.0, help="Capture fps in screen mode.")
    p.add_argument("--stable-frames", type=int, default=3, help="Frames required for stable event.")
    p.add_argument("--min-init-hand", type=int, default=12, help="Minimum hand cards to emit init_hand.")
    p.add_argument("--jsonl", default="events.jsonl", help="Append events to JSONL file. Use '-' to disable.")
    p.add_argument("--bbox", default="", help="Optional capture bbox: left,top,right,bottom.")
    p.add_argument("--frame-dir", default="", help="Offline mode: read frames from directory.")
    p.add_argument(
        "--save-frame-dir",
        default="",
        help="Optional directory to save raw frames used for recognition.",
    )
    p.add_argument(
        "--save-debug-dir",
        default="",
        help="Optional directory to save debug frames with detection boxes.",
    )
    p.add_argument("--max-frames", type=int, default=0, help="Stop after N frames (0 means unlimited).")
    return p.parse_args()


def main() -> None:
    args = parse_args()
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
    trump_templates: Dict[str, List[np.ndarray]] = {}
    trump_rank = normalize_rank_text(args.trump_rank) if args.trump_rank else None
    if trump_rank is not None and trump_rank not in TRUMP_RANKS:
        raise ValueError(f"--trump-rank must be one of {sorted(TRUMP_RANKS)}")
    if trump_rank is None:
        ensure_trump_templates(trump_template_dir)
        trump_templates = load_trump_templates(trump_template_dir)
        if not trump_templates:
            print(
                json.dumps(
                    {
                        "warning": "missing_trump_templates",
                        "message": "Wildcard detection requires trump rank; use --trump-rank to override.",
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )

    bbox = parse_bbox(args.bbox) if args.bbox else None
    jsonl_path = None if args.jsonl == "-" else Path(args.jsonl)
    save_frame_dir = Path(args.save_frame_dir) if args.save_frame_dir else None
    save_debug_dir = Path(args.save_debug_dir) if args.save_debug_dir else None
    if save_frame_dir is not None:
        save_frame_dir.mkdir(parents=True, exist_ok=True)
    if save_debug_dir is not None:
        save_debug_dir.mkdir(parents=True, exist_ok=True)

    hand_latch = StableLatch(["self"], args.stable_frames)
    seat_latch = StableLatch(SEATS, args.stable_frames)
    seat_peak_cards: Dict[str, List[CardItem]] = {s: [] for s in SEATS}
    seat_peak_conf: Dict[str, float] = {s: 0.0 for s in SEATS}
    trump_candidate = trump_rank or ""
    trump_candidate_cnt = 0
    trump_delay_frames = int(round(max(0.0, args.trump_detect_delay_sec) * max(0.1, args.fps)))
    init_hand_done = False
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
            emit_event(event, jsonl_path)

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

        hand_results = mark_wildcards(
            frame, detect_hand_ranks(frame, templates), mode="hand", trump_rank=trump_rank
        )
        table_results = mark_wildcards(
            frame, detect_table_ranks(frame, templates), mode="table", trump_rank=trump_rank
        )
        if save_debug_dir is not None:
            draw_debug(frame, [*hand_results, *table_results], save_debug_dir / f"frame_{frame_id:06d}.png")

        hand_cards = cards_from_results(hand_results)
        hand_sig = cards_signature(hand_cards)

        if not init_hand_done and len(hand_cards) >= args.min_init_hand:
            if hand_latch.update("self", hand_sig):
                event = Event(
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
                )
                emit_with_ids(event)
                init_hand_done = True
                hand_latch.mark_emitted("self", hand_sig)

        by_seat = split_table_by_seat(table_results, frame.shape[1], frame.shape[0])
        for seat in SEATS:
            seat_results = repair_singleton_rank_outlier(by_seat[seat])
            seat_cards = cards_from_results(seat_results)
            seat_conf = mean_confidence(seat_results)
            seat_cards, seat_conf = stabilize_same_rank_count_dropout(
                seat,
                seat_cards,
                seat_conf,
                seat_peak_cards,
                seat_peak_conf,
            )
            seat_sig = cards_signature(seat_cards)
            if not seat_latch.update(seat, seat_sig):
                continue

            prev_sig = seat_latch.emitted_sig[seat]
            if seat_sig == "":
                if prev_sig != "":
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
                seat_peak_cards[seat] = []
                seat_peak_conf[seat] = 0.0
                seat_latch.mark_emitted(seat, seat_sig)
                continue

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
