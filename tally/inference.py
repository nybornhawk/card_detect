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
    strength: float = 1.0     # multiplier on how informative it is (0..1)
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


# Likelihood tables, indexed by how many further copies the player held.
_KEPT = np.array([1.0, 0.5, 0.3, 0.15, 0.08, 0.05, 0.05, 0.05, 0.05])
_KEPT_SOFT = np.array([1.0, 0.8, 0.6, 0.45, 0.3, 0.2, 0.2, 0.2, 0.2])  # level cards / jokers


def _deal(pool: np.ndarray, sizes: list[int], rng: np.random.Generator, n: int) -> np.ndarray:
    """Random deals → counts array of shape (n, len(sizes), N_SLOTS)."""
    cards = np.repeat(np.arange(N_SLOTS), pool)
    total = len(cards)
    sizes = list(sizes)
    if sum(sizes) != total:  # recognition drift: keep proportions, fix the total
        if sum(sizes) == 0:
            sizes = [total // len(sizes)] * len(sizes)
        scale = total / max(1, sum(sizes))
        sizes = [int(round(s * scale)) for s in sizes]
        sizes[-1] = total - sum(sizes[:-1])
    perm = np.argsort(rng.random((n, total)), axis=1)
    dealt = cards[perm]
    out = np.zeros((n, len(sizes), N_SLOTS), np.int16)
    start = 0
    eye = np.eye(N_SLOTS, dtype=np.int16)
    for i, sz in enumerate(sizes):
        if sz > 0:
            out[:, i, :] = eye[dealt[:, start : start + sz]].sum(axis=1)
        start += sz
    return out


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
        f = 1.0 - ev.strength * (1.0 - f)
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
    deals = _deal(np.maximum(pool, 0).astype(int), [sizes[s] for s in seats], rng, n)
    logw = _log_weights(deals, seats, evidence, level)
    logw -= logw.max()
    w = np.exp(logw)
    ess = float(w.sum() ** 2 / (w ** 2).sum())
    if ess < n * 0.03:  # evidence too sharp for the sample: temper it
        w = np.exp(logw * 0.5)
        ess = float(w.sum() ** 2 / (w ** 2).sum())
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
    )
