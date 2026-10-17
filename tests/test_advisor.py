"""Planner, table reading and advice, on situations taken from the 戴长胜 lessons."""
import unittest

import numpy as np

from tally import rules
from tally.advisor import Advisor, beaters
from tally.cards import SLOT_BJ, SLOT_SJ, SLOT_WILD, full_deck, parse_cards, slot_counts
from tally.deduce import STRONG, SURE, Profile, Reading, Turn, kept_strength, lead_flags, read_table
from tally.holdings import _dist, narrate, read_holdings
from tally.engine import Action, Game
from tally.planner import best_plan, plan_summary, slot_vector
from tally.tracker import Event

SEATS = ("self", "right", "top", "left")


def pool_without(cards, level, also=()):
    deck = full_deck()
    for c in list(cards) + list(also):
        deck[c] -= 1
    rest = [c for c, n in deck.items() for _ in range(n)]
    return slot_vector(rest, level)


def actions(*steps):
    out = []
    for i, (seat, text) in enumerate(steps):
        if text == "pass":
            out.append(Action("pass", seat, i))
        else:
            out.append(Action("play", seat, i, i + 1, parse_cards(text)))
    return out


def advisor(hand_text, level, turn, remaining, pool=None, finish=None, profiles=None):
    hand = parse_cards(hand_text)
    pool = pool_without(hand, level) if pool is None else pool
    reading = Reading([], profiles or {s: Profile() for s in SEATS}, turn, pool, {})
    return Advisor(level, hand, pool, reading, remaining, finish or {}, None)


def facts_text(reading):
    return [f.text for f in reading.facts]


class PlannerTests(unittest.TestCase):
    def test_keeps_the_bomb_over_a_straight_flush(self):
        # Lesson 2330: four Qs, three Ks, three As and a ♦10-A straight flush on the table.
        hand = parse_cards("AD AH AS KD KH KS QD QC QH QS JD JC JC 10D 10H 9S 9S 8C 8C 8H 7H 5C 5H 5S 3D 3D 3C")
        _, atoms = best_plan(hand, "2", pool_without(hand, "2"))
        kinds = [(a.kind, a.rank) for a in atoms]
        self.assertIn((rules.BOMB, "Q"), kinds)
        self.assertNotIn(rules.STRAIGHT_FLUSH, [k for k, _ in kinds])
        self.assertEqual(sum(a.size for a in atoms), 27)

    def test_every_card_is_used_once(self):
        hand = parse_cards("BJ SJ 8H AC AS AS KH QH QS JC 10D 10C 9D 9C 9H 9S 7D 7H 4C 4H 2C 2C 2H 3S 4S 5D 6C")
        _, atoms = best_plan(hand, "8", pool_without(hand, "8"))
        used = sorted(str(c) for a in atoms for c in a.cards)
        self.assertEqual(used, sorted(str(c) for c in hand))
        for a in atoms:
            combo = rules.classify(a.cards, "8")
            self.assertIsNotNone(combo, [str(c) for c in a.cards])
            self.assertEqual(combo.kind, a.kind)

    def test_controls_follow_what_is_out(self):
        hand = parse_cards("BJ 8D")
        pool = pool_without(hand, "2", also=parse_cards("BJ"))    # the other big joker is gone
        _, atoms = best_plan(hand, "2", pool)
        summary = plan_summary(atoms)
        self.assertEqual(summary["hands"], 2)
        self.assertEqual(summary["controls"], 1)


