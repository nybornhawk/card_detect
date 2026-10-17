"""Read the table like the 戴长胜 lessons do, and say it in words.

Walks the actions in order and keeps the unseen pool as it was at every
moment, so each conclusion is tied to the play that produced it. Conclusions
are *facts*: a sentence, who it is about, and whether it is certain (pure
counting) or only likely (it assumes players do not hold back for no reason).

What it looks for, each one taken from a lesson:

* 断: a rank, the jokers or the wildcards are all gone.
* 开局盯牌: the ranks I have none or one of are the ones opponents bomb with.
* 压不住: passing on an opponent's single / pair / triple caps what you hold
  (passing on a small joker → no big joker).
* 越级: beating a 6 with a 2 means no single 7..A to spare.
* 拆牌: a rank played in two separate plays was not a bomb.
* 炸过: a seat that bombed with a four of X keeps only bigger bombs, if any.
* 鸽笼: partner's pair stood, both opponents passed, three of a higher rank
  are out → partner holds at least one of them.
* 首发: the first combo a seat leads is the one it wants to run.
* 小顺子接不回: a seat that led a small straight, got beaten and could not come
  back over it probably wants full houses (三带二).
* 不出单: an opponent who never leads singles is sitting on them.
* 占了几张: who holds the rest of a rank (Holdings here, weighed in holdings.py).

It also works out whose turn it is and what is on the table.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from . import rules
from .cards import (
    N_SLOTS,
    NATURAL,
    SLOT_BJ,
    SLOT_SJ,
    SLOT_WILD,
    Card,
    display_order,
    slot_counts,
    slot_label,
    slot_power,
    slot_total,
)

SEAT_ORDER = ("self", "right", "top", "left")
SEAT_NAME = {"self": "我", "right": "下家", "top": "对家", "left": "上家"}
PARTNER = {"self": "top", "top": "self", "left": "right", "right": "left"}
HAND_SIZE = 27
KIND_WORD = {
    rules.SINGLE: "单张", rules.PAIR: "对子", rules.TRIPLE: "三张", rules.FULL_HOUSE: "三带二",
    rules.STRAIGHT: "顺子", rules.TUBE: "三连对", rules.PLATE: "钢板", rules.BOMB: "炸弹",
    rules.STRAIGHT_FLUSH: "同花顺", rules.FOUR_JOKERS: "四王",
}
KIND_SHORT = {
    rules.SINGLE: "单", rules.PAIR: "对", rules.TRIPLE: "三张", rules.FULL_HOUSE: "三带二",
    rules.STRAIGHT: "顺子", rules.TUBE: "三连对", rules.PLATE: "钢板", rules.BOMB: "炸弹",
    rules.STRAIGHT_FLUSH: "同花顺", rules.FOUR_JOKERS: "四王",
}


@dataclass
class Fact:
    seat: Optional[str]          # who it is about; None = the table
    kind: str
    text: str
    sure: bool
    at: int                      # action index it came from (-1 = from my opening hand)
    key: str = ""                # facts with the same key replace each other

    def json(self) -> dict:
        return {"seat": self.seat, "kind": self.kind, "text": self.text, "sure": self.sure, "at": self.at}


@dataclass
class Profile:
    """What a seat has shown so far."""
    leads: list = field(default_factory=list)       # combo kinds it led, in order
    caps: dict = field(default_factory=dict)        # kind -> highest power it probably holds (exclusive)
    cap_text: dict = field(default_factory=dict)    # kind -> the play it passed on, e.g. "对9"
    gaps: list = field(default_factory=list)        # (low power, high power) single ranges it skipped
    no_bomb: set = field(default_factory=set)       # natural slots it split
    bombs: list = field(default_factory=list)       # (size, slot) bombs it played
    at_least: dict = field(default_factory=dict)    # slot -> minimum count (pigeonhole)
    wants: list = field(default_factory=list)       # combo kinds read from how it plays (not what it led)


@dataclass
class Turn:
    seat: Optional[str]                  # who acts next (None when unknown)
    lead: bool                           # True: the seat leads a new trick
    top_seat: Optional[str] = None
    top_cards: list = field(default_factory=list)
    top_combo: Optional[rules.Combo] = None
    passed: tuple = ()


def power_label(power: int, level: Optional[str]) -> str:
    for slot in (SLOT_BJ, SLOT_SJ):
        if slot_power(slot, level) == power:
            return slot_label(slot)
    if level and power == slot_power(NATURAL.index(level), level):
        return level
    for i in range(13):
        if slot_power(i, level) == power:
            return NATURAL[i]
    return "?"


def combo_text(combo: Optional[rules.Combo], level: Optional[str]) -> str:
    if combo is None:
        return "牌"
    k = combo.kind
    if k in (rules.SINGLE, rules.PAIR):
        return KIND_SHORT[k] + power_label(combo.power, level)
    if k in (rules.TRIPLE, rules.FULL_HOUSE):
        return "三张" + power_label(combo.power, level) + ("带二" if k == rules.FULL_HOUSE else "")
    if k == rules.BOMB:
        return f"{combo.size}张{power_label(combo.power, level)}的炸弹"
    if k in (rules.STRAIGHT, rules.TUBE, rules.PLATE, rules.STRAIGHT_FLUSH):
        start = "A" if combo.power == -1 else NATURAL[combo.power]
        return f"{start}起{KIND_SHORT[k]}"
    return KIND_SHORT.get(k, "牌")


def rank_range(lo: int, hi: int, level: Optional[str], pool: np.ndarray) -> list[str]:
    """Labels of ranks with power strictly between lo and hi that are still unseen."""
    out = []
    for slot in range(13):
        p = slot_power(slot, level)
        if lo < p < hi and pool[slot] > 0:
            out.append((p, NATURAL[slot]))
    return [r for _, r in sorted(out)]


def _span(labels: list[str]) -> str:
    if not labels:
        return ""
    if len(labels) <= 2:
        return "、".join(labels)
    return f"{labels[0]}~{labels[-1]}"


def _main_slot(combo: rules.Combo, cards: list[Card], level) -> Optional[int]:
    if combo.rank is None:
        return None
    for c in cards:
        if c.rank == combo.rank and not c.is_wild(level):
            return c.slot(level)
    return None


# --------------------------------------------------------------------------- the walk


@dataclass
class Reading:
    facts: list
    profiles: dict
    turn: Turn
    pool: np.ndarray
    watch: dict                  # slot -> "empty" | "single"


def read_table(level: Optional[str], init_hand: list[Card], actions: list, partial: bool,
               partner_known: Optional[list[Card]] = None) -> Reading:
    facts: list[Fact] = []
    profiles = {s: Profile() for s in SEAT_ORDER}
    keyed: dict[str, int] = {}

    def add(f: Fact) -> None:
        if f.key and f.key in keyed:
            facts[keyed[f.key]] = f
            return
        if f.key:
            keyed[f.key] = len(facts)
        facts.append(f)

    # Unseen pool from my point of view, kept current as plays happen.
    mine0 = slot_counts(init_hand, level)
    pool = np.array([slot_total(s, level) - mine0[s] for s in range(N_SLOTS)], int)

    # Opening watch list: ranks I have none / one of.
    watch: dict[int, str] = {}
    if init_hand:
        empty = [NATURAL[i] for i in range(13) if mine0[i] == 0 and not (level and NATURAL[i] == level)]
        single = [NATURAL[i] for i in range(13) if mine0[i] == 1 and not (level and NATURAL[i] == level)]
        for i in range(13):
            if level and NATURAL[i] == level:
                continue
            if mine0[i] == 0:
                watch[i] = "empty"
            elif mine0[i] == 1:
                watch[i] = "single"
        parts = []
        if empty:
            parts.append("没有 " + "、".join(empty))
        if single:
            parts.append("单张 " + "、".join(single))
        if parts:
            add(Fact(None, "watch", "开局盯牌：" + "；".join(parts) + "。对手的炸弹多半出在这几个点数", True, -1))

    remaining = {s: HAND_SIZE for s in SEAT_ORDER}
    remaining["self"] = len(init_hand)
    finished: list[str] = []
    played_ranks: dict[str, dict[int, int]] = {s: defaultdict(int) for s in SEAT_ORDER}  # separate plays per slot

    top: Optional[tuple] = None        # (seat, combo, cards, idx)
    trick_lead: Optional[tuple] = None  # (seat, combo) that opened the current trick
    passed: set = set()
    next_seat: Optional[str] = None
    gone_announced: set = set()

    def active(s: str) -> bool:
        return s not in finished

    def next_active(after: str) -> Optional[str]:
        i = SEAT_ORDER.index(after)
        for k in range(1, 5):
            s = SEAT_ORDER[(i + k) % 4]
            if active(s):
                return s
        return None

    for idx, a in enumerate(actions):
        seat = a.seat
        prof = profiles[seat]
        if a.kind == "play":
            combo = rules.classify(a.cards, level)
            before = pool.copy()
            if seat != "self":
                for c in a.cards:
                    pool[c.slot(level)] -= 1
            facing = top if (top is not None and top[0] != seat) else None
            if top is None or top[0] == seat:
                # A lead.
                trick_lead = (seat, combo)
                if combo is not None:
                    prof.leads.append(combo.kind)
                    if len(prof.leads) == 1 and seat != "self":
                        want = "想走" if seat != "top" else "有机会送"
                        tail = "给他" if seat == "top" else ""
                        add(Fact(seat, "lead", f"{SEAT_NAME[seat]}首发{combo_text(combo, level)} → {want}{KIND_WORD[combo.kind]}{tail}",
                                 False, idx))
                    if (seat in ("left", "right") and len(prof.leads) >= 3 and rules.SINGLE not in prof.leads
                            and not any(f.key == f"nosingle-{seat}" for f in facts)):
                        add(Fact(seat, "nosingle", f"{SEAT_NAME[seat]}领出 {len(prof.leads)} 次都没出过单张 → 手里多半压着单张，走不快",
                                 False, idx, key=f"nosingle-{seat}"))
            if combo is not None and seat != "self":
                _after_play(add, prof, seat, combo, a.cards, facing, before, level, idx, played_ranks)
            top = (seat, combo, a.cards, idx)
            passed = set()
            if not partial:
                remaining[seat] -= len(a.cards)
            elif seat == "self":
                remaining[seat] -= len(a.cards)
            if remaining[seat] <= 0 and seat not in finished and (not partial or seat == "self"):
                finished.append(seat)
            # Things that are now gone.
            for slot in range(N_SLOTS):
                if pool[slot] == 0 and before[slot] > 0 and slot not in gone_announced:
                    gone_announced.add(slot)
                    add(Fact(None, "gone", _gone_text(slot, pool, level), True, idx))
        else:
            passed.add(seat)
            if top is not None and seat != "self" and PARTNER[seat] != top[0] and top[1] is not None and active(seat):
                _after_pass(add, prof, seat, top[1], pool, level, idx)
                _small_straight_stuck(add, prof, seat, trick_lead, top, level, idx)
        # Has the trick ended?
        if top is not None:
            others = [s for s in SEAT_ORDER if s != top[0] and active(s)]
            if others and all(s in passed for s in others):
                _trick_won(add, profiles, top, passed, pool, level, partner_known, finished)
                owner = top[0]
                if active(owner):
                    next_seat = owner
                elif active(PARTNER[owner]):
                    next_seat = PARTNER[owner]          # 接风
                else:
                    next_seat = next_active(owner)
                top = None
                passed = set()
                continue
            if not others:
                top = None
        next_seat = next_active(seat)

    if not actions:
        next_seat = None
    turn = Turn(next_seat, top is None)
    if top is not None:
        turn.top_seat, turn.top_combo, turn.top_cards = top[0], top[1], top[2]
        turn.passed = tuple(sorted(passed))
    return Reading(facts, profiles, turn, pool, watch)


# --------------------------------------------------------------------------- the individual readings


def _gone_text(slot: int, pool: np.ndarray, level) -> str:
    if slot == SLOT_BJ:
        return "大王出完了" + ("，外面的小王就是最大单张" if pool[SLOT_SJ] else "，四张王都没了")
    if slot == SLOT_SJ:
        return "小王出完了" + ("" if pool[SLOT_BJ] else "，四张王都没了")
    if slot == SLOT_WILD:
        return "两张红配（逢人配）都出完了"
    label = NATURAL[slot]
    if level and label == level:
        return f"级牌 {label} 出完了（红配除外）"
    return f"断 {label}：外面没有 {label} 了"


def _after_play(add, prof: Profile, seat: str, combo: rules.Combo, cards: list[Card], facing,
                before: np.ndarray, level, idx: int, played_ranks) -> None:
    name = SEAT_NAME[seat]
    # 越级: a big card (A and up) spent on a small single, skipping several live ranks.
    if facing is not None and facing[1] is not None and combo.kind == rules.SINGLE and facing[1].kind == rules.SINGLE \
            and PARTNER[seat] != facing[0] and combo.power >= slot_power(12, level):
        skipped = rank_range(facing[1].power, combo.power, level, before)
        if len(skipped) >= 3:
            prof.gaps.append((facing[1].power, combo.power))
            add(Fact(seat, "gap", f"{name}用{power_label(combo.power, level)}压单{power_label(facing[1].power, level)}"
                                  f" → {_span(skipped)} 大概率没有单张", False, idx))
    # A bigger play of a kind it once passed: the cap was wrong.
    cap = prof.caps.get(combo.kind)
    if cap is not None and combo.power > cap:
        del prof.caps[combo.kind]
        prof.cap_text.pop(combo.kind, None)
    # 拆牌: the same rank in separate non-bomb plays.
    if not combo.is_bomb:
        seen = set()
        for c in cards:
            if c.is_wild(level) or c.is_joker:
                continue
            slot = c.slot(level)
            if slot in seen:
                continue
            seen.add(slot)
            played_ranks[seat][slot] += 1
            if played_ranks[seat][slot] == 2 and slot not in prof.no_bomb:
                prof.no_bomb.add(slot)
                add(Fact(seat, "split", f"{name}分两次出过 {NATURAL[slot]} → {NATURAL[slot]} 在他手里成不了炸弹",
                         False, idx, key=f"split-{seat}-{slot}"))
    # 炸过: what bombs could still be left.
    if combo.kind == rules.BOMB:
        slot = _main_slot(combo, cards, level)
        if slot is not None:
            prof.bombs.append((combo.size, slot))
            prof.no_bomb.add(slot)
            if facing is not None:
                lab = NATURAL[slot]
                if combo.size == 4:
                    tail = f"如果还有炸弹，多半是比 {lab} 大的四炸或五张以上"
                else:
                    tail = "如果还有炸弹，多半比这个更大"
                add(Fact(seat, "bomb", f"{name}用{combo.size}张{lab}的炸弹 → {tail}", False, idx))


def _after_pass(add, prof: Profile, seat: str, facing: rules.Combo, pool: np.ndarray, level, idx: int) -> None:
    name = SEAT_NAME[seat]
    if facing.is_bomb:
        return
    kind = facing.kind
    if kind not in (rules.SINGLE, rules.PAIR, rules.TRIPLE):
        return
    old = prof.caps.get(kind)
    if old is not None and old <= facing.power:
        return
    prof.caps[kind] = facing.power
    prof.cap_text[kind] = combo_text(facing, level)
    if kind == rules.SINGLE and facing.power == slot_power(SLOT_SJ, level):
        if pool[SLOT_BJ] > 0:
            add(Fact(seat, "cap", f"{name}没压小王 → 大概率没有大王", False, idx, key=f"cap-{seat}-{kind}"))
        return
    if kind == rules.SINGLE and facing.power < _single_cap_from(level):
        return            # passing a small single says little
    above = [lab for lab in _labels_above(facing.power, kind, pool, level)]
    if not above:
        return
    what = {rules.SINGLE: "单张", rules.PAIR: "对子", rules.TRIPLE: "三张"}[kind]
    add(Fact(seat, "cap", f"{name}没压{combo_text(facing, level)} → {what}大概率不超过 {power_label(facing.power, level)}",
             False, idx, key=f"cap-{seat}-{kind}"))


SMALL_STRAIGHT_TOP = NATURAL.index("9")     # a straight up to 9 is a small one


def _small_straight_stuck(add, prof: Profile, seat: str, trick_lead, top, level, idx: int) -> None:
    """Led a small straight, an opponent went over it, and the seat cannot come back: it
    was unloading low cards and most likely wants full houses (三带二)."""
    if trick_lead is None or trick_lead[0] != seat or trick_lead[1] is None:
        return
    lead = trick_lead[1]
    if lead.kind != rules.STRAIGHT or lead.power + 4 > SMALL_STRAIGHT_TOP:
        return
    if top[1].kind != rules.STRAIGHT or top[0] in (seat, PARTNER[seat]):
        return
    if rules.FULL_HOUSE in prof.wants:
        return
    prof.wants.append(rules.FULL_HOUSE)
    add(Fact(seat, "want", f"{SEAT_NAME[seat]}出小顺子{combo_text(lead, level)}，被{SEAT_NAME[top[0]]}压了接不回"
                           f" → 可能要三带二", False, idx, key=f"want-fh-{seat}"))


def _labels_above(power: int, kind: str, pool: np.ndarray, level) -> list[str]:
    need = {rules.SINGLE: 1, rules.PAIR: 2, rules.TRIPLE: 3}[kind]
    wild = int(pool[SLOT_WILD])
    out = []
    for slot in range(N_SLOTS):
        if slot == SLOT_WILD:
            continue
        p = slot_power(slot, level)
        if p <= power:
            continue
        c = int(pool[slot])
        if slot in (SLOT_SJ, SLOT_BJ):
            ok = c >= need and need <= 2
        else:
            ok = c >= 1 and c + wild >= need
        if ok:
            out.append(slot_label(slot))
    return out


def _trick_won(add, profiles, top, passed, pool: np.ndarray, level, partner_known, finished) -> None:
    """Partner's pair stood with both opponents passing: count what must be his."""
    owner, combo, cards, idx = top
    if owner != "top" or combo is None or combo.kind != rules.PAIR or partner_known is not None:
        return
    opps = [s for s in ("left", "right") if s not in finished and s in passed]
    if not opps or int(pool[SLOT_WILD]) > 0:
        return
    prof = profiles["top"]
    for slot in range(13):
        if slot_power(slot, level) <= combo.power:
            continue
        c = int(pool[slot])
        if c > 3:            # an opponent could be holding four of them as a bomb
            continue
        least = c - len(opps)
        if least >= 1 and prof.at_least.get(slot, 0) < least:
            prof.at_least[slot] = least
            lab = NATURAL[slot]
            add(Fact("top", "holds",
                     f"对家的{combo_text(combo, level)}没人压，外面还有 {c} 张 {lab} → 对家至少有 {least} 张 {lab}"
                     f"（否则对手里必有一对 {lab}）", False, idx, key=f"holds-{slot}"))


