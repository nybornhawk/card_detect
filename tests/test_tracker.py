"""Tracker lifecycle on synthetic observations."""
import unittest

from tally.cards import parse_cards
from tally.session import Session
from tally.vision import CardHit, Observation

DEAL = parse_cards("BJ 6H 6S 6D AC AD AH AH KS KC JD 10C 10D 10H 9S 9C 9C 9D 9H 8D 7S 7D 4D 4H 3S 2S 2D")
NEXT = parse_cards("SJ 5H 5S 5D QC QD QH QH JS JC JD 3C 3D 3H 8S 8C 8C 8D 8H 7D 7S 7D 4D 4H 3S 2S 2D")


def obs(hand=(), passed=(), **seats):
    hit = lambda c, i: CardHit(c, 100 + 34 * i, 200, 20, 30, 0.97, "table", c.is_wild("6"))
    return Observation(
        ok=True,
        hand=[hit(c, i) for i, c in enumerate(hand)],
        seats={s: [hit(c, i) for i, c in enumerate(parse_cards(seats.get(s, "")))] for s in ("self", "right", "top", "left")},
        passed={s: s in passed for s in ("self", "right", "top", "left")},
        level_votes={"6": 3},
    )


def run(frames):
    session, events = Session(), []
    for i, o in enumerate(frames):
        for _ in range(2):  # every view held for two frames (N_STABLE)
            events += session.feed(o, i)
    return session, events


class LifecycleTests(unittest.TestCase):
    def test_tribute_receive_then_give(self):
        got = parse_cards("BJ")[0]
        given = DEAL[-1]
        after = [c for c in DEAL if c != given] + [got]
        session, _ = run([
            obs(DEAL),
            obs(DEAL + [got]),        # 28 cards for a moment
            obs(after),               # tribute done
            obs(after[1:], self="BJ"),  # first play
        ])
        hand = session.snapshot()["game"]["hand"]
        self.assertEqual(hand["count"], 26)
        self.assertEqual(sum(1 for c in hand["cards"] if c["r"] == "BJ"), 1)
        self.assertFalse(any(c["r"] == "2" and c["s"] == "D" for c in hand["cards"]))

    def test_new_deal_after_short_game(self):
        session, events = run([
            obs(DEAL),
            obs(DEAL[1:], self="BJ"),
            obs(DEAL[1:], self="BJ", right="5S 5S 5C 5D"),
            obs(DEAL),                # same hand back: count alone can't tell
            obs(NEXT),                # a different 27-card hand: new deal
        ])
        self.assertEqual(sum(e.kind == "game_start" for e in events), 2)
        self.assertEqual(session.snapshot()["game"]["hand"]["count"], 27)
        self.assertEqual(session.snapshot()["game"]["seats"]["right"]["remaining"], 27)

    def test_join_mid_game_does_not_double_count_my_table_cards(self):
        hand = DEAL[5:20]
        session, events = run([obs(hand, self="9S 9C 9C 9D", left="3S")])
        g = session.snapshot()["game"]
        self.assertTrue(g["partial"])
        self.assertEqual(g["hand"]["count"], len(hand))

    def test_pass_is_one_event_per_turn(self):
        session, events = run([
            obs(DEAL),
            obs(DEAL[1:], self="BJ"),
            obs(DEAL[1:], self="BJ", passed=("right",)),
            obs(DEAL[1:], self="BJ", passed=("right", "top")),
            obs(DEAL[1:], self="BJ", passed=("right", "top", "left")),
        ])
        self.assertEqual([e.seat for e in events if e.kind == "pass"], ["right", "top", "left"])


if __name__ == "__main__":
    unittest.main()


class CoveredCardsTests(unittest.TestCase):
    """From a live session: a bomb or straight flush by the next player plays an
    effect that hides the previous seat's cards for a second or two."""

    def plays(self, frames):
        _, events = run(frames)
        return [(e.seat, " ".join(str(c) for c in e.cards)) for e in events if e.kind == "play"]

    def test_bomb_hidden_by_next_players_straight_flush_counts_once(self):
        h = DEAL[1:]
        plays = self.plays([
            obs(DEAL),
            obs(h, right="7H 7D 7C 7S"),
            obs(h, right="7H 7D 7C 7S", top="AH 2H 3H 4H 5H"),
            obs(h, top="AH 2H 3H 4H 5H"),                                  # effect covers 下家
            obs(h, top="AH 2H 3H 4H 5H", passed=("left",)),               # 上家 passes meanwhile
            obs(h, right="7H 7D 7C 7S", top="AH 2H 3H 4H 5H", passed=("left",)),
        ])
        self.assertEqual([p for p in plays if p[0] == "right"], [("right", "7♥ 7♦ 7♣ 7♠")])

    def test_partial_reappearance_is_not_a_new_play(self):
        h = DEAL[1:]
        plays = self.plays([
            obs(DEAL),
            obs(h, right="2S 3S 4S 5S 6S"),
            obs(h, right="2S 3S 4S 5S 6S", top="4C 5C 6C 7C 8C"),
            obs(h, top="4C 5C 6C 7C 8C"),
            obs(h, right="2S", top="4C 5C 6C 7C 8C"),
            obs(h, right="2S 3S 4S 5S 6S", top="4C 5C 6C 7C 8C"),
        ])
        self.assertEqual(len([p for p in plays if p[0] == "right"]), 1)

    def test_own_bomb_effect_counts_once(self):
        h = DEAL[1:]
        plays = self.plays([obs(DEAL), obs(h, right="7H 7D 7C 7S"), obs(h), obs(h, right="7H 7D 7C 7S")])
        self.assertEqual(len(plays), 1)

    def test_same_single_led_again_after_everyone_passed_counts_twice(self):
        h = DEAL[1:]
        plays = self.plays([
            obs(DEAL),
            obs(h, right="3S"),
            obs(h, right="3S", passed=("top",)),
            obs(h, right="3S", passed=("top", "left")),
            obs(h, right="3S", passed=("top", "left", "self")),
            obs(h, passed=("top", "left", "self")),                        # 下家's turn: area cleared
            obs(h, right="3S", passed=("top", "left", "self")),            # leads the same single
        ])
        self.assertEqual(plays, [("right", "3♠"), ("right", "3♠")])
