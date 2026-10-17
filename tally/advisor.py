"""下一手怎么出 — the advice box.

Built on three things:

* the plan (planner.py): every candidate play is judged by how much it costs
  the rest of the hand (Δ = plan cost after − plan cost before). Shedding a
  small hand of the plan is −2, spending a control −1, breaking structure is
  worse, spending a bomb is positive;
* the table reading (deduce.py): whose turn, what is on the table, what each
  seat wants to run;
* the Monte-Carlo deals (inference.py): how likely each opponent can beat a
  candidate, naturally or with a bomb.

The rules on top of that are the ones the lessons repeat:
  不压对家; 一级压一级 (unless the cards in between are all gone); 炸弹留给危险
  的时候或能一路走完的时候; 对手报牌时别送他能接的牌型 (剩 6、7 张防 5+1+1);
  对家快走完时送他小牌; 手里只差一手时先出压不住的，最后出那一手。
"""
from __future__ import annotations

from typing import Optional

import numpy as np

from . import rules
from .cards import N_SLOTS, NATURAL, SLOT_BJ, SLOT_SJ, SLOT_WILD, Card, slot_power
from .deduce import KIND_WORD, PARTNER, SEAT_NAME, Reading, combo_text, power_label
from .inference import Inference
from .planner import Atom, Planner, assign_cards, best_plan, make_set, plan_summary, seq, slot_vector, straight_flushes

DANGER = 6          # an opponent this close to going out must be stopped
WATCH_511 = 7       # 5+1+1: a bomb and two singles


def card_json(c: Card, level: Optional[str]) -> dict:
    return {"r": c.rank, "s": c.suit, "w": c.is_wild(level)}


# --------------------------------------------------------------------------- candidates that beat a play


def _runs(kind: str, width: int, each: int, counts, wild: int, above: int) -> list[Atom]:
    out = []
    last = 13 - width
    for s in range(above + 1, last + 1):
        need, w = {}, 0
        for r in seq(s, width):
            have = min(each, int(counts[r]))
            if have:
                need[r] = need.get(r, 0) + have
            w += each - have
        if w <= wild and len(need) > 0:
            if w:
                need[SLOT_WILD] = w
            out.append(Atom(kind, s, width * each, need))
    return out


def beaters(hand: list[Card], top: rules.Combo, level: Optional[str]) -> list[Atom]:
    """Every distinct way my hand can beat `top`."""
    counts = slot_vector(hand, level)
    wild = int(counts[SLOT_WILD])
    out: list[Atom] = []
    k = top.kind
    if not top.is_bomb:
        if k == rules.SINGLE:
            for slot in range(N_SLOTS):
                if counts[slot] and slot_power(slot, level) > top.power:
                    out.append(make_set(slot, 1, 0, level) if slot != SLOT_WILD else
                               Atom(rules.SINGLE, slot_power(slot, level), 1, {SLOT_WILD: 1}, level))
        elif k in (rules.PAIR, rules.TRIPLE):
            n = 2 if k == rules.PAIR else 3
            for slot in range(13):
                c = int(counts[slot])
                if not c or slot_power(slot, level) <= top.power:
                    continue
                if c >= n:
                    out.append(make_set(slot, n, 0, level))
                elif c + wild >= n:
                    out.append(make_set(slot, c, n - c, level))
            if k == rules.PAIR:
                for slot in (SLOT_SJ, SLOT_BJ):
                    if counts[slot] == 2 and slot_power(slot, level) > top.power:
                        out.append(make_set(slot, 2, 0, level))
                if wild == 2 and slot_power(SLOT_WILD, level) > top.power:
                    out.append(Atom(rules.PAIR, slot_power(SLOT_WILD, level), 2, {SLOT_WILD: 2}, level))
        elif k == rules.FULL_HOUSE:
            for t in range(13):
                c = int(counts[t])
                if not c or slot_power(t, level) <= top.power:
                    continue
                tw = max(0, 3 - c)
                if tw > wild:
                    continue
                for p in range(13):
                    if p == t or not counts[p]:
                        continue
                    pc = int(counts[p])
                    pw = max(0, 2 - pc)
                    if tw + pw > wild:
                        continue
                    need = {t: min(3, c), p: min(2, pc)}
                    if tw + pw:
                        need[SLOT_WILD] = tw + pw
                    out.append(Atom(rules.FULL_HOUSE, slot_power(t, level), 5, need, NATURAL[t]))
        elif k == rules.STRAIGHT:
            out += _runs(rules.STRAIGHT, 5, 1, counts, wild, top.power)
        elif k == rules.TUBE:
            out += _runs(rules.TUBE, 3, 2, counts, wild, top.power)
        elif k == rules.PLATE:
            out += _runs(rules.PLATE, 2, 3, counts, wild, top.power)
    # Bombs.
    for slot in range(13):
        c = int(counts[slot])
        if c == 0 or c + wild < 4:
            continue
        for size in range(4, c + wild + 1):
            nat = min(c, size)
            a = make_set(slot, nat, size - nat, level)
            if size - nat and nat < c:
                continue
            if a.combo.beats(top):
                out.append(a)
    for sf in straight_flushes(hand, level):
        combo = rules.classify(sf, level)
        if combo and combo.kind == rules.STRAIGHT_FLUSH and combo.beats(top):
            out.append(Atom(rules.STRAIGHT_FLUSH, combo.power, 5, {}, cards=list(sf)))
    if counts[SLOT_SJ] == 2 and counts[SLOT_BJ] == 2:
        out.append(Atom(rules.FOUR_JOKERS, 0, 4, {SLOT_SJ: 2, SLOT_BJ: 2}))
    return out