# --------------------------------------------------------------------------- "played it, so no more of it"
#
# Which plays say a seat has no more of a rank (checked on logged deals: how often
# the seat later played that rank again as a single / pair / triple):
#   single it led with                 0 / 32   -- "领牌第一张出的单张": surest of all
#   single 9 or lower, to beat a card  3 / 23
#   single 10-K, to beat a card       12 / 45   -- still counted: "大于等于A的牌不按出单张就断牌来算"
#   pair, triple, full house (both ranks), plate   7 / 64
#   single A or bigger, to beat a card  says nothing: big cards are split off pairs and triples
#   straight, tube                     no use   -- a run takes one card, the rest can be anywhere
# Copies that come back later mostly come back inside a straight.

STRONG, SURE = 1.0, 1.5     # SURE: weighed half again (inference raises the likelihood to this power)


def kept_strength(combo: Optional[rules.Combo], cards: list[Card], slot: int, lead: bool, level: Optional[str]) -> float:
    """How strongly playing `cards` says the seat holds no more of `slot` (0 = says nothing)."""
    if combo is None:
        return 0.0
    k = combo.kind
    if k == rules.SINGLE:
        if lead:
            return SURE
        if slot_power(slot, level) >= slot_power(NATURAL.index("A"), level):
            return 0.0      # A, level card, jokers: very likely split off a pair or triple to beat someone
        return STRONG
    if k in (rules.PAIR, rules.TRIPLE, rules.FULL_HOUSE, rules.PLATE):
        return STRONG       # a full house says it for the pair it carries too
    return 0.0          # straights, straight flushes, tubes; bombs are handled on their own


