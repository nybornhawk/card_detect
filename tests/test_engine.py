import unittest

import numpy as np

from tally.cards import SLOT_BJ, parse_cards
from tally.engine import Game
from tally.holdings import _prior
from tally.inference import Evidence, infer
from tally.tracker import Event

HAND = "BJ 6H 6S 6D AC AD AH AH KS KC JD 10C 10D 10H 9S 9C 9C 9D 9H 8D 7S 7D 4D 4H 3S 2S 2D"


def game_with(*plays, level="6"):
    g = Game()
    g.add(Event("game_start", 0, level=level))
    g.add(Event("hand", 0, cards=parse_cards(HAND)))
    pid = 0
    for i, (seat, text) in enumerate(plays):
        if text == "pass":
            g.add(Event("pass", i + 1, seat=seat))
        else:
            pid += 1
            g.add(Event("play", i + 1, seat=seat, cards=parse_cards(text), play_id=pid))
    return g


def row(snap, label):
    return next(r for r in snap["counter"] if r["label"] == label)


class EngineTests(unittest.TestCase):
    def test_counts(self):
        s = game_with(("right", "2C"), ("top", "10C"), ("left", "QH"), ("self", "6S")).snapshot()
        self.assertEqual(row(s, "大王")["left"], 1)          # I hold the other one
        self.assertEqual(row(s, "2")["left"], 8 - 2 - 1)     # two in my hand, one played
        self.assertEqual(row(s, "逢人配")["left"], 1)
        self.assertEqual(row(s, "6")["left"], 6 - 2)          # non-heart 6s: two were mine
        self.assertEqual(s["seats"]["self"]["remaining"], 26)
        self.assertEqual(s["seats"]["right"]["remaining"], 26)
        total_left = sum(r["left"] for r in s["counter"])
        self.assertEqual(total_left, 108 - 27 - 3)

    def test_tricks_and_delete(self):
        g = game_with(("right", "2C"), ("top", "10C"), ("left", "pass"), ("self", "pass"),
                      ("right", "pass"), ("top", "3S"))
        s = g.snapshot()
        self.assertEqual(s["trickCount"], 2)
        self.assertEqual(s["tricks"][1]["leader"], "top")
        g.delete_play(2)
        s2 = g.snapshot()
        self.assertEqual(s2["seats"]["top"]["remaining"], 26)

    def test_finish_order(self):
        plays = [("right", "5S")] * 27
        s = game_with(*plays).snapshot()
        self.assertEqual(s["seats"]["right"]["finishName"], "头游")
        self.assertTrue(any("出现次数超过总数" in w for w in s["warnings"]))

    def test_partner_hand_trusted_only_when_count_matches(self):
        g = game_with(("top", "3S"))
        g.add(Event("partner_hand", 2, cards=parse_cards("5S 5C")))   # 2 ≠ 26: ignored
        self.assertIsNone(g.snapshot()["seats"]["top"]["known"])

    def test_boss_marks(self):
        # Both big jokers are mine/out → my 大王 is the boss single.
        s = game_with(("left", "BJ")).snapshot()
        bj = next(gr for gr in s["hand"]["groups"] if gr["label"] == "大王")
        self.assertTrue(bj["boss1"])
        self.assertEqual(s["hand"]["outTop"]["single"], "小王")


class InferenceTests(unittest.TestCase):
    def test_pass_on_small_joker_means_no_big_joker(self):
        pool = np.zeros(16, int)
        pool[:13] = 6
        pool[SLOT_BJ] = 1
        sizes = {"left": 27, "top": 27, "right": 25}
        base = infer(pool, sizes, [], "6")
        ev = [Evidence("left", "pass_single", power=15)]  # small joker = power 15
        after = infer(pool, sizes, ev, "6")
        self.assertLess(after.seats["left"].p_has[SLOT_BJ], base.seats["left"].p_has[SLOT_BJ] * 0.6)
        self.assertGreater(after.seats["right"].p_has[SLOT_BJ], base.seats["right"].p_has[SLOT_BJ])


class HoldingsTests(unittest.TestCase):
    def test_prior_when_a_seat_has_fewer_cards_than_copies_out(self):
        # 上家 has 1 card left, 4 J are out: holding 2-4 of them is impossible, not an error.
        p = _prior(total=4, size=1, unseen=24)
        self.assertEqual(list(p[2:]), [0, 0, 0])
        self.assertAlmostEqual(p[1], 4 / 24)
        self.assertAlmostEqual(p.sum(), 1)


if __name__ == "__main__":
    unittest.main()