class ReadingTests(unittest.TestCase):
    def test_pass_on_small_joker(self):
        r = read_table("2", parse_cards("3S"), actions(("right", "SJ"), ("top", "pass"), ("left", "pass")), False)
        self.assertTrue(any("没压小王" in t and "大王" in t for t in facts_text(r)))
        self.assertEqual(r.profiles["top"].caps.get(rules.SINGLE), 15)

    def test_pigeonhole_partner_holds_a_two(self):
        # Lesson 2297: partner's pair of As stands, three 2s are still out → partner has a 2.
        hand = parse_cards("2H 2H 2S 3S 3C 3D 3H 4S 4C 4D 4H 5S 5C 5D 5H 6S 6C 6D 6H 7S 7C 7D 7H 8S 8C 8D 8H")
        steps = [("right", "2C"), ("top", "2D"), ("left", "pass"), ("self", "pass"), ("right", "pass"),
                 ("top", "AS AC"), ("left", "pass"), ("self", "pass"), ("right", "pass")]
        r = read_table("2", hand, actions(*steps), False)
        self.assertTrue(any("对家至少有 1 张 2" in t for t in facts_text(r)), facts_text(r))
        self.assertEqual(r.profiles["top"].at_least.get(0), 1)
        # With a fourth 2 out, an opponent could sit on a bomb: no conclusion.
        r = read_table("2", hand[1:], actions(*steps), False)
        self.assertFalse(any("至少" in t for t in facts_text(r)))

    def test_small_straight_that_cannot_come_back(self):
        # 下家 leads 34567, 对家 goes over it, 下家 cannot come back.
        steps = [("right", "3S 4H 5D 6S 7C"), ("top", "8S 9H 10D JS QC"), ("left", "pass"), ("self", "pass"),
                 ("right", "pass")]
        r = read_table("2", parse_cards("3H"), actions(*steps), False)
        self.assertTrue(any("下家出小顺子" in t and "三带二" in t for t in facts_text(r)), facts_text(r))
        self.assertEqual(r.profiles["right"].wants, [rules.FULL_HOUSE])
        # A big straight says nothing.
        steps[0] = ("right", "8D 9S 10H JD QS")
        steps[1] = ("top", "9D 10S JH QD KS")
        self.assertEqual(read_table("2", parse_cards("3H"), actions(*steps), False).profiles["right"].wants, [])
        # Nor does one his partner 上家 went over.
        steps = [("right", "3S 4H 5D 6S 7C"), ("top", "pass"), ("left", "8S 9H 10D JS QC"), ("self", "pass"),
                 ("right", "pass")]
        self.assertEqual(read_table("2", parse_cards("3H"), actions(*steps), False).profiles["right"].wants, [])

    def test_bomb_split_and_gone(self):
        steps = [("left", "5S"), ("self", "pass"), ("right", "pass"), ("top", "pass"),
                 ("left", "5C 5D"), ("self", "pass"), ("right", "7S 7C 7D 7H"), ("top", "pass"), ("left", "pass"),
                 ("self", "pass")]
        r = read_table("2", parse_cards("3S"), actions(*steps), False)
        texts = facts_text(r)
        self.assertTrue(any("上家分两次出过 5" in t for t in texts))
        self.assertTrue(any("下家用4张7的炸弹" in t for t in texts))
        self.assertTrue(any("开局盯牌" in t for t in texts))

    def test_turn_and_jiefeng(self):
        mine = parse_cards("3S 9S")
        r = read_table("2", mine, actions(("self", "3S"), ("right", "pass"), ("top", "pass"), ("left", "pass")), False)
        self.assertEqual((r.turn.seat, r.turn.lead), ("self", True))
        r = read_table("2", mine, actions(("self", "3S"), ("right", "4S")), False)
        self.assertEqual((r.turn.seat, r.turn.lead, r.turn.top_seat), ("top", False, "right"))
        # Partner goes out on his last card; nobody beats it → I lead (接风).
        g = Game()
        g.add(Event("game_start", 0, level="2"))
        g.add(Event("hand", 0, cards=parse_cards("4S 5S")))
        pid = 0
        for i in range(27):
            pid += 1
            g.add(Event("play", i + 1, seat="top", cards=parse_cards("3H"), play_id=pid))
            if i < 26:
                for s in ("left", "self", "right"):
                    g.add(Event("pass", i + 1, seat=s))
        for s in ("left", "self", "right"):
            g.add(Event("pass", 99, seat=s))
        snap = g.snapshot()
        self.assertEqual(snap["seats"]["top"]["finishName"], "头游")
        self.assertEqual(snap["advice"]["mode"], "lead")