def lead_flags(actions: list) -> list[bool]:
    """For each action: is it a play that starts a trick (everyone else passed, or the very first play)?"""
    out, last_play, passes = [], None, 0
    for a in actions:
        if a.kind == "play":
            out.append(last_play is None or last_play == a.seat or passes >= 3)
            last_play, passes = a.seat, 0
        else:
            out.append(False)
            passes += 1
    return out


# --------------------------------------------------------------------------- who holds what
#
# The lessons count every rank the same way. A rank that is played leaves its
# other copies to the seats that did not just play it:
#   对家上对J → 两个对手占了五张J                     (2319)
#   下家上一张K → 对家跟上家占了四张K                 (2282)
#   上家打对三，对家打34567 → 下家有单三              (2297)
#   上家10JQKA，对家五张K → 下家有单K                 (2284)
# and a seat that could not (or would not) beat a card has none above it:
#   一张10没人要 → 小王在对家                         (2321, 10 is the level)
#   他如果有二，他会打我刚才那张K → 最后一张二不在下家 (2297)
#   上家直接上大王，下家也没有 → 两个小王在对家       (2330)
# Hard bounds are pure counting; the rest is "nobody holds back for no reason",
# which the lessons themselves hedge ("有可能", "应该"). holdings.py weighs it.