def _need_vector(a: Atom, level) -> np.ndarray:
    v = np.zeros(N_SLOTS, int)
    if a.cards and not a.need:
        for c in a.cards:
            v[c.slot(level)] += 1
        return v
    for slot, n in a.need.items():
        v[slot] += n
    return v


# --------------------------------------------------------------------------- the advisor


class Advisor:
    def __init__(self, level: Optional[str], hand: list[Card], pool: np.ndarray, reading: Reading,
                 remaining: dict, finish: dict, inf: Optional[Inference]) -> None:
        self.level = level
        self.hand = hand
        self.pool = pool
        self.reading = reading
        self.remaining = remaining
        self.finish = finish
        self.inf = inf
        self.planner = Planner(level, pool)
        self.counts = slot_vector(hand, level)
        self.base_cost, self.atoms = best_plan(hand, level, pool, self.planner)
        # Cards the plan uses in straight flushes: other plays take them only when they must.
        self.protected = [c for a in self.atoms if a.kind == rules.STRAIGHT_FLUSH for c in a.cards]
        self._after: dict = {}

    # -- helpers ------------------------------------------------------------------

    def opp_active(self) -> list[str]:
        return [s for s in ("right", "left") if not self.finish.get(s) and (self.remaining.get(s) or 0) != 0]

    def partner_active(self) -> bool:
        return not self.finish.get("top") and (self.remaining.get("top") or 0) != 0

    def rem(self, seat: str) -> Optional[int]:
        return self.remaining.get(seat)

    def _rest(self, a: Atom) -> tuple[float, list[Atom]]:
        """Best plan for what is left after playing `a` (straight flushes included)."""
        key = id(a)
        if key not in self._after:
            rest = list(self.hand)
            for c in self.cards_of(a):
                rest.remove(c)
            self._after[key] = best_plan(rest, self.level, self.pool, self.planner)
        return self._after[key]

    def delta(self, a: Atom) -> float:
        """Plan cost after playing `a`, minus the plan cost now."""
        if (self.counts - _need_vector(a, self.level) < 0).any():
            return 99.0
        return self._rest(a)[0] - self.base_cost

    def plan_after(self, a: Atom) -> dict:
        return plan_summary(self._rest(a)[1])

    def risk(self, combo: rules.Combo) -> list[dict]:
        out = []
        if self.inf is None:
            return out
        for s in self.opp_active():
            nat, bomb = self.inf.p_beat(s, combo, self.level)
            out.append({"seat": s, "name": SEAT_NAME[s], "natural": round(nat, 3), "bomb": round(bomb, 3)})
        return out

    def p_bomb(self, seat: str) -> float:
        if self.inf is None or seat not in self.inf.seats:
            return 0.0
        return float(self.inf.seats[seat].p_any_bomb)

    def label(self, a: Atom) -> str:
        return combo_text(a.combo, self.level)

    def cards_of(self, a: Atom) -> list[Card]:
        """Real cards for a candidate, keeping straight-flush cards out when another copy will do."""
        if a.cards:
            return a.cards
        pool = sorted(self.hand, key=lambda c: c in self.protected)
        picked = []
        for slot, n in a.need.items():
            for _ in range(n):
                c = next((c for c in pool if c.slot(self.level) == slot), None)
                if c is not None:
                    pool.remove(c)
                    picked.append(c)
        a.cards = picked
        return a.cards

    def play_json(self, a: Optional[Atom]) -> Optional[dict]:
        if a is None:
            return None
        cards = self.cards_of(a)
        from .engine import play_order
        cards = play_order(cards, a.combo, self.level)
        return {"cards": [card_json(c, self.level) for c in cards], "label": a.combo.label, "text": self.label(a)}

    def plan_json(self) -> dict:
        atoms = sorted(self.atoms, key=lambda a: (a.is_bomb, a.control, a.combo.bomb_tier, a.power))
        out = plan_summary(self.atoms)
        from .engine import play_order
        out["atoms"] = [{
            "cards": [card_json(c, self.level) for c in play_order(a.cards, a.combo, self.level)],
            "label": a.combo.label,
            "control": a.control,
            "bomb": a.is_bomb,
        } for a in atoms]
        return out

    # -- entry point ------------------------------------------------------------------

    def advise(self) -> dict:
        turn = self.reading.turn
        out = {"mode": "wait", "headline": "", "play": None, "pass": False, "reasons": [], "alt": None,
               "risk": [], "plan": self.plan_json() if self.hand else None}
        if not self.hand:
            out["mode"] = "done"
            out["headline"] = "你已出完" if self.finish.get("self") else "还没看到你的手牌"
            return out
        if turn.seat is None:
            out.update(self._lead(preview=True))
            out["headline"] = "开局 · 如果你先出"
            return out
        if turn.seat != "self":
            out["mode"] = "wait"
            out["headline"] = f"等待{SEAT_NAME[turn.seat]}出牌"
            if turn.top_combo is not None:
                out["headline"] += f" · 桌上是{SEAT_NAME[turn.top_seat]}的{combo_text(turn.top_combo, self.level)}"
            return out
        if turn.lead:
            out.update(self._lead())
        else:
            out.update(self._follow(turn))
        return out

    # -- leading --------------------------------------------------------------------------

    def _lead(self, preview: bool = False) -> dict:
        atoms = list(self.atoms)
        res = {"mode": "lead", "headline": "轮到你领出"}
        if len(atoms) == 1:
            a = atoms[0]
            return {**res, "play": self.play_json(a), "risk": self.risk(a.combo),
                    "reasons": [{"t": "一手就能出完", "lv": "good"}]}

        losers = [a for a in atoms if not a.control]
        controls = [a for a in atoms if a.control]

        # 只差一手：先出压不住的，最后出那一手。
        if len(losers) <= 1:
            natural = sorted([a for a in controls if not a.is_bomb], key=lambda a: (-a.size, a.power))
            first = natural[0] if natural else (losers[0] if losers and not controls else sorted(controls, key=lambda a: (a.combo.bomb_tier, a.power))[0])
            reasons = [{"t": f"手里还剩 {len(atoms)} 手，其中 {len(controls)} 手外面压不住：先出压不住的，保住牌权", "lv": "good"}]
            if losers:
                reasons.append({"t": f"最后再出{self.label(losers[0])}", "lv": "info"})
            bombs_out = max((self.p_bomb(s) for s in self.opp_active()), default=0.0)
            if bombs_out >= 0.3:
                reasons.append({"t": f"对手还可能有炸弹（{bombs_out:.0%}），被炸后再看", "lv": "warn"})
            return {**res, "play": self.play_json(first), "risk": self.risk(first.combo), "reasons": reasons}

        scored = []
        for a in losers:
            s, why = self._lead_score(a)
            scored.append((s, a, why))
        scored.sort(key=lambda x: -x[0])
        best_s, best, why = scored[0]
        reasons = why or [{"t": f"按组牌，{self.label(best)}是小牌，有牌权时先出掉", "lv": "info"}]
        summ = plan_summary(atoms)
        reasons.append({"t": f"组牌：{summ['hands']} 手，其中 {summ['controls']} 手能控（含 {summ['bombs']} 个炸弹）", "lv": "info"})
        alt = None
        for s, a, w in scored[1:]:
            if a.kind != best.kind or len(scored) <= 2:
                alt = {**self.play_json(a), "why": (w[0]["t"] if w else "也可以")}
                break
        return {**res, "play": self.play_json(best), "risk": self.risk(best.combo), "reasons": reasons, "alt": alt}

    def _lead_score(self, a: Atom) -> tuple[float, list[dict]]:
        why: list[dict] = []
        profiles = self.reading.profiles
        score = 0.3 * a.size - (a.power + 2) / 16.0
        # Partner close to going out: send him small cards.
        if self.partner_active():
            pr = self.rem("top")
            partner_leads = profiles["top"].leads + profiles["top"].wants
            if pr is not None and pr <= 4:
                fits = (pr == 1 and a.kind == rules.SINGLE) or (pr == 2 and a.kind == rules.PAIR) or \
                       (pr == 3 and a.kind == rules.TRIPLE) or (a.kind in partner_leads and a.size <= pr)
                if fits:
                    score += 3.0 - a.power / 16.0
                    why.append({"t": f"对家只剩 {pr} 张：送小{KIND_WORD[a.kind]}让他走，争取双上", "lv": "good"})
            elif a.kind in partner_leads:
                score += 0.8
                why.append({"t": f"对家主动出过{KIND_WORD[a.kind]}，顺着他的牌型送", "lv": "info"})
        for s in self.opp_active():
            r = self.rem(s)
            opp_leads = profiles[s].leads[:2] + profiles[s].wants
            if a.kind in opp_leads and (r is None or r > DANGER):
                score -= 0.5
                if not any(w["t"].startswith(SEAT_NAME[s] + "想走") for w in why):
                    why.append({"t": f"{SEAT_NAME[s]}想走{KIND_WORD[a.kind]}，这手可能顺了他", "lv": "warn"})
            if r is None:
                continue
            if r <= DANGER and self.inf is not None:
                nat, bomb = self.inf.p_beat(s, a.combo, self.level)
                score -= 4.0 * nat
                if nat >= 0.3:
                    why.append({"t": f"{SEAT_NAME[s]}剩 {r} 张，压住这手的概率 {nat:.0%}", "lv": "danger"})
                if r <= 2 and a.size <= r and a.kind in (rules.SINGLE, rules.PAIR):
                    score -= 2.0
            if 5 <= r <= WATCH_511 and a.kind == rules.SINGLE and self.p_bomb(s) >= 0.35:
                score -= 1.5
                why.append({"t": f"{SEAT_NAME[s]}剩 {r} 张、可能有炸弹：防 5+1+1，别送单张", "lv": "warn"})
        return score, why

    # -- following ----------------------------------------------------------------------------

    def _follow(self, turn) -> dict:
        lv = self.level
        top, owner = turn.top_combo, turn.top_seat
        res = {"mode": "follow", "headline": f"轮到你 · 跟{SEAT_NAME[owner]}的{combo_text(top, lv)}"}
        if top is None:
            return {**res, "pass": True, "reasons": [{"t": "没认出桌上的牌型", "lv": "warn"}]}
        cands = beaters(self.hand, top, lv)
        total = len(self.hand)
        finishing = [a for a in cands if a.size == total]
        if finishing:
            a = finishing[0]
            return {**res, "play": self.play_json(a), "reasons": [{"t": "压住就出完了", "lv": "good"}]}
        if not cands:
            return {**res, "pass": True, "reasons": [{"t": f"没有能压{combo_text(top, lv)}的牌", "lv": "info"}]}

        if owner == "top":
            return {**res, "pass": True, "reasons": [{"t": "对家的牌，不压", "lv": "info"}]}

        owner_rem = self.rem(owner)
        owner_done = bool(self.finish.get(owner)) or owner_rem == 0
        heir = PARTNER[owner]                     # who gets the lead (接风) if a finished seat's play stands
        heir_rem = self.rem(heir)
        if owner_done:
            danger = not self.finish.get(heir) and heir_rem is not None and heir_rem <= DANGER
        else:
            danger = owner_rem is not None and owner_rem <= DANGER
        threat = SEAT_NAME[heir] if owner_done else SEAT_NAME[owner]
        threat_rem = heir_rem if owner_done else owner_rem
        partner_after = owner == "left" and self.partner_active()    # order: 我 → 下家 → 对家 → 上家
        reasons_pre = []
        if owner_done:
            reasons_pre.append({"t": f"{SEAT_NAME[owner]}已出完：没人压的话{SEAT_NAME[heir]}接风出牌", "lv": "warn"})

        natural = [a for a in cands if not a.is_bomb]
        bombs = sorted([a for a in cands if a.is_bomb], key=lambda a: (a.combo.bomb_tier, a.power))
        for a in natural + bombs:
            a._delta = self.delta(a)
            a.control = self.planner.is_control(a)
        natural.sort(key=lambda a: (round(a._delta, 3), a.power))

        reasons: list[dict] = list(reasons_pre)
        pick: Optional[Atom] = None
        losers_now = sum(1 for a in self.atoms if not a.control)
        if natural:
            best = natural[0]
            smallest = min(natural, key=lambda a: a.power)
            skipped = self._between_top(top, best)
            overkill = (best.control and len(skipped) >= 2 and losers_now >= 2 and not danger
                        and top.kind in (rules.SINGLE, rules.PAIR, rules.TRIPLE))
            if overkill:
                reasons.append({"t": f"外面还有 {'、'.join(skipped[:3])} 能压{combo_text(top, lv)}，"
                                     f"用{self.label(best)}越级太亏，留着回手", "lv": "info"})
            elif best._delta <= -0.99 or danger:
                pick = best
                if danger and best._delta > -0.99:
                    reasons.append({"t": f"{threat}只剩 {threat_rem} 张，必须拦，拆牌也要压", "lv": "danger"})
                elif best is smallest:
                    reasons.append({"t": f"用{self.label(best)}压，一级压一级，不拆牌", "lv": "good"})
                else:
                    between = self._between(smallest, best)
                    if not between:
                        reasons.append({"t": f"{self.label(best)}和{self.label(smallest)}一样大（中间的牌都出完了），用它不亏，还不拆牌", "lv": "good"})
                    else:
                        reasons.append({"t": f"用{self.label(best)}压，不拆组好的牌（{self.label(smallest)}拆了更亏）", "lv": "info"})
                if best.control and not danger:
                    after = self.plan_after(best)
                    reasons.append({"t": f"这手外面压不住，拿到牌权后剩 {after['hands']} 手", "lv": "info"})
        if pick is None and bombs:
            bomb = bombs[0]
            after = self.plan_after(bomb)
            can_run = after["hands"] - after["controls"] <= 1
            pr = self.rem("top")
            feed = self.partner_active() and pr is not None and pr <= 2
            # A finished seat's play standing hands the lead to its partner.
            deny = owner_done and heir in ("left", "right") and not self.finish.get(heir)                 and heir_rem is not None and heir_rem <= 10
            if danger or can_run or feed or deny:
                pick = bomb
                if danger:
                    reasons.append({"t": f"{threat}只剩 {threat_rem} 张，用最小的炸弹拦住", "lv": "danger"})
                elif can_run:
                    reasons.append({"t": f"炸掉后剩 {after['hands']} 手，最多一手外面压得住，可以一路走完", "lv": "good"})
                elif deny:
                    reasons.append({"t": f"{SEAT_NAME[heir]}剩 {heir_rem} 张，不能让他接风拿牌权", "lv": "warn"})
                else:
                    reasons.append({"t": f"对家只剩 {pr} 张：炸下来拿牌权送他走", "lv": "good"})
        if pick is None:
            res["pass"] = True
            if natural and not any("越级" in r["t"] for r in reasons):
                reasons.append({"t": f"能压的只有{self.label(natural[0])}，会拆坏组牌，先不压", "lv": "info"})
            if bombs:
                r = f"{threat_rem} 张" if threat_rem is not None else "很多牌"
                reasons.append({"t": f"{threat}还有 {r}，炸弹留到危险的时候", "lv": "info"})
            if partner_after:
                reasons.append({"t": "对家在后面还能接", "lv": "info"})
            return {**res, "reasons": reasons}
        alt = None
        others = [a for a in natural + bombs if a is not pick]
        if others:
            o = others[0]
            alt = {**self.play_json(o), "why": "炸弹" if o.is_bomb else "也能压"}
        return {**res, "play": self.play_json(pick), "risk": self.risk(pick.combo), "reasons": reasons, "alt": alt}

    def _between_top(self, top: rules.Combo, a: Atom) -> list[str]:
        """Unseen ranks that could also beat `top` yet are below my `a` (singles / pairs / triples)."""
        if top.kind not in (rules.SINGLE, rules.PAIR, rules.TRIPLE) or a.kind != top.kind:
            return []
        need = {rules.SINGLE: 1, rules.PAIR: 2, rules.TRIPLE: 3}[top.kind]
        out = []
        for slot in range(N_SLOTS):
            if slot == SLOT_WILD:
                continue
            p = slot_power(slot, self.level)
            if top.power < p < a.power and self.pool[slot] >= need:
                out.append((p, power_label(p, self.level)))
        return [lab for _, lab in sorted(out)]

    def _between(self, lo: Atom, hi: Atom) -> list[str]:
        """Unseen ranks strictly between two of my candidates (for singles/pairs)."""
        out = []
        for slot in range(N_SLOTS):
            p = slot_power(slot, self.level)
            if lo.power < p < hi.power and self.pool[slot] > 0:
                out.append(slot)
        return out


def advise(level, hand, pool, reading, remaining, finish, inf) -> dict:
    return Advisor(level, hand, pool, reading, remaining, finish, inf).advise()
