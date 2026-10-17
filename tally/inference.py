"""Who holds what: Monte-Carlo inference over the hidden cards.

Hard facts are exact: the multiset of unseen cards and how many cards each
hidden player holds. Everything else is *soft evidence* — how real players
behave — expressed as likelihood factors, never as certainties:

* playing a single / pair / triple of a rank makes it less likely the player
  still holds more of it (people rarely split sets);
* a bomb makes holding a further copy of that rank unlikely;
* passing on an opponent's single / pair / triple makes it less likely the
  player had a natural (non-bomb-breaking) way to beat it. Passing on a small
  joker is the classic tell for "no big joker".

We draw random deals of the unseen cards consistent with the hard facts and
weight each deal by the product of these factors (importance sampling). All
reported numbers are weighted frequencies over the deals.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from .cards import N_SLOTS, NATURAL, SLOT_BJ, SLOT_SJ, SLOT_WILD, slot_power

N_SAMPLES = 4000


@dataclass
class Evidence:
    seat: str
    kind: str                 # kept | bomb_rest | pass_single | pass_pair | pass_triple
    slot: int = -1            # rank slot concerned (kept / bomb_rest)
    power: int = 0            # power to beat (pass_*)
    strength: float = 1.0     # how informative it is: 0..1 scales it down, above 1 sharpens it
    later: np.ndarray = field(default_factory=lambda: np.zeros(N_SLOTS, np.int16))


@dataclass
class SeatStats:
    mean: np.ndarray          # expected count per slot
    p_has: np.ndarray         # P(count >= 1) per slot
    p_bomb_rank: np.ndarray   # P(can bomb with natural rank i, wilds included), shape (13,)
    p_any_bomb: float
    exp_bombs: float
    p_four_jokers: float


@dataclass
class Inference:
    seats: dict[str, SeatStats]
    p_opp_bomb_rank: np.ndarray   # P(some opponent can bomb rank i)
    p_opp_any_bomb: float
    ess: float                    # effective sample size (quality of the estimate)
    deals: Optional[np.ndarray] = None    # (n, seats, 16) sampled hands, kept for what-if questions
    weights: Optional[np.ndarray] = None  # (n,) normalised
    order: tuple[str, ...] = ()

    def hands(self, seat: str) -> Optional[np.ndarray]:
        if self.deals is None or seat not in self.order:
            return None
        return self.deals[:, self.order.index(seat), :]

    def p_beat(self, seat: str, combo, level: Optional[str]) -> tuple[float, float]:
        """(P that `seat` can beat `combo` with the same combo type, P with a bomb).

        Natural beaters only count when they do not break a 4+ set, the same
        convention the pass evidence uses."""
        h = self.hands(seat)
        if h is None or combo is None:
            return 0.0, 0.0
        w = self.weights
        if combo.is_bomb:
            return 0.0, float((_bomb_beats(h, combo, level) * w).sum())
        nat = _natural_beats(h, combo, level)
        bomb = _bomb_beats(h, combo, level)
        return float((nat * w).sum()), float((bomb * w).sum())


# Likelihood tables, indexed by how many further copies the player held.
# Calibrated on logged deals: after a single / pair the player held no more of it about 2 times in 3.
_KEPT = np.array([1.0, 0.1, 0.05, 0.03, 0.02, 0.02, 0.02, 0.02, 0.02])
_KEPT_SOFT = np.array([1.0, 0.8, 0.6, 0.45, 0.3, 0.2, 0.2, 0.2, 0.2])  # level cards / jokers


def _deal_leaning(pool: np.ndarray, sizes: list[int], bias: np.ndarray, rng: np.random.Generator,
                  n: int) -> tuple[np.ndarray, np.ndarray]:
    """Random deals that lean the way the evidence points, plus the log factor that undoes the lean.

    Cards are handed out one at a time; seat s gets the next card of slot x with
    probability ∝ free places × bias[s, x] instead of ∝ free places. Weighting
    each deal by prior / proposal keeps the estimate exact, while far fewer deals
    are wasted on hands the evidence rules out (two seats that both just played
    their 9s leave only ~2% of plain random deals usable)."""
    sizes = _fit_sizes(pool, sizes)
    cards = np.repeat(np.arange(N_SLOTS), pool)
    k = len(sizes)
    out = np.zeros((n, k, N_SLOTS), np.int16)
    free = np.tile(np.array(sizes, float), (n, 1))
    log_ratio = np.zeros(n)
    rows = np.arange(n)
    for slot in rng.permutation(cards):
        b = bias[:, slot][None, :]
        weight = free * b
        tot = weight.sum(axis=1)
        r = rng.random(n) * tot
        seat = (np.cumsum(weight, axis=1) < r[:, None]).sum(axis=1)
        seat = np.minimum(seat, k - 1)
        log_ratio += np.log(tot) - np.log(free.sum(axis=1)) - np.log(b[0, seat])
        out[rows, seat, slot] += 1
        free[rows, seat] -= 1
    return out, log_ratio


def _fit_sizes(pool: np.ndarray, sizes: list[int]) -> list[int]:
    total = int(pool.sum())
    sizes = list(sizes)
    if sum(sizes) != total:  # recognition drift: keep proportions, fix the total
        if sum(sizes) == 0:
            sizes = [total // len(sizes)] * len(sizes)
        scale = total / max(1, sum(sizes))
        sizes = [int(round(s * scale)) for s in sizes]
        sizes[-1] = total - sum(sizes[:-1])
    return sizes


def _lean(seats: list[str], evidence: list["Evidence"]) -> np.ndarray:
    """Proposal bias per seat and slot: away from ranks a seat has shown it has no more of."""
    bias = np.ones((len(seats), N_SLOTS))
    idx = {s: i for i, s in enumerate(seats)}
    for ev in evidence:
        if ev.kind in ("kept", "bomb_rest") and ev.seat in idx and 0 <= ev.slot < N_SLOTS:
            bias[idx[ev.seat], ev.slot] = min(bias[idx[ev.seat], ev.slot], max(0.25, 1 - 0.75 * ev.strength))
    return bias


def _has_single_beater(h: np.ndarray, power: int, level: Optional[str]) -> np.ndarray:
    """h: (n, 16) hand counts → bool (n,) a natural single beats `power`
    without breaking a 4+ set."""
    ok = np.zeros(h.shape[0], bool)
    for slot in range(N_SLOTS):
        if slot_power(slot, level) <= power:
            continue
        c = h[:, slot]
        if slot in (SLOT_SJ, SLOT_BJ, SLOT_WILD):
            ok |= c >= 1
        else:
            ok |= (c >= 1) & (c <= 3)
    return ok


def _has_pair_beater(h: np.ndarray, power: int, level: Optional[str]) -> np.ndarray:
    ok = np.zeros(h.shape[0], bool)
    wild = h[:, SLOT_WILD]
    for slot in range(13):
        if slot_power(slot, level) <= power:
            continue
        c = h[:, slot]
        ok |= ((c >= 2) & (c <= 3)) | ((c == 1) & (wild >= 1))
    if slot_power(SLOT_SJ, level) > power:
        ok |= h[:, SLOT_SJ] == 2
    if slot_power(SLOT_BJ, level) > power:
        ok |= h[:, SLOT_BJ] == 2
    return ok


def _has_triple_beater(h: np.ndarray, power: int, level: Optional[str]) -> np.ndarray:
    ok = np.zeros(h.shape[0], bool)
    for slot in range(13):
        if slot_power(slot, level) > power:
            ok |= h[:, slot] == 3
    return ok


def _run_beater(h: np.ndarray, start: int, width: int, each: int) -> np.ndarray:
    """Some run of the same shape starting above `start` (wildcards fill gaps)."""
    wild = h[:, SLOT_WILD]
    last = 13 - width
    ok = np.zeros(h.shape[0], bool)
    for s in range(start + 1, last + 1):
        ranks = [12 if i == -1 else i for i in range(s, s + width)]
        miss = sum(np.maximum(0, each - h[:, r]) for r in ranks)
        ok |= miss <= wild
    return ok


def _natural_beats(h: np.ndarray, combo, level: Optional[str]) -> np.ndarray:
    from . import rules
    k = combo.kind
    if k == rules.SINGLE:
        return _has_single_beater(h, combo.power, level)
    if k == rules.PAIR:
        return _has_pair_beater(h, combo.power, level)
    if k == rules.TRIPLE:
        return _has_triple_beater(h, combo.power, level)
    if k == rules.FULL_HOUSE:
        trip = _has_triple_beater(h, combo.power, level)
        pairs = ((h[:, :13] >= 2) & (h[:, :13] <= 3)).sum(axis=1)
        return trip & (pairs >= 2)
    if k == rules.STRAIGHT:
        return _run_beater(h, combo.power, 5, 1)
    if k == rules.TUBE:
        return _run_beater(h, combo.power, 3, 2)
    if k == rules.PLATE:
        return _run_beater(h, combo.power, 2, 3)
    return np.zeros(h.shape[0], bool)


def _bomb_beats(h: np.ndarray, combo, level: Optional[str]) -> np.ndarray:
    """A bomb in the hand that beats `combo` (any bomb beats a non-bomb).
    Straight flushes are invisible here: the samples carry no suits."""
    nat = h[:, :13]
    wild = h[:, SLOT_WILD][:, None]
    size = np.where(nat >= 2, nat + wild, 0)              # best bomb size per rank, wilds included
    four_j = (h[:, SLOT_SJ] == 2) & (h[:, SLOT_BJ] == 2)
    if not combo.is_bomb:
        return (size >= 4).any(axis=1) | four_j
    tier = np.where(size >= 4, np.where(size <= 5, size * 10, size * 10 + 5), 0)
    powers = np.array([slot_power(i, level) for i in range(13)])
    if combo.kind == "four_jokers":
        return np.zeros(h.shape[0], bool)
    my_tier = combo.bomb_tier
    stronger = (tier > my_tier) | ((tier == my_tier) & (powers[None, :] > combo.power))
    return (stronger & (size >= 4)).any(axis=1) | four_j


def _log_weights(deals: np.ndarray, seats: list[str], evidence: list[Evidence], level: Optional[str]) -> np.ndarray:
    logw = np.zeros(deals.shape[0])
    idx = {s: i for i, s in enumerate(seats)}
    for ev in evidence:
        if ev.seat not in idx:
            continue
        h = deals[:, idx[ev.seat], :] + ev.later  # the hand as it was back then
        if ev.kind == "kept":
            soft = ev.slot >= 13 or (level and ev.slot < 13 and NATURAL[ev.slot] == level)
            table = _KEPT_SOFT if soft else _KEPT
            f = table[np.clip(h[:, ev.slot], 0, len(table) - 1)]
        elif ev.kind == "bomb_rest":
            f = np.where(h[:, ev.slot] >= 1, 0.3, 1.0)
        elif ev.kind == "pass_single":
            if ev.power == slot_power(SLOT_SJ, level):        # passed a small joker
                f = np.where(h[:, SLOT_BJ] >= 1, 0.3, 1.0)
            else:
                f = np.where(_has_single_beater(h, ev.power, level), 0.5, 1.0)
        elif ev.kind == "pass_pair":
            f = np.where(_has_pair_beater(h, ev.power, level), 0.55, 1.0)
        elif ev.kind == "pass_triple":
            f = np.where(_has_triple_beater(h, ev.power, level), 0.6, 1.0)
        else:
            continue
        f = f ** ev.strength if ev.strength > 1 else 1.0 - ev.strength * (1.0 - f)
        logw += np.log(np.maximum(f, 1e-6))
    return logw


def _bomb_stats(h: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, float, float, float]:
    nat = h[:, :13]
    wild = h[:, SLOT_WILD][:, None]
    can = (nat + wild >= 4) & (nat >= 2)
    p_rank = (can * w[:, None]).sum(axis=0)
    four_j = (h[:, SLOT_SJ] == 2) & (h[:, SLOT_BJ] == 2)
    any_b = can.any(axis=1) | four_j
    n4 = (nat >= 4).sum(axis=1)
    n3 = (nat == 3).sum(axis=1)
    n2 = (nat == 2).sum(axis=1)
    wl = h[:, SLOT_WILD]
    use3 = np.minimum(wl, n3)
    rest = wl - use3
    bombs = n4 + use3 + ((rest >= 2) & (n2 >= 1)) + four_j
    return p_rank, float((any_b * w).sum()), float((bombs * w).sum()), float((four_j * w).sum())


def infer(
    pool: np.ndarray,
    sizes: dict[str, int],
    evidence: list[Evidence],
    level: Optional[str],
    opponents: tuple[str, ...] = ("left", "right"),
    n: int = N_SAMPLES,
    seed: int = 7,
) -> Optional[Inference]:
    seats = [s for s in sizes]
    if not seats or pool.sum() == 0:
        return None
    rng = np.random.default_rng(seed)
    deals, log_ratio = _deal_leaning(np.maximum(pool, 0).astype(int), [sizes[s] for s in seats],
                                     _lean(seats, evidence), rng, n)
    logw = _log_weights(deals, seats, evidence, level) + log_ratio
    logw -= logw.max()
    # Evidence too sharp for the sample: temper it, but only as much as needed.
    for t in (1.0, 0.85, 0.7, 0.55, 0.4, 0.3):
        w = np.exp(logw * t)
        ess = float(w.sum() ** 2 / (w ** 2).sum())
        if ess >= n * 0.03:
            break
    w /= w.sum()

    out: dict[str, SeatStats] = {}
    opp_can = np.zeros((n, 13), bool)
    opp_any = np.zeros(n, bool)
    for i, s in enumerate(seats):
        h = deals[:, i, :]
        p_rank, p_any, e_b, p4 = _bomb_stats(h, w)
        out[s] = SeatStats(
            mean=(h * w[:, None]).sum(axis=0),
            p_has=((h >= 1) * w[:, None]).sum(axis=0),
            p_bomb_rank=p_rank,
            p_any_bomb=p_any,
            exp_bombs=e_b,
            p_four_jokers=p4,
        )
        if s in opponents:
            nat, wild = h[:, :13], h[:, SLOT_WILD][:, None]
            can = (nat + wild >= 4) & (nat >= 2)
            opp_can |= can
            opp_any |= can.any(axis=1) | ((h[:, SLOT_SJ] == 2) & (h[:, SLOT_BJ] == 2))
    return Inference(
        seats=out,
        p_opp_bomb_rank=(opp_can * w[:, None]).sum(axis=0),
        p_opp_any_bomb=float((opp_any * w).sum()),
        ess=ess,
        deals=deals,
        weights=w,
        order=tuple(seats),
    )