HOLD_LABEL = {SLOT_BJ: "大王", SLOT_SJ: "小王", SLOT_WILD: "配"}
PAIR_NAME = {("right", "left"): "两个对手", ("right", "top"): "对家和下家", ("top", "left"): "对家和上家"}


def hold_label(slot: int) -> str:
    return HOLD_LABEL.get(slot) or NATURAL[slot]


def _ranges(total: int, bounds: dict) -> Optional[dict]:
    """Tightest (min, max) per seat when the seats' counts lie in their bounds and sum to total."""
    lo_sum = sum(lo for lo, _ in bounds.values())
    hi_sum = sum(hi for _, hi in bounds.values())
    if lo_sum > total or hi_sum < total:
        return None
    return {s: (max(lo, total - (hi_sum - hi)), min(hi, total - (lo_sum - lo))) for s, (lo, hi) in bounds.items()}


def _statements(r: dict) -> tuple[dict, Optional[tuple]]:
    per = {}
    for s, (lo, hi) in r.items():
        if hi == 0:
            per[s] = ("none", 0)
        elif lo == hi:
            per[s] = ("exact", lo)
        elif lo > 0:
            per[s] = ("atleast", lo)
    holders = tuple(s for s in SEAT_ORDER if s in r and r[s][1] > 0)
    pair = holders if len(holders) == 2 and not any(per.get(s, ("",))[0] == "exact" for s in holders) else None
    return per, pair


