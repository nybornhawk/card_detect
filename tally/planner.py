"""组牌 (hand planning): split a hand into combos the way a player would.

A plan is scored by two things the 戴长胜 lessons keep coming back to:

* 手数 (hands): how many plays it takes to empty the hand. 三带二 merges a
  triple and a pair into one hand.
* 轮次 (controls): hands nobody outside can beat with the same combo type
  (bombs aside), plus the bombs themselves. Each control wins the lead back.

Cost of a combo = 2 − [it is a control] (a bomb costs a little less again), so a
plan costs about 2·hands − controls and lower is better. Breaking four Qs + three Ks + three As to make a straight flush
gives one control for three, and the search rejects it — exactly the "掼蛋不是
为同花顺服务，是为轮次服务" point.

The search is a memoised DP over rank counts that always consumes the lowest
remaining rank first, so the cost is additive and every split is visited once.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

import numpy as np

from . import rules
from .cards import (
    BJ,
    N_SLOTS,
    NATURAL,
    SJ,
    SLOT_BJ,
    SLOT_SJ,
    SLOT_WILD,
    Card,
    single_power,
    slot_power,
)

NEG = -99
COMBO_COST = 2.0
BOMB_BONUS = 1.25   # a bomb is a control you can play at any time: worth more than a boss combo


def seq(start: int, width: int) -> list[int]:
    """Natural slots of a run; start -1 means the Ace plays low."""
    return [12 if i == -1 else i for i in range(start, start + width)]


# --------------------------------------------------------------------------- what is still out there


@dataclass
class OutTops:
    """Strongest natural (non-bomb) combo of each type the unseen cards can form."""
    single: int = NEG
    pair: int = NEG
    triple: int = NEG
    straight: int = NEG
    tube: int = NEG
    plate: int = NEG

    def get(self, kind: str) -> int:
        if kind == rules.FULL_HOUSE:
            return self.triple
        return getattr(self, kind, NEG)


def out_tops(pool: Sequence[int], level: Optional[str]) -> OutTops:
    pool = [int(x) for x in pool]
    wild = pool[SLOT_WILD]
    t = OutTops()
    for slot in range(N_SLOTS):
        c = pool[slot]
        p = slot_power(slot, level)
        if slot == SLOT_WILD:
            if c >= 1:
                t.single = max(t.single, p)
            if c >= 2:
                t.pair = max(t.pair, p)
            continue
        if c >= 1:
            t.single = max(t.single, p)
        if slot in (SLOT_SJ, SLOT_BJ):
            if c >= 2:
                t.pair = max(t.pair, p)
            continue
        if c >= 1 and c + wild >= 2:
            t.pair = max(t.pair, p)
        if c >= 1 and c + wild >= 3:
            t.triple = max(t.triple, p)
    for kind, width, each, last in ((rules.STRAIGHT, 5, 1, 8), (rules.TUBE, 3, 2, 10), (rules.PLATE, 2, 3, 11)):
        for s in range(-1, last + 1):
            ranks = seq(s, width)
            if sum(max(0, each - pool[r]) for r in ranks) <= wild and any(pool[r] for r in ranks):
                setattr(t, kind, max(getattr(t, kind), s))
    return t


# --------------------------------------------------------------------------- combos in a plan


@dataclass
class Atom:
    kind: str
    power: int
    size: int
    need: dict                 # slot -> count (SLOT_WILD for wildcards)
    rank: Optional[str] = None
    control: bool = False
    cards: list = field(default_factory=list)

    @property
    def combo(self) -> rules.Combo:
        return rules.Combo(self.kind, self.power, self.size, self.rank)

    @property
    def is_bomb(self) -> bool:
        return self.kind in (rules.BOMB, rules.STRAIGHT_FLUSH, rules.FOUR_JOKERS)

    @property
    def label(self) -> str:
        return self.combo.label


def _rank_of(slot: int, level: Optional[str]) -> str:
    if slot == SLOT_SJ:
        return SJ
    if slot == SLOT_BJ:
        return BJ
    if slot == SLOT_WILD:
        return level or "2"
    return NATURAL[slot]


def make_set(slot: int, n_nat: int, n_wild: int, level: Optional[str]) -> Atom:
    n = n_nat + n_wild
    rank = _rank_of(slot, level)
    p = single_power(rank, level)
    kind = {1: rules.SINGLE, 2: rules.PAIR, 3: rules.TRIPLE}.get(n, rules.BOMB)
    need = {slot: n_nat} if n_nat else {}
    if n_wild:
        need[SLOT_WILD] = need.get(SLOT_WILD, 0) + n_wild
    return Atom(kind, p, n, need, rank)


def _run(kind: str, start: int, width: int, each: int, counts, wild_left: int) -> Optional[Atom]:
    need: dict = {}
    wild = 0
    for r in seq(start, width):
        have = min(each, counts[r])
        if have:
            need[r] = need.get(r, 0) + have
        wild += each - have
    if wild > wild_left:
        return None
    if wild:
        need[SLOT_WILD] = wild
    return Atom(kind, start, width * each, need)


# --------------------------------------------------------------------------- the search


class Planner:
    """Best split of a hand. `pool` is what is still unseen (decides controls)."""

    def __init__(self, level: Optional[str], pool: Sequence[int]) -> None:
        self.level = level
        self.tops = out_tops(pool, level)
        self.memo: dict = {}

    # -- costs ----------------------------------------------------------------

    def is_control(self, a: Atom) -> bool:
        if a.is_bomb:
            return True
        return self.tops.get(a.kind) <= a.power

    def cost(self, a: Atom) -> float:
        a.control = self.is_control(a)
        if a.is_bomb:
            return COMBO_COST - 1.0 - BOMB_BONUS
        return COMBO_COST - (1.0 if a.control else 0.0)

    # -- public ---------------------------------------------------------------

    def plan(self, counts: Sequence[int]) -> tuple[float, list[Atom]]:
        """counts: 16 slot counts. Returns (cost, atoms)."""
        nat = tuple(int(x) for x in counts[:13])
        key = (nat, int(counts[SLOT_SJ]), int(counts[SLOT_BJ]), int(counts[SLOT_WILD]))
        cost = self._best(key)
        atoms = []
        while key in self.memo and self.memo[key][1] is not None:
            _, atom, nxt = self.memo[key]
            atoms.append(atom)
            key = nxt
        atoms.extend(self._tail(key)[1])
        for a in atoms:
            a.control = self.is_control(a)
        return cost, atoms

    def score(self, counts: Sequence[int]) -> float:
        nat = tuple(int(x) for x in counts[:13])
        return self._best((nat, int(counts[SLOT_SJ]), int(counts[SLOT_BJ]), int(counts[SLOT_WILD])))

    # -- internals ----------------------------------------------------------------

    def _tail(self, key) -> tuple[float, list[Atom]]:
        """No natural cards left: jokers and wildcards."""
        _, sj, bj, w = key
        level = self.level
        if sj == 2 and bj == 2:
            a = Atom(rules.FOUR_JOKERS, 0, 4, {SLOT_SJ: 2, SLOT_BJ: 2})
            rest = self._tail((key[0], 0, 0, w))
            return self.cost(a) + rest[0], [a] + rest[1]
        atoms: list[Atom] = []
        for slot, n in ((SLOT_BJ, bj), (SLOT_SJ, sj)):
            if n == 2:
                atoms.append(make_set(slot, 2, 0, level))
            elif n == 1:
                atoms.append(make_set(slot, 1, 0, level))
        if w == 2:
            pair = Atom(rules.PAIR, single_power(level or "2", level), 2, {SLOT_WILD: 2}, level)
            singles = [Atom(rules.SINGLE, single_power(level or "2", level), 1, {SLOT_WILD: 1}, level) for _ in range(2)]
            atoms_pair = atoms + [pair]
            atoms_single = atoms + singles
            c1 = sum(self.cost(a) for a in atoms_pair)
            c2 = sum(self.cost(a) for a in atoms_single)
            return (c1, atoms_pair) if c1 <= c2 else (c2, atoms_single)
        if w == 1:
            atoms.append(Atom(rules.SINGLE, single_power(level or "2", level), 1, {SLOT_WILD: 1}, level))
        return sum(self.cost(a) for a in atoms), atoms

    def _best(self, key) -> float:
        hit = self.memo.get(key)
        if hit is not None:
            return hit[0]
        nat, sj, bj, w = key
        low = next((i for i in range(13) if nat[i]), None)
        if low is None:
            cost = self._tail(key)[0]
            self.memo[key] = (cost, None, None)
            return cost
        best = (float("inf"), None, None)
        for atom in self._options(nat, w, low):
            nxt = self._apply(key, atom)
            c = self.cost(atom) + self._best(nxt)
            if c < best[0] - 1e-9:
                best = (c, atom, nxt)
        self.memo[key] = best
        return best[0]

    @staticmethod
    def _apply(key, atom: Atom):
        nat, sj, bj, w = key
        nat = list(nat)
        for slot, n in atom.need.items():
            if slot < 13:
                nat[slot] -= n
            elif slot == SLOT_SJ:
                sj -= n
            elif slot == SLOT_BJ:
                bj -= n
            else:
                w -= n
        return (tuple(nat), sj, bj, w)

    def _options(self, nat, w, r) -> list[Atom]:
        level = self.level
        n = nat[r]
        out: list[Atom] = []
        # Sets of rank r (use every copy when a wildcard is added: anything else is dominated).
        for k in range(1, n + 1):
            out.append(make_set(r, k, 0, level))
        for j in range(1, w + 1):
            out.append(make_set(r, n, j, level))
        # 三带二 with r as the triple or as the pair.
        trip_ways = [(k, j) for k in range(1, n + 1) for j in range(0, w + 1) if k + j == 3 and (j == 0 or k == n)]
        pair_ways = [(k, j) for k in range(1, n + 1) for j in range(0, w + 1) if k + j == 2 and (j == 0 or k == n)]
        for t in range(13):
            if t == r or not nat[t]:
                continue
            for k, j in trip_ways:          # r is the triple, t the pair
                if nat[t] >= 2:
                    out.append(self._full_house(r, k, j, t, 2, 0))
                elif w - j >= 1:
                    out.append(self._full_house(r, k, j, t, 1, 1))
            for k, j in pair_ways:          # r is the pair, t the triple
                if nat[t] >= 3:
                    out.append(self._full_house(t, 3, 0, r, k, j))
                elif nat[t] >= 2 and w - j >= 1:
                    out.append(self._full_house(t, 2, 1, r, k, j))
        # Runs that contain r as their lowest natural card.
        for kind, width, each, last in ((rules.STRAIGHT, 5, 1, 8), (rules.TUBE, 3, 2, 10), (rules.PLATE, 2, 3, 11)):
            for s in range(-1, last + 1):
                ranks = seq(s, width)
                if r not in ranks:
                    continue
                # Lower ranks are all empty (r is the lowest), so they come from wildcards.
                a = _run(kind, s, width, each, nat, w)
                if a is not None and a.need.get(r):
                    out.append(a)
        return out

    def _full_house(self, t: int, tk: int, tj: int, p: int, pk: int, pj: int) -> Atom:
        need = {t: tk, p: pk}
        if tj + pj:
            need[SLOT_WILD] = tj + pj
        rank = NATURAL[t]
        return Atom(rules.FULL_HOUSE, single_power(rank, self.level), 5, need, rank)


# --------------------------------------------------------------------------- straight flushes and real cards


def straight_flushes(cards: Sequence[Card], level: Optional[str]) -> list[list[Card]]:
    """Every straight flush the hand can make (wildcards fill gaps)."""
    wilds = [c for c in cards if c.is_wild(level)]
    out = []
    for suit in "SHCD":
        have = {}
        for c in cards:
            if c.suit == suit and not c.is_wild(level) and not c.is_joker:
                have.setdefault(NATURAL.index(c.rank), c)
        for s in range(-1, 9):
            picked, missing = [], 0
            for r in seq(s, 5):
                if r in have:
                    picked.append(have[r])
                else:
                    missing += 1
            if missing <= len(wilds) and missing < 5 and len(picked) >= 3:
                out.append(picked + wilds[:missing])
    return out


def assign_cards(atoms: list[Atom], hand: Sequence[Card], level: Optional[str]) -> None:
    """Give each atom real cards from the hand (atoms that already have cards keep them)."""
    rest = list(hand)
    for a in atoms:
        for c in a.cards:
            if c in rest:
                rest.remove(c)
    for a in atoms:
        if a.cards:
            continue
        picked = []
        for slot, n in a.need.items():
            for _ in range(n):
                c = next((c for c in rest if c.slot(level) == slot), None)
                if c is not None:
                    rest.remove(c)
                    picked.append(c)
        a.cards = picked


def slot_vector(cards: Sequence[Card], level: Optional[str]) -> np.ndarray:
    v = np.zeros(N_SLOTS, int)
    for c in cards:
        v[c.slot(level)] += 1
    return v


def best_plan(hand: Sequence[Card], level: Optional[str], pool: Sequence[int],
              planner: Optional[Planner] = None) -> tuple[float, list[Atom]]:
    """Best plan for real cards, trying each straight flush as well."""
    planner = planner or Planner(level, pool)
    counts = slot_vector(hand, level)
    best_cost, best_atoms = planner.plan(counts)
    for sf in straight_flushes(hand, level):
        rest = list(hand)
        for c in sf:
            rest.remove(c)
        cost, atoms = planner.plan(slot_vector(rest, level))
        combo = rules.classify(sf, level)
        if combo is None or combo.kind != rules.STRAIGHT_FLUSH:
            continue
        sf_atom = Atom(rules.STRAIGHT_FLUSH, combo.power, 5, {}, cards=list(sf), control=True)
        cost += planner.cost(sf_atom)
        if cost < best_cost - 1e-9:
            best_cost, best_atoms = cost, [sf_atom] + atoms
    assign_cards(best_atoms, hand, level)
    return best_cost, best_atoms


def plan_summary(atoms: list[Atom]) -> dict:
    hands = len(atoms)
    controls = sum(1 for a in atoms if a.control)
    bombs = sum(1 for a in atoms if a.is_bomb)
    return {"hands": hands, "controls": controls, "bombs": bombs, "losers": hands - controls}