class HoldingTests(unittest.TestCase):
    """The lessons' counting: who holds the rest of a rank once it has been played."""

    def game(self, hand, steps):
        g = Game()
        g.add(Event("game_start", 0, level="2"))
        g.add(Event("hand", 0, cards=parse_cards(hand)))
        pid = 0
        for i, (seat, text) in enumerate(steps):
            if text == "pass":
                g.add(Event("pass", i + 1, seat=seat))
            else:
                pid += 1
                g.add(Event("play", i + 1, seat=seat, cards=parse_cards(text), play_id=pid))
        return g

    HAND = "3S 3H 4S 4H 5S 5H 6S 6H 7S 7H 8S 8H 10S 10H JS JH QS QH KS KH AS AH 3D 4D 5D 6D 7D"

    def test_played_ranks_point_at_the_other_seats(self):
        # 上家 plays a pair of 9s, 对家 a single 9: the other five 9s lean towards 下家 (lessons 2297, 2319).
        steps = [("left", "9S 9H"), ("self", "pass"), ("right", "pass"), ("top", "pass"),
                 ("left", "4C"), ("self", "pass"), ("right", "pass"), ("top", "9C")]
        g = self.game(self.HAND, steps)
        g.snapshot()
        inf = g._cache
        nine = 7
        p0 = {s: float(_dist(inf, s, nine, 5)[0]) for s in ("left", "top", "right")}
        self.assertGreater(p0["left"], 0.35)        # a random 24-card hand: about 0.15
        self.assertGreater(p0["top"], 0.35)
        self.assertLess(p0["right"], 0.1)

    def test_which_plays_say_no_more(self):
        def k(text, lead=False, rank=None):
            cards = parse_cards(text)
            combo = rules.classify(cards, "2")
            slot = (cards[0] if rank is None else parse_cards(rank)[0]).slot("2")
            return kept_strength(combo, cards, slot, lead, "2")
        self.assertEqual(k("KS", lead=True), SURE)             # a single it led with
        self.assertEqual(k("8S"), STRONG)                      # a single below A to beat a card
        self.assertEqual(k("KS"), STRONG)
        self.assertEqual(k("AS"), 0)                           # A and up: only when it was led
        self.assertEqual(k("SJ"), 0)
        self.assertEqual(k("AS", lead=True), SURE)
        self.assertEqual(k("9S 9H"), STRONG)
        self.assertEqual(k("9S 9H 9D 4S 4H"), STRONG)
        self.assertEqual(k("9S 9H 9D 4S 4H", rank="4S"), STRONG)  # the pair a full house carries
        self.assertEqual(k("3S 4H 5D 6S 7C"), 0)               # straights say nothing
        self.assertEqual(k("3S 3H 4S 4H 5S 5H"), 0)            # nor do tubes
        flags = lead_flags(actions(("left", "3S"), ("self", "pass"), ("right", "pass"), ("top", "pass"),
                                   ("left", "4S"), ("self", "5S")))
        self.assertEqual(flags, [True, False, False, False, True, False])

    def test_pure_counting_is_sure(self):
        # 上家 is out and 对家's hand is open: every unseen card is 下家's.
        partner = parse_cards("4S 4H")
        hand = parse_cards("3S")
        acts = actions(("left", "5S"))
        r = read_table("2", hand, acts, False, partner)
        pool = pool_without(hand, "2", also=parse_cards("5S") + partner)
        out = read_holdings("2", pool, {"self": 1, "right": 27, "top": 2, "left": 0}, {"left": 1}, acts,
                            r.profiles, None, partner)
        h = next(h for h in out["seats"]["right"] if h["label"] == "5")
        self.assertEqual((h["kind"], h["n"], h["sure"]), ("exact", 7, True))

    def test_counts_are_said_like_the_lessons(self):
        holds = {"seats": {"right": [], "top": [], "left": []},
                 "pairs": [{"seats": ["right", "left"], "names": ["下家", "上家"],
                            "items": [{"slot": 9, "label": "J", "n": 5, "sure": False, "p": 0.8, "why": ""}]}]}
        facts = narrate(holds, actions(("top", "JS JH")), "2")
        self.assertEqual(facts[0].text, "对家出对J → 两个对手占了 5 张 J（约 80%）")