@dataclass
class SlotHold:
    total: int
    per: dict                    # seat -> (kind, n) with the soft reading
    pair: Optional[tuple]
    sure_per: dict               # the same, from counting alone
    sure_pair: Optional[tuple]
    whys: dict                   # seat -> why its bound is what it is

    def key(self) -> tuple:
        """What a narrator would say about this rank (None-ish when nothing is known)."""
        exact = tuple(sorted((s, n) for s, (k, n) in self.per.items() if k == "exact" and n > 0))
        return (exact, self.pair if not exact else None)


class Holdings:
    """Follows the plays and answers 'who holds how many of this rank'."""

    def __init__(self, level: Optional[str]) -> None:
        self.level = level
        self.last: dict[str, dict[int, str]] = {s: {} for s in SEAT_ORDER}

    def saw_play(self, seat: str, combo: Optional[rules.Combo], cards: list[Card], lead: bool = False) -> None:
        if combo is None:
            return
        text = combo_text(combo, self.level)
        if combo.kind == rules.SINGLE:
            text = ("领出" if lead else "") + text
        if combo.kind == rules.FULL_HOUSE:
            kick = [c.rank for c in cards if c.rank != combo.rank and not c.is_wild(self.level)]
            if kick:
                text = f"三张{power_label(combo.power, self.level)}带对{kick[0]}"
        for slot in {c.slot(self.level) for c in cards if not c.is_wild(self.level)}:
            if combo.is_bomb or kept_strength(combo, cards, slot, lead, self.level) >= STRONG:
                self.last[seat][slot] = text
            else:
                self.last[seat].pop(slot, None)     # says nothing (a run, a big single), or showed more

    def soft(self, seat: str, slot: int, prof: Profile) -> tuple[int, str]:
        name, level = SEAT_NAME[seat], self.level
        if slot in self.last[seat]:
            return 0, f"{name}出过{self.last[seat][slot]}"
        p = slot_power(slot, level)
        hi, why = HAND_SIZE, ""
        for kind, keep in ((rules.SINGLE, 0), (rules.PAIR, 1), (rules.TRIPLE, 2)):
            cap = prof.caps.get(kind)
            if cap is None or p <= cap or keep >= hi:
                continue
            if kind == rules.SINGLE and cap < _single_cap_from(level):
                continue                            # passing a small single says little
            if slot == SLOT_WILD and kind != rules.SINGLE:
                continue
            hi, why = keep, f"{name}没压{prof.cap_text.get(kind, KIND_SHORT[kind])}"
        return hi, why

    def slot(self, slot: int, total: int, seats: list, remaining: dict, profiles: dict) -> Optional[SlotHold]:
        if total <= 0 or not seats:
            return None
        hard, loose, whys = {}, {}, {}
        for s in seats:
            r = remaining.get(s)
            hard[s] = (0, total if r is None else min(total, r))
            hi, why = self.soft(s, slot, profiles[s])
            least = profiles[s].at_least.get(slot, 0)
            loose[s] = (min(max(hard[s][0], least), hard[s][1]), min(hard[s][1], hi))
            whys[s] = why or (f"{SEAT_NAME[s]}至少有 {least} 张" if least else "")
        hr = _ranges(total, hard)
        if hr is None:
            return None
        lr = _ranges(total, loose) or hr            # the soft reading contradicts itself: someone held back
        per, pair = _statements(lr)
        sper, spair = _statements(hr)
        return SlotHold(total, per, pair, sper, spair, whys)


def _single_cap_from(level: Optional[str]) -> int:
    """Passing on a single this big or bigger says the passer has nothing above it."""
    return slot_power(11, level)                    # K, as in 2297


def seats_in_play(remaining: dict, finished, partner_known=None) -> list:
    return [s for s in ("right", "top", "left")
            if s not in finished and remaining.get(s) != 0 and not (s == "top" and partner_known is not None)]
