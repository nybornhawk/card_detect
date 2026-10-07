"""Guandan combination rules (牌型判定), wildcard-aware.

Only what the counter needs: recognise what a set of played cards *is*, and
compare strength well enough to label plays and to reason about passes.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Optional, Sequence

from .cards import BJ, NATURAL, SJ, Card, single_power

SINGLE, PAIR, TRIPLE, FULL_HOUSE = "single", "pair", "triple", "full_house"
STRAIGHT, TUBE, PLATE = "straight", "tube", "plate"
BOMB, STRAIGHT_FLUSH, FOUR_JOKERS = "bomb", "straight_flush", "four_jokers"

KIND_LABEL = {
    SINGLE: "单张",
    PAIR: "对子",
    TRIPLE: "三张",
    FULL_HOUSE: "三带二",
    STRAIGHT: "顺子",
    TUBE: "三连对",
    PLATE: "钢板",
    BOMB: "炸弹",
    STRAIGHT_FLUSH: "同花顺",
    FOUR_JOKERS: "四王",
}


@dataclass(frozen=True)
class Combo:
    kind: str
    power: int          # comparable within the same kind (and bomb tier)
    size: int
    rank: Optional[str] = None  # main rank (single/pair/triple/bomb/full house)

    @property
    def is_bomb(self) -> bool:
        return self.kind in (BOMB, STRAIGHT_FLUSH, FOUR_JOKERS)

    @property
    def bomb_tier(self) -> int:
        """Ordering across bomb families: 4炸 < 5炸 < 同花顺 < 6炸 < 7炸 < 8炸 ... < 四王."""
        if self.kind == FOUR_JOKERS:
            return 100
        if self.kind == STRAIGHT_FLUSH:
            return 55
        if self.kind == BOMB:
            return self.size * 10 if self.size <= 5 else self.size * 10 + 5
        return 0

    @property
    def label(self) -> str:
        if self.kind == BOMB:
            return f"{self.size}炸"
        return KIND_LABEL[self.kind]

    def beats(self, other: "Combo") -> bool:
        if self.is_bomb or other.is_bomb:
            if self.bomb_tier != other.bomb_tier:
                return self.bomb_tier > other.bomb_tier
            return self.power > other.power
        return self.kind == other.kind and self.size == other.size and self.power > other.power


def _seq_ranks(start: int, width: int) -> list[str]:
    """start = -1 means Ace played low (A,2,3,...)."""
    return ["A" if i == -1 else NATURAL[i] for i in range(start, start + width)]


def _fit_sequence(nat: Counter, wilds: int, width: int, each: int) -> Optional[int]:
    """Best (highest) start index such that `nat` + wilds forms `width` consecutive
    ranks with `each` copies. Returns None when impossible."""
    if any(r in (SJ, BJ) for r in nat):
        return None
    best = None
    for start in range(-1, 13 - width + 1):
        seq = _seq_ranks(start, width)
        if any(r not in seq for r in nat):
            continue
        if any(nat[r] > each for r in seq):
            continue
        need = sum(each - nat[r] for r in seq)
        if need == wilds:
            best = start
    return best


def classify(cards: Sequence[Card], level: Optional[str]) -> Optional[Combo]:
    n = len(cards)
    if n == 0:
        return None
    wilds = sum(1 for c in cards if c.is_wild(level))
    nat_cards = [c for c in cards if not c.is_wild(level)]
    nat = Counter(c.rank for c in nat_cards)
    jokers = nat[SJ] + nat[BJ]

    if n == 4 and nat[SJ] == 2 and nat[BJ] == 2:
        return Combo(FOUR_JOKERS, 0, 4)

    def level_or(rank: str) -> int:
        return single_power(rank, level)

    # n-of-a-kind (wild fills in). Jokers only pair with an identical joker.
    if len(nat) <= 1:
        rank = next(iter(nat)) if nat else level
        if rank in (SJ, BJ):
            if wilds == 0 and n <= 2:
                return Combo(SINGLE if n == 1 else PAIR, level_or(rank), n, rank)
        else:
            p = level_or(rank)
            if n == 1:
                return Combo(SINGLE, p, 1, rank)
            if n == 2:
                return Combo(PAIR, p, 2, rank)
            if n == 3:
                return Combo(TRIPLE, p, 3, rank)
            if n >= 4:
                return Combo(BOMB, p, n, rank)

    if jokers:
        return None

    if n == 5:
        start = _fit_sequence(nat, wilds, 5, 1)
        if start is not None:
            suits = {c.suit for c in nat_cards}
            kind = STRAIGHT_FLUSH if len(suits) == 1 else STRAIGHT
            return Combo(kind, start, 5)
        # full house: a triple + a pair (wilds may complete either)
        best = None
        for t in nat:
            for p in nat:
                if t == p:
                    continue
                if set(nat) - {t, p}:
                    continue
                need = max(0, 3 - nat[t]) + max(0, 2 - nat[p])
                if nat[t] <= 3 and nat[p] <= 2 and need == wilds:
                    if best is None or level_or(t) > best[0]:
                        best = (level_or(t), t)
        if best:
            return Combo(FULL_HOUSE, best[0], 5, best[1])
        return None

    if n == 6:
        start = _fit_sequence(nat, wilds, 3, 2)
        if start is not None:
            return Combo(TUBE, start, 6)
        start = _fit_sequence(nat, wilds, 2, 3)
        if start is not None:
            return Combo(PLATE, start, 6)
    return None


def describe(cards: Sequence[Card], level: Optional[str]) -> str:
    combo = classify(cards, level)
    return combo.label if combo else "未知牌型"
