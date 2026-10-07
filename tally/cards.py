"""Card model for Guandan (掼蛋): two decks, 108 cards.

Conventions
-----------
* Natural ranks: "2".."10", "J", "Q", "K", "A".
* Jokers: "SJ" = small joker (小王, the black/grey one), "BJ" = big joker (大王, the red one).
* Suits: "S" spade, "H" heart, "C" club, "D" diamond; jokers have suit None.
* The *level* (级牌 / trump rank) is the natural rank currently being played.
  Its two heart copies are wildcards (逢人配).

For counting we collapse cards into 16 *slots*:
  0..12  natural ranks 2..A (the level rank stays in its natural slot)
  13     small joker
  14     big joker
  15     wildcard (heart of the level rank)
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

NATURAL = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A")
SUITS = ("S", "H", "C", "D")
SJ, BJ = "SJ", "BJ"
ALL_RANKS = NATURAL + (SJ, BJ)

SLOT_SJ, SLOT_BJ, SLOT_WILD = 13, 14, 15
N_SLOTS = 16

RANK_LABEL = {r: r for r in NATURAL}
RANK_LABEL.update({SJ: "小王", BJ: "大王"})
SUIT_GLYPH = {"S": "♠", "H": "♥", "C": "♣", "D": "♦", None: ""}

_NAT_INDEX = {r: i for i, r in enumerate(NATURAL)}


@dataclass(frozen=True, order=True)
class Card:
    rank: str
    suit: Optional[str] = None

    @property
    def is_joker(self) -> bool:
        return self.rank in (SJ, BJ)

    def is_wild(self, level: Optional[str]) -> bool:
        return level is not None and self.rank == level and self.suit == "H"

    def slot(self, level: Optional[str]) -> int:
        if self.rank == SJ:
            return SLOT_SJ
        if self.rank == BJ:
            return SLOT_BJ
        if self.is_wild(level):
            return SLOT_WILD
        return _NAT_INDEX[self.rank]

    def __str__(self) -> str:  # e.g. "10♥", "大王"
        return RANK_LABEL[self.rank] + SUIT_GLYPH[self.suit]


def natural_index(rank: str) -> int:
    return _NAT_INDEX[rank]


def single_power(rank: str, level: Optional[str]) -> int:
    """Strength of a rank as a single / in pairs & triples.

    2 < 3 < ... < A < level < small joker < big joker.
    """
    if rank == BJ:
        return 16
    if rank == SJ:
        return 15
    if level is not None and rank == level:
        return 14
    return _NAT_INDEX[rank] + 1  # 1..13


def slot_power(slot: int, level: Optional[str]) -> int:
    if slot == SLOT_WILD:
        return single_power(level, level) if level else 14
    if slot == SLOT_SJ:
        return 15
    if slot == SLOT_BJ:
        return 16
    return single_power(NATURAL[slot], level)


def slot_label(slot: int, level: Optional[str] = None) -> str:
    if slot == SLOT_WILD:
        return "逢人配"
    if slot == SLOT_SJ:
        return "小王"
    if slot == SLOT_BJ:
        return "大王"
    return NATURAL[slot]


def slot_total(slot: int, level: Optional[str]) -> int:
    """How many physical cards share this slot in a 108-card double deck."""
    if slot in (SLOT_SJ, SLOT_BJ, SLOT_WILD):
        return 2
    if level is not None and NATURAL[slot] == level:
        return 6  # 8 minus the two heart wildcards
    return 8


def display_order(level: Optional[str]) -> list[int]:
    """Slots ordered strong → weak, the way a 记牌器 is read."""
    order = [SLOT_BJ, SLOT_SJ]
    if level:
        order += [SLOT_WILD, _NAT_INDEX[level]]
    order += [i for i in reversed(range(13)) if not (level and NATURAL[i] == level)]
    return order


def slot_counts(cards: Iterable[Card], level: Optional[str]) -> list[int]:
    out = [0] * N_SLOTS
    for c in cards:
        out[c.slot(level)] += 1
    return out


def sort_cards(cards: Iterable[Card], level: Optional[str], descending: bool = True) -> list[Card]:
    suit_order = {"S": 0, "H": 1, "C": 2, "D": 3, None: 4}
    return sorted(
        cards,
        key=lambda c: (single_power(c.rank, level) + (0.5 if c.is_wild(level) else 0), -suit_order[c.suit]),
        reverse=descending,
    )


def parse_cards(text: str) -> list[Card]:
    """Parse a compact string such as "10H 10S QD BJ SJ 2C" (tests / manual input)."""
    out = []
    for tok in text.split():
        if tok in (SJ, BJ):
            out.append(Card(tok))
            continue
        rank, suit = tok[:-1], tok[-1]
        if rank not in _NAT_INDEX or suit not in SUITS:
            raise ValueError(f"bad card token: {tok!r}")
        out.append(Card(rank, suit))
    return out


def full_deck() -> Counter:
    deck: Counter = Counter()
    for r in NATURAL:
        for s in SUITS:
            deck[Card(r, s)] += 2
    deck[Card(SJ)] += 2
    deck[Card(BJ)] += 2
    return deck


def format_cards(cards: Sequence[Card]) -> str:
    return " ".join(str(c) for c in cards)
