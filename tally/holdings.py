"""Who holds how many of each rank, the way the lessons count, with honest confidence.

The lessons (戴长胜) count every rank the same way: when a rank is played, its
other copies sit with the seats that did not just play it ("对家上对J → 两个对手
占了五张J"), and a seat that would not beat a card has none above it. Checked
on logged deals, those habits are right about 2 times in 3, not always, which
is why the lessons say "有可能" and "应该" and revise as play goes on.

So the conclusions here come in two strengths:

* ✓ pure counting (cards left in each hand, seats that are out or open) -- always true;
* ≈ the lessons' habits, weighed: the Monte-Carlo deals in inference.py carry
  them as soft evidence, and a statement is only made when the weighted deals
  agree often enough. Its probability goes with it.
"""
from __future__ import annotations

from math import comb
from typing import Optional

import numpy as np

from . import rules
from .cards import display_order
from .deduce import (PAIR_NAME, SEAT_NAME, SEAT_ORDER, Fact, Holdings, combo_text, hold_label, lead_flags,
                     kept_strength, seats_in_play, STRONG)
from .inference import Inference

# Thresholds checked against logged deals: statements made at 0.6-0.85 came true
# about 3 times in 4, those from 0.85 up about 19 times in 20.
P_NONE = 0.6         # say "has none" from this probability up
P_EXACT = 0.6        # say "has n"
P_SOME = 0.9         # say "has at least one"
LIFT = 3.0           # ...and only when the plays made it this many times likelier (in odds) than the
                     # card counts alone: a seat with 5 cards left "has no J" at 70% without anyone
                     # having shown anything, and that is not a read


def _prior(total: int, size: int, unseen: int) -> np.ndarray:
    """P(seat holds k of `total` copies) from the counts alone: `size` of `unseen` hidden cards are its."""
    k = np.arange(total + 1)
    out = np.array([comb(total, i) * comb(unseen - total, size - i) if i <= size else 0 for i in k], float)
    return out / max(out.sum(), 1e-12)


def _lifted(p: float, p0: float) -> bool:
    odds = lambda x: x / max(1e-9, 1 - x)
    return odds(p) >= LIFT * odds(p0)


def _dist(inf: Optional[Inference], seat: str, slot: int, top: int) -> Optional[np.ndarray]:
    h = inf.hands(seat) if inf is not None else None
    if h is None:
        return None
    counts = np.clip(h[:, slot], 0, top)
    return np.bincount(counts, weights=inf.weights, minlength=top + 1)


def _close(per: dict, seats, slot: int, total: int, inf: Optional[Inference]) -> None:
    """Every seat but one is pinned down (none / exact): the last one holds the rest.

    '对家+上家 = 3 张 3', then 上家 leads a single 3 → 对家 has 2. Each seat's own
    probability can miss that, so it is said here, as likely as the others' claims together."""
    pinned = {s: v for s, v in per.items() if v[0] in ("none", "exact")}
    rest = [s for s in seats if s not in pinned]
    if len(rest) != 1 or not pinned:
        return
    n = total - sum(v[1] for v in pinned.values())
    if n < 0:
        return
    sure = all(v[3] for v in pinned.values())
    p = 1.0 if sure else min(v[2] for v in pinned.values())
    if not sure and inf is not None and inf.weights is not None:
        hit = np.ones(len(inf.weights), bool)
        for s, v in pinned.items():
            h = inf.hands(s)
            if h is not None:
                hit &= h[:, slot] == v[1]
        p = float(inf.weights[hit].sum())
    per[rest[0]] = ("exact" if n else "none", n, p, sure)


