"""Game state for one deal, rebuilt from the event log (event sourcing).

Keeping the raw events and folding them on every change means manual fixes
(delete a misread play, force the level) are trivial and always consistent.
"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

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
    display_order,
    slot_counts,
    slot_label,
    slot_power,
    slot_total,
    sort_cards,
)
from .advisor import advise
from .deduce import Profile, kept_strength, lead_flags, read_table
from .holdings import narrate, read_holdings
from .inference import Evidence, Inference, infer
from .tracker import Event

SEAT_ORDER = ("self", "right", "top", "left")      # turn order (counter-clockwise)
SEAT_NAME = {"self": "我", "right": "下家", "top": "对家", "left": "上家"}
PARTNER = {"self": "top", "top": "self", "left": "right", "right": "left"}
FINISH_NAME = {1: "头游", 2: "二游", 3: "三游", 4: "末游"}
HAND_SIZE = 27


def card_json(c: Card, level: Optional[str]) -> dict:
    return {"r": c.rank, "s": c.suit, "w": c.is_wild(level)}


def play_order(cards: list[Card], combo: Optional[rules.Combo], level: Optional[str]) -> list[Card]:
    """How a play reads best: runs low→high (wildcards last), sets by size."""
    if combo and combo.kind in (rules.STRAIGHT, rules.STRAIGHT_FLUSH, rules.TUBE, rules.PLATE):
        nat = [c for c in cards if not c.is_wild(level)]
        wild = [c for c in cards if c.is_wild(level)]
        ace_low = combo.power == -1
        key = lambda c: -1 if (ace_low and c.rank == "A") else NATURAL.index(c.rank)
        return sorted(nat, key=key) + wild
    if combo and combo.kind == rules.FULL_HOUSE:
        main = [c for c in cards if c.rank == combo.rank]
        return main + sort_cards([c for c in cards if c.rank != combo.rank], level)
    return sort_cards(cards, level)


@dataclass
class Action:
    kind: str                 # play | pass
    seat: str
    ts: float
    play_id: Optional[int] = None
    cards: list[Card] = field(default_factory=list)
    stale: bool = False       # was already on the table when we joined mid-deal


class Game:
    def __init__(self, number: int = 1) -> None:
        self.number = number
        self.events: list[Event] = []
        self.level_override: Optional[str] = None
        self.deleted: set[int] = set()
        self.started = time.time()
        self._cache_key = None
        self._cache: Optional[Inference] = None

    # -- event log ------------------------------------------------------------

    def add(self, ev: Event) -> None:
        self.events.append(ev)

    def delete_play(self, play_id: int) -> None:
        self.deleted.add(play_id)

    def restore_play(self, play_id: int) -> None:
        self.deleted.discard(play_id)

    # -- fold -----------------------------------------------------------------

    def _fold(self):
        level = None
        partial = False
        hand: list[Card] = []
        actions: list[Action] = []
        by_id: dict[int, Action] = {}
        partner_snaps: list[tuple[int, list[Card]]] = []
        for ev in self.events:
            if ev.kind == "game_start":
                partial = ev.partial
                level = ev.level or level
            elif ev.kind == "level":
                level = ev.level
            elif ev.kind == "hand":
                if not actions:
                    hand = list(ev.cards)
            elif ev.kind == "play":
                a = Action("play", ev.seat, ev.ts, ev.play_id, list(ev.cards), stale=ev.partial)
                by_id[ev.play_id] = a
                actions.append(a)
            elif ev.kind == "amend":
                if ev.play_id in by_id:
                    by_id[ev.play_id].cards = list(ev.cards)
            elif ev.kind == "pass":
                actions.append(Action("pass", ev.seat, ev.ts))
            elif ev.kind == "partner_hand":
                partner_snaps.append((len(actions), list(ev.cards)))
        if self.level_override:
            level = self.level_override
        actions = [a for a in actions if not (a.kind == "play" and a.play_id in self.deleted)]
        return level, partial, hand, actions, partner_snaps

    # -- snapshot ---------------------------------------------------------------

    def snapshot(self) -> dict:
        level, partial, init_hand, actions, partner_snaps = self._fold()
        warnings: list[str] = []

        played: dict[str, list[Card]] = {s: [] for s in SEAT_ORDER}
        for a in actions:
            if a.kind == "play":
                played[a.seat].extend(a.cards)

        # My hand now: initial hand minus my plays (match by rank when a suit was unreadable).
        my_hand = list(init_hand)
        fresh_self = [c for a in actions if a.kind == "play" and a.seat == "self" and not a.stale for c in a.cards]
        for c in fresh_self:
            if c in my_hand:
                my_hand.remove(c)
            else:
                same = [h for h in my_hand if h.rank == c.rank]
                if same:
                    my_hand.remove(same[0])
        if not level:
            warnings.append("没认出级牌：点右上角「级」手动指定")
        if init_hand and len(init_hand) < HAND_SIZE and not partial:
            warnings.append(f"起手牌只识别到 {len(init_hand)} 张")

        remaining: dict[str, Optional[int]] = {}
        for s in SEAT_ORDER:
            if s == "self":
                remaining[s] = len(my_hand)
            elif partial:
                remaining[s] = None
            else:
                remaining[s] = max(0, HAND_SIZE - len(played[s]))

        # Finishing order, tricks, evidence.
        finish: dict[str, int] = {}
        counts = {s: 0 for s in SEAT_ORDER}
        tricks: list[dict] = []
        trick = None
        top: Optional[tuple[str, rules.Combo]] = None
        evidence: list[Evidence] = []

        # Pre-compute, for each action index, what each seat plays afterwards.
        suffix: dict[str, np.ndarray] = {s: np.zeros(N_SLOTS, np.int16) for s in SEAT_ORDER}
        suffix_at: list[dict[str, np.ndarray]] = [None] * len(actions)
        for i in range(len(actions) - 1, -1, -1):
            suffix_at[i] = {s: v.copy() for s, v in suffix.items()}
            a = actions[i]
            if a.kind == "play":
                suffix[a.seat] += np.array(slot_counts(a.cards, level), np.int16)

        leads = lead_flags(actions)
        for i, a in enumerate(actions):
            if a.kind == "play":
                combo = rules.classify(a.cards, level)
                if top is None or top[0] == a.seat or trick is None:
                    trick = {"leader": a.seat, "entries": []}
                    tricks.append(trick)
                trick["entries"].append(
                    {
                        "kind": "play",
                        "seat": a.seat,
                        "id": a.play_id,
                        "cards": [card_json(c, level) for c in play_order(a.cards, combo, level)],
                        "label": combo.label if combo else "",
                        "bomb": bool(combo and combo.is_bomb),
                    }
                )
                top = (a.seat, combo) if combo else top
                if not partial:
                    counts[a.seat] += len(a.cards)
                    if counts[a.seat] >= HAND_SIZE and a.seat not in finish:
                        finish[a.seat] = len(finish) + 1
                elif a.seat == "self" and not my_hand and "self" not in finish:
                    finish["self"] = len(finish) + 1
                if a.seat != "self" and combo:
                    evidence.extend(self._play_evidence(a, combo, level, suffix_at[i][a.seat], leads[i]))
            else:
                if trick is not None:
                    trick["entries"].append({"kind": "pass", "seat": a.seat})
                if top and top[0] != a.seat and a.seat != "self" and PARTNER[a.seat] != top[0]:
                    ev = self._pass_evidence(a.seat, top[1], suffix_at[i][a.seat], level)
                    if ev:
                        evidence.append(ev)
        if partial and "self" not in finish and init_hand and not my_hand:
            finish["self"] = len(finish) + 1

        # Partner's real hand, revealed once I am out (only trusted if the count matches).
        partner_known: Optional[list[Card]] = None
        if not partial:
            for idx, cards in reversed(partner_snaps):
                partner_played_then = sum(
                    len(a.cards) for a in actions[:idx] if a.kind == "play" and a.seat == "top"
                )
                if len(cards) == HAND_SIZE - partner_played_then:
                    rest = list(cards)
                    for a in actions[idx:]:
                        if a.kind == "play" and a.seat == "top":
                            for c in a.cards:
                                same = [h for h in rest if h == c] or [h for h in rest if h.rank == c.rank]
                                if same:
                                    rest.remove(same[0])
                    partner_known = rest
                    break

        # Unseen pool.
        mine = slot_counts(my_hand, level)
        out_by_slot = [0] * N_SLOTS
        for s in SEAT_ORDER:
            for c in played[s]:
                out_by_slot[c.slot(level)] += 1
        init_slots = slot_counts(init_hand, level)
        self_played = slot_counts(fresh_self, level)
        pool = np.zeros(N_SLOTS, int)
        for slot in range(N_SLOTS):
            others_played = out_by_slot[slot] - self_played[slot]
            pool[slot] = slot_total(slot, level) - init_slots[slot] - others_played
        if (pool < 0).any():
            bad = [slot_label(i, level) for i in np.nonzero(pool < 0)[0]]
            warnings.append("识别可能有误：" + "、".join(bad) + " 出现次数超过总数")
            pool = np.maximum(pool, 0)
        partner_slots = slot_counts(partner_known, level) if partner_known is not None else [0] * N_SLOTS
        hidden_pool = pool - np.array(partner_slots)
        hidden_pool = np.maximum(hidden_pool, 0)

        # Inference.
        sizes: dict[str, int] = {}
        for s in ("left", "top", "right"):
            if s == "top" and partner_known is not None:
                continue
            n = remaining[s]
            if n is None:  # joined mid-game: split the pool evenly
                n = int(hidden_pool.sum()) // 3
            if n > 0:
                sizes[s] = n
        inf = self._infer(hidden_pool, sizes, evidence, level)

        reading = read_table(level, init_hand, actions, partial, partner_known)
        advice = None
        if init_hand:
            try:
                advice = advise(level, my_hand, hidden_pool, reading, remaining, finish, inf)
            except Exception as e:  # advice must never take the counter down with it
                warnings.append(f"出牌建议出错：{e}")

        snap = {
            "number": self.number,
            "level": level,
            "levelForced": bool(self.level_override),
            "partial": partial,
            "warnings": warnings,
            "counter": self._counter(level, mine, out_by_slot, pool, partner_slots, inf, reading.watch),
            "seats": self._seats(level, played, remaining, finish, actions, partner_known, inf, reading.profiles),
            "hand": self._hand(level, my_hand, hidden_pool),
            "tricks": tricks[-14:],
            "trickCount": len(tricks),
            "inference": {"ess": round(inf.ess) if inf else 0, "oppAnyBomb": round(inf.p_opp_any_bomb, 3) if inf else None},
            "deleted": sorted(self.deleted),
            "advice": advice,
            "facts": [f.json() for f in reversed(reading.facts)][:40],
            "actionCount": len(actions),
        }
        snap["tips"] = self._tips(snap, level, pool, partner_known)
        try:
            holds = read_holdings(level, hidden_pool, remaining, finish, actions, reading.profiles, inf, partner_known)
        except Exception as e:  # same rule as the advice
            holds = {"seats": {}, "pairs": []}
            warnings.append(f"手牌推断出错：{e}")
        for s, items in holds["seats"].items():
            snap["seats"][s]["holds"] = items
        snap["pairs"] = holds["pairs"]
        # The counting sentences join the reasoning list, in play order.
        facts = sorted(reading.facts + narrate(holds, actions, level), key=lambda f: f.at)
        snap["facts"] = [f.json() for f in reversed(facts)][:40]
        return snap

    # -- evidence -----------------------------------------------------------------

    @staticmethod
    def _play_evidence(a: Action, combo: rules.Combo, level, later: np.ndarray, lead: bool = False) -> list[Evidence]:
        """'Played it, so no more of it', weighted per play type (see deduce.kept_strength)."""
        out = []
        if not combo.is_bomb:
            for slot in {c.slot(level) for c in a.cards if not c.is_wild(level)}:
                strength = kept_strength(combo, a.cards, slot, lead, level)
                if strength > 0:
                    out.append(Evidence(a.seat, "kept", slot=slot, later=later, strength=strength))
        elif combo.kind == rules.BOMB and combo.rank and combo.rank not in (SJ, BJ):
            out.append(Evidence(a.seat, "bomb_rest", slot=Card(combo.rank, "S").slot(level), later=later))
        return out

    @staticmethod
    def _pass_evidence(seat: str, facing: Optional[rules.Combo], later: np.ndarray, level=None) -> Optional[Evidence]:
        if facing is None:
            return None
        kind = {rules.SINGLE: "pass_single", rules.PAIR: "pass_pair", rules.TRIPLE: "pass_triple"}.get(facing.kind)
        if not kind:
            return None
        strength = 1.0
        if kind == "pass_single":
            # Passing a small single says little (players keep their cards); from a K up it is a real tell.
            strength = 1.0 if facing.power >= slot_power(11, level) else (0.5 if facing.power >= slot_power(8, level) else 0.15)
        return Evidence(seat, kind, power=facing.power, later=later, strength=strength)

    def _infer(self, pool, sizes, evidence, level) -> Optional[Inference]:
        key = (tuple(pool.tolist()), tuple(sorted(sizes.items())), level,
               tuple((e.seat, e.kind, e.slot, e.power, e.strength, tuple(e.later.tolist())) for e in evidence))
        if key != self._cache_key:
            self._cache_key = key
            self._cache = infer(pool, sizes, evidence, level)
        return self._cache

    # -- views ----------------------------------------------------------------------

    @staticmethod
    def _counter(level, mine, out_by_slot, pool, partner_slots, inf, watch=None) -> list[dict]:
        rows = []
        for slot in display_order(level):
            row = {
                "slot": slot,
                "label": slot_label(slot, level),
                "kind": "joker" if slot in (SLOT_SJ, SLOT_BJ) else ("wild" if slot == SLOT_WILD else
                         ("level" if level and slot < 13 and NATURAL[slot] == level else "rank")),
                "total": slot_total(slot, level),
                "mine": mine[slot],
                "played": out_by_slot[slot],
                "left": int(pool[slot]),
                "partner": int(partner_slots[slot]),
                "bomb": None,
                "watch": (watch or {}).get(slot),
            }
            if inf is not None and slot < 13:
                row["bomb"] = round(float(inf.p_opp_bomb_rank[slot]), 3)
            rows.append(row)
        return rows

    @staticmethod
    def _seats(level, played, remaining, finish, actions, partner_known, inf, profiles=None) -> dict:
        out = {}
        last: dict[str, Optional[Action]] = {s: None for s in SEAT_ORDER}
        for a in actions:
            last[a.seat] = a
        for s in SEAT_ORDER:
            a = last[s]
            info = {
                "name": SEAT_NAME[s],
                "role": "me" if s == "self" else ("partner" if s == "top" else "opponent"),
                "remaining": remaining[s],
                "playedCount": len(played[s]),
                "finish": finish.get(s),
                "finishName": FINISH_NAME.get(finish.get(s)),
                "last": None,
                "stats": None,
                "known": [card_json(c, level) for c in sort_cards(partner_known, level)] if (s == "top" and partner_known is not None) else None,
            }
            if a is not None:
                if a.kind == "play":
                    combo = rules.classify(a.cards, level)
                    info["last"] = {"kind": "play", "cards": [card_json(c, level) for c in play_order(a.cards, combo, level)],
                                    "label": combo.label if combo else ""}
                else:
                    info["last"] = {"kind": "pass"}
            if inf is not None and s in inf.seats:
                st = inf.seats[s]
                top_bombs = sorted(
                    ({"rank": NATURAL[i], "p": round(float(st.p_bomb_rank[i]), 3)} for i in range(13)),
                    key=lambda d: -d["p"],
                )[:3]
                info["stats"] = {
                    "bj": round(float(st.p_has[SLOT_BJ]), 3),
                    "sj": round(float(st.p_has[SLOT_SJ]), 3),
                    "bjMean": round(float(st.mean[SLOT_BJ]), 2),
                    "sjMean": round(float(st.mean[SLOT_SJ]), 2),
                    "wild": round(float(st.p_has[SLOT_WILD]), 3),
                    "bomb": round(st.p_any_bomb, 3),
                    "bombs": round(st.exp_bombs, 2),
                    "fourJokers": round(st.p_four_jokers, 3),
                    "topBombs": [b for b in top_bombs if b["p"] >= 0.05],
                }
                n = remaining[s]
                if n is not None and 0 < n <= 10:
                    info["likely"] = _likely_cards(st, level, n)
            if profiles is not None and s != "self":
                info["reads"] = _profile_reads(profiles[s], level)
            out[s] = info
        return out

    @staticmethod
    def _hand(level, my_hand: list[Card], hidden_pool: np.ndarray) -> dict:
        """My cards plus 'boss' marks: which of my singles / pairs / triples no
        unseen card can beat (bombs aside)."""
        cards = sort_cards(my_hand, level)
        pool = hidden_pool
        wild_out = int(pool[SLOT_WILD])

        def best_out(need: int) -> int:
            best = 0
            for slot in range(N_SLOTS):
                if slot == SLOT_WILD:
                    if need == 1 and pool[slot] >= 1:
                        best = max(best, slot_power(slot, level))
                    continue
                c = int(pool[slot])
                if slot in (SLOT_SJ, SLOT_BJ):
                    ok = c >= need and need <= 2
                else:
                    ok = c + wild_out >= need and c >= 1
                if ok:
                    best = max(best, slot_power(slot, level))
            if need >= 2 and wild_out >= need:
                best = max(best, slot_power(SLOT_WILD, level))
            return best

        top = {1: best_out(1), 2: best_out(2), 3: best_out(3)}
        mine = Counter(c.slot(level) for c in my_hand)
        wild_mine = mine.get(SLOT_WILD, 0)
        groups = []
        for slot in display_order(level):
            n = mine.get(slot, 0)
            if not n:
                continue
            p = slot_power(slot, level)
            size = n + (wild_mine if slot not in (SLOT_SJ, SLOT_BJ, SLOT_WILD) else 0)
            groups.append({
                "label": slot_label(slot, level),
                "slot": slot,
                "n": n,
                "boss1": p >= top[1],
                "boss2": size >= 2 and p >= top[2] and slot != SLOT_WILD,
                "boss3": size >= 3 and p >= top[3] and slot not in (SLOT_SJ, SLOT_BJ, SLOT_WILD),
                "bomb": slot < 13 and n >= 4,
            })
        def lab(power: int) -> Optional[str]:
            if power == 0:
                return None
            for slot in range(N_SLOTS):
                if slot != SLOT_WILD and slot_power(slot, level) == power:
                    return slot_label(slot, level)
            return None
        return {
            "cards": [card_json(c, level) for c in cards],
            "count": len(cards),
            "groups": groups,
            "outTop": {"single": lab(top[1]), "pair": lab(top[2]), "triple": lab(top[3])},
        }

    @staticmethod
    def _tips(snap: dict, level, pool, partner_known) -> list[dict]:
        tips: list[dict] = []
        seats = snap["seats"]
        for s in ("right", "left"):
            n = seats[s]["remaining"]
            if n is not None and 0 < n <= 6 and not seats[s]["finish"]:
                tips.append({"level": "danger", "text": f"{seats[s]['name']}只剩 {n} 张，别给他顺牌型的机会"})
            elif n is not None and 0 < n <= 10 and not seats[s]["finish"]:
                tips.append({"level": "warn", "text": f"{seats[s]['name']}剩 {n} 张"})
        n = seats["top"]["remaining"]
        if n is not None and 0 < n <= 6 and not seats["top"]["finish"]:
            tips.append({"level": "info", "text": f"对家只剩 {n} 张，可以考虑给他送牌"})
        bj, sj = int(pool[SLOT_BJ]), int(pool[SLOT_SJ])
        if bj == 0 and sj > 0:
            tips.append({"level": "info", "text": f"大王已出完，外面的小王({sj})就是最大单张"})
        elif bj == 0 and sj == 0:
            tips.append({"level": "info", "text": "四张王都已出完"})
        for s in ("right", "left"):
            st = seats[s]["stats"]
            if st and pool[SLOT_BJ] > 0 and st["bj"] < 0.15:
                tips.append({"level": "info", "text": f"{seats[s]['name']}大概率没有大王"})
        hand = snap["hand"]
        boss = [g["label"] for g in hand["groups"] if g["boss1"]]
        if boss and hand["count"]:
            tips.append({"level": "good", "text": "你的 " + "、".join(boss[:4]) + " 现在是最大单张（炸弹除外）"})
        return tips[:6]


# --------------------------------------------------------------------------- seat summaries


def _likely_cards(st, level, n: int) -> list[dict]:
    """The cards a seat most probably still holds, as (rank, expected count, P(has))."""
    rows = []
    for slot in range(N_SLOTS):
        p = float(st.p_has[slot])
        if p >= 0.45:
            rows.append({"label": slot_label(slot, level) if slot != SLOT_WILD else "配",
                         "slot": slot, "mean": round(float(st.mean[slot]), 1), "p": round(p, 2)})
    rows.sort(key=lambda r: (-r["p"], -slot_power(r["slot"], level)))
    return rows[: max(3, min(8, n))]


def _profile_reads(prof: Profile, level) -> list[dict]:
    """Short chips under a seat: what it led, what it cannot beat, what it must hold."""
    from .deduce import KIND_WORD, power_label
    out = []
    if prof.leads:
        first = KIND_WORD.get(prof.leads[0], "")
        kinds = []
        for k in prof.leads:
            if KIND_WORD.get(k) and KIND_WORD[k] not in kinds:
                kinds.append(KIND_WORD[k])
        out.append({"k": "lead", "t": "首发" + first + ("" if len(kinds) <= 1 else " · 爱出" + "/".join(kinds[:3]))})
    for k in prof.wants:
        out.append({"k": "lead", "t": f"要{KIND_WORD.get(k, '')}?"})
    names = {rules.SINGLE: "单", rules.PAIR: "对", rules.TRIPLE: "三张"}
    for kind in (rules.SINGLE, rules.PAIR, rules.TRIPLE):
        if kind in prof.caps:
            p = prof.caps[kind]
            if kind == rules.SINGLE and p == slot_power(SLOT_SJ, level):
                out.append({"k": "cap", "t": "没大王?"})
            else:
                out.append({"k": "cap", "t": f"{names[kind]}≤{power_label(p, level)}?"})
    for slot, n in sorted(prof.at_least.items()):
        out.append({"k": "holds", "t": f"≥{n}张{NATURAL[slot]}"})
    if prof.bombs:
        out.append({"k": "bomb", "t": "炸过 " + " ".join(f"{sz}×{NATURAL[sl]}" for sz, sl in prof.bombs)})
    split = [NATURAL[sl] for sl in sorted(prof.no_bomb) if not any(sl == b[1] for b in prof.bombs)]
    if split:
        out.append({"k": "split", "t": "拆过 " + "、".join(split[:5])})
    return out
