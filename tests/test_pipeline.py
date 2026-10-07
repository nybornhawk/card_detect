"""Vision on fixture frames, and the tracker on a recorded observation stream
(one full deal from a real session, 1.4 frames per second)."""
import json
import unittest
from pathlib import Path

import cv2
import numpy as np

from tally.cards import Card
from tally.session import Session
from tally.vision import CardHit, Detector, Observation, normalise_frame

FIX = Path(__file__).resolve().parent / "fixtures"


def load(name):
    img = cv2.imdecode(np.fromfile(str(FIX / "frames" / name), np.uint8), cv2.IMREAD_COLOR)
    return Detector().detect(normalise_frame(img))


def names(hits):
    return " ".join(str(h.card) for h in hits)


class VisionTests(unittest.TestCase):
    def test_full_hand(self):
        obs = load("frame_000000.png")
        self.assertEqual(len(obs.hand), 27)
        self.assertEqual(sum(h.wild for h in obs.hand), 1)
        self.assertEqual(obs.level_guess(), "6")

    def test_self_play_with_wildcard_and_passes(self):
        obs = load("frame_000140.png")
        self.assertEqual(names(obs.seats["self"]), "2♦ 2♠ 3♠ 6♥ 4♥ 4♦")
        self.assertTrue(obs.seats["self"][3].wild)
        self.assertEqual({s for s, p in obs.passed.items() if p}, {"top", "left"})
        self.assertEqual(len(obs.hand), 14)

    def test_button_over_cards_is_not_a_wildcard(self):
        obs = load("frame_000222.png")
        self.assertEqual([h.card.rank for h in obs.seats["right"]], ["7", "8", "9", "10", "J"])
        self.assertFalse(any(h.wild for h in obs.seats["right"]))

    def test_banner_keeps_ranks(self):
        obs = load("frame_000270.png")
        self.assertTrue({"8", "9", "10", "J"} <= {h.card.rank for h in obs.seats["top"]})


def replay_observations():
    for f in json.loads((FIX / "replay_obs.json").read_text()):
        if f is None:
            yield Observation(ok=False)
            continue
        hit = lambda r: CardHit(Card(r[0], r[1]), r[3], r[4], 20, 30, 0.95, "table", bool(r[2]))
        yield Observation(
            ok=True,
            hand=[hit(r) for r in f["hand"]],
            seats={s: [hit(r) for r in f["seats"].get(s, [])] for s in ("self", "right", "top", "left")},
            passed={s: s in f["passed"] for s in ("self", "right", "top", "left")},
            level_votes=f["votes"],
        )


class TrackerReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = Session()
        cls.events = []
        for i, obs in enumerate(replay_observations()):
            cls.events += cls.session.feed(obs, i / 1.4)
        cls.snap = cls.session.snapshot()["game"]

    def test_one_deal(self):
        self.assertEqual(sum(e.kind == "game_start" for e in self.events), 1)
        self.assertEqual(self.snap["level"], "6")

    def test_every_card_accounted_for(self):
        # The deal ends with only 上家's last two cards (a pair of 2s) unseen.
        left = {r["label"]: r["left"] for r in self.snap["counter"] if r["left"]}
        self.assertEqual(left, {"2": 2})
        self.assertEqual(self.snap["seats"]["left"]["remaining"], 2)

    def test_finishing_order(self):
        seats = self.snap["seats"]
        self.assertEqual(seats["right"]["finishName"], "头游")
        self.assertEqual(seats["self"]["finishName"], "二游")
        self.assertEqual(seats["top"]["finishName"], "三游")

    def test_partially_hidden_plays_are_amended(self):
        plays = [e for e in self.events if e.kind == "play" and e.seat == "right"]
        last_bomb = [e for e in self.events if e.kind in ("play", "amend") and e.seat == "right"
                     and sorted(c.rank for c in e.cards) == ["5", "5", "5", "5", "6"]]
        self.assertTrue(last_bomb)
        self.assertFalse(any(sorted(c.rank for c in e.cards) == ["5", "5"] for e in plays))


if __name__ == "__main__":
    unittest.main()