def read_holdings(level: Optional[str], pool: np.ndarray, remaining: dict, finish: dict, actions: list,
                  profiles: dict, inf: Optional[Inference], partner_known: Optional[list] = None) -> dict:
    """Per seat and rank: exact / at least / none, plus ranks that two seats share between them."""
    seats = seats_in_play(remaining, finish, partner_known)
    out = {"seats": {s: [] for s in ("right", "top", "left")}, "pairs": []}
    hold = Holdings(level)
    for a, lead in zip(actions, lead_flags(actions)):
        if a.kind == "play":
            hold.saw_play(a.seat, rules.classify(a.cards, level), a.cards, lead)
    pairs: dict[tuple, list] = {}
    unseen = sum(remaining.get(s) or 0 for s in seats)
    for slot in display_order(level):
        total = int(pool[slot])
        h = hold.slot(slot, total, seats, remaining, profiles)
        if h is None:
            continue
        per: dict[str, tuple] = {}             # seat -> (kind, n, p, sure)
        for s in seats:
            hard = h.sure_per.get(s)
            if hard:
                per[s] = (*hard, 1.0, True)
                continue
            d = _dist(inf, s, slot, total)
            if d is None:
                continue
            size = remaining.get(s)
            p0 = _prior(total, size, max(unseen, total)) if size is not None else np.zeros(total + 1)
            if d[0] >= P_NONE and _lifted(d[0], p0[0]):
                per[s] = ("none", 0, float(d[0]), False)
                continue
            k = int(np.argmax(d[1:])) + 1
            if d[k] >= P_EXACT and _lifted(d[k], p0[k]):
                per[s] = ("exact", k, float(d[k]), False)
            elif 1 - d[0] >= P_SOME:
                per[s] = ("atleast", 1, float(1 - d[0]), False)
        _close(per, seats, slot, total, inf)
        label = hold_label(slot)
        for s, (kind, n, p, sure) in per.items():
            why = "；".join(w for t, w in h.whys.items() if w and (t == s or kind != "none"))
            out["seats"][s].append({"slot": slot, "label": label, "kind": kind, "n": n, "total": total,
                                    "sure": sure, "p": round(p, 2), "why": why})
        # Two seats share the rank when the third (if any) has none and neither of them is pinned down.
        pair, p_pair, sure_pair = None, 0.0, False
        if h.sure_pair:
            pair, p_pair, sure_pair = h.sure_pair, 1.0, True
        else:
            holders = tuple(s for s in SEAT_ORDER if s in seats and per.get(s, ("",))[0] != "none")
            out_seats = [s for s in seats if s not in holders]
            if len(holders) == 2 and out_seats and not any(per.get(s, ("",))[0] == "exact" for s in holders):
                pair, p_pair = holders, min(per[s][2] for s in out_seats)
        if pair:
            why = "；".join(w for t, w in h.whys.items() if w and t not in pair)
            pairs.setdefault(pair, []).append({"slot": slot, "label": label, "n": total, "sure": sure_pair,
                                               "p": round(p_pair, 2), "why": why})
    out["pairs"] = [{"seats": list(k), "names": [SEAT_NAME[s] for s in k], "items": v} for k, v in pairs.items()]
    return out


def narrate(holds: dict, actions: list, level: Optional[str]) -> list[Fact]:
    """Say the counts the way the lessons do: '对家出对J → 两个对手占了 5 张 J'."""
    plays: dict[int, list[int]] = {}
    for i, (a, lead) in enumerate(zip(actions, lead_flags(actions))):
        if a.kind == "play" and a.seat != "self":
            combo = rules.classify(a.cards, level)
            for slot in {c.slot(level) for c in a.cards if not c.is_wild(level)}:
                if (combo and combo.is_bomb) or kept_strength(combo, a.cards, slot, lead, level) >= STRONG:
                    plays.setdefault(slot, []).append(i)

    def cause(slot: int, holders) -> tuple[int, str]:
        """The latest play of this rank by a seat the statement rules out: that is what it rests on."""
        for i in reversed(plays.get(slot, [])):
            a = actions[i]
            if a.seat not in holders:
                return i, f"{SEAT_NAME[a.seat]}出{combo_text(rules.classify(a.cards, level), level)} → "
        return len(actions) - 1, ""

    def pct(item) -> str:
        return "" if item["sure"] else f"（约 {round(item['p'] * 100)}%）"

    facts = []
    for s in ("right", "top", "left"):
        for it in holds["seats"].get(s, []):
            if it["kind"] != "exact" or it["n"] == 0:
                continue
            at, why = cause(it["slot"], {s})
            lab, n, total = it["label"], it["n"], it["total"]
            bomb = "（成炸）" if n >= 4 and it["slot"] < 13 else ""
            if n < total:
                text = f"{SEAT_NAME[s]}有 {n} 张 {lab}{bomb}"
            elif n == 1:
                text = f"最后 1 张 {lab} 在{SEAT_NAME[s]}"
            else:
                text = f"剩下的 {n} 张 {lab} 都在{SEAT_NAME[s]}{bomb}"
            facts.append(Fact(s, "count", why + text + pct(it), it["sure"], at, key=f"hold-{it['slot']}-{s}"))
    for p in holds["pairs"]:
        names = PAIR_NAME.get(tuple(p["seats"]), "+".join(p["names"]))
        for it in p["items"]:
            if it["sure"] and len(p["seats"]) == 2 and not it["why"]:
                continue             # only two hands left: every rank is "theirs", nothing to say
            at, why = cause(it["slot"], set(p["seats"]))
            facts.append(Fact(None, "count", f"{why}{names}占了 {it['n']} 张 {it['label']}{pct(it)}",
                              it["sure"], at, key=f"hold-{it['slot']}"))
    return facts