class AdviceTests(unittest.TestCase):
    def test_endgame_big_joker_first(self):
        # Lesson 2282: two cards left (big joker + 8), opponent on one card → joker first, then the 8.
        hand = parse_cards("BJ 8D")
        pool = pool_without(hand, "2", also=parse_cards("BJ"))
        a = advisor("BJ 8D", "2", Turn("self", True), {"self": 2, "right": 1, "top": 5, "left": 8}, pool=pool)
        out = a.advise()
        self.assertEqual(out["play"]["cards"][0]["r"], "BJ")

    def test_do_not_beat_partner(self):
        top = rules.classify(parse_cards("9S"), "2")
        a = advisor("BJ 10S 10H 3C", "2", Turn("self", False, "top", parse_cards("9S"), top),
                    {"self": 4, "right": 10, "top": 10, "left": 10})
        out = a.advise()
        self.assertTrue(out["pass"])

    def test_no_big_joker_on_an_early_queen(self):
        top = rules.classify(parse_cards("QS"), "6")
        hand = "BJ 10C 10D 10H 2D 2S 3S 4D 4H 6D 6H 6S 7D 7S 8D 9C 9C 9D 9H 9S AC AD AH AH JD KC KS"
        a = advisor(hand, "6", Turn("self", False, "left", parse_cards("QS"), top),
                    {"self": 27, "right": 26, "top": 26, "left": 26})
        out = a.advise()
        self.assertTrue(out["pass"])
        self.assertTrue(any("越级" in r["t"] for r in out["reasons"]))

    def test_one_step_up(self):
        top = rules.classify(parse_cards("9S"), "2")
        a = advisor("10S JH JD QC 5D 5H", "2", Turn("self", False, "left", parse_cards("9S"), top),
                    {"self": 6, "right": 20, "top": 20, "left": 20})
        out = a.advise()
        self.assertEqual(out["play"]["cards"][0]["r"], "10")

    def test_bomb_when_opponent_is_about_to_go_out(self):
        top = rules.classify(parse_cards("KS KH"), "2")
        a = advisor("7S 7H 7D 7C 3S 4D 9H", "2", Turn("self", False, "right", parse_cards("KS KH"), top),
                    {"self": 7, "right": 3, "top": 15, "left": 12})
        out = a.advise()
        self.assertFalse(out["pass"])
        self.assertEqual(out["play"]["label"], "4炸")

    def test_keep_the_bomb_when_nobody_is_close(self):
        top = rules.classify(parse_cards("KS KH"), "2")
        a = advisor("7S 7H 7D 7C 3S 4D 9H 10C JD", "2", Turn("self", False, "right", parse_cards("KS KH"), top),
                    {"self": 9, "right": 18, "top": 15, "left": 12})
        self.assertTrue(a.advise()["pass"])

    def test_feed_partner_on_one_card(self):
        a = advisor("3S 9D 9H JC QD KS KH", "2", Turn("self", True), {"self": 7, "right": 12, "top": 1, "left": 14})
        out = a.advise()
        self.assertEqual(out["play"]["label"], "单张")
        self.assertEqual(out["play"]["cards"][0]["r"], "3")


class PipelineAdviceTests(unittest.TestCase):
    def test_replay_never_breaks_the_advice(self):
        from tally.session import Session
        from tests.test_pipeline import replay_observations
        session = Session()
        modes = set()
        for i, obs in enumerate(replay_observations()):
            if session.feed(obs, i / 1.4):
                g = session.snapshot()["game"]
                if g is None:
                    continue
                self.assertFalse(any("建议出错" in w for w in g["warnings"]), g["warnings"])
                if g["advice"]:
                    modes.add(g["advice"]["mode"])
        self.assertTrue({"lead", "follow", "wait"} <= modes, modes)


if __name__ == "__main__":
    unittest.main()
