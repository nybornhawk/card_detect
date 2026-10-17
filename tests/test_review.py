"""Per-deal logs and the review (复盘) built from them."""
import tempfile
import unittest
from pathlib import Path

from tally.cards import parse_cards
from tally.review import Deal, GameLog, Review, load_games, split_games
from tally.session import Session
from tally.tracker import Event
from tests.test_pipeline import replay_observations


def logged_session(log_dir: Path) -> Session:
    session = Session(log_dir=log_dir)
    for i, obs in enumerate(replay_observations()):
        session.feed(obs, 1_700_000_000 + i / 1.4)
    return session


class LogTests(unittest.TestCase):
    def test_one_file_per_deal_and_the_end_matches_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = logged_session(Path(tmp))
            files = list(Path(tmp).glob("*.jsonl"))
            self.assertEqual(len(files), len(session.games))
            live = session.snapshot()["game"]
            review = Review([Path(tmp)])
            self.assertEqual(review.state()["review"]["step"], review.deal.steps)
            end = review.state()["snap"]["game"]
            self.assertEqual([r["left"] for r in end["counter"]], [r["left"] for r in live["counter"]])
            self.assertEqual({s: v["remaining"] for s, v in end["seats"].items()},
                             {s: v["remaining"] for s, v in live["seats"].items()})
            self.assertEqual(end["advice"], live["advice"])

    def test_corrections_are_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = logged_session(Path(tmp))
            session.toggle_play(3)
            session.set_level("5")
            log = load_games([Path(tmp)])[0]
            self.assertEqual(log.deleted, {3})
            self.assertEqual(log.level, "5")

    def test_only_the_last_twelve_deals_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            deal = ('{"kind": "game_start", "ts": %d, "level": "2"}\n'
                    '{"kind": "play", "ts": %d, "seat": "left", "cards": [["3", "S"]], "play_id": 1}\n')
            for i in range(15):
                (d / f"20260101-{i:06d}.jsonl").write_text(deal % (i, i), encoding="utf-8")
            empty = '{"kind": "game_start", "ts": 99, "level": "2"}\n'     # newest, but nothing played
            (d / "20260101-000099.jsonl").write_text(empty, encoding="utf-8")
            old = d / "events.log"
            old.write_text(deal % (0, 0), encoding="utf-8")
            session = Session(log_dir=d, old_log=old)
            session._new_log(1_800_000_000)
            names = sorted(f.name for f in d.glob("*.jsonl"))
            self.assertEqual(names, [f"20260101-{i:06d}.jsonl" for i in range(4, 15)])   # 11 + the new deal
            self.assertFalse(old.exists())
            self.assertEqual(len(load_games([d], 12)), 11)

    def test_split_like_the_session(self):
        recs = [
            {"kind": "level", "ts": 1, "level": "2"},          # before any deal: dropped
            {"kind": "game_start", "ts": 2, "level": "2"},
            {"kind": "play", "ts": 3, "seat": "left", "cards": [["3", "S"]], "play_id": 1},
            {"kind": "delete", "play_id": 1},
            {"kind": "game_start", "ts": 4, "level": "3"},
            {"kind": "pass", "ts": 5, "seat": "self"},
        ]
        games = split_games(recs, Path("x"))
        self.assertEqual([len(g.events) for g in games], [2, 2])
        self.assertEqual(games[0].deleted, {1})
        self.assertEqual([g.level for g in games], ["2", "3"])


class DealTests(unittest.TestCase):
    def deal(self, *steps):
        hand = parse_cards("3S 9S 9H")
        evs = [Event("game_start", 0, level="2"), Event("hand", 0, cards=hand)]
        pid = 0
        for i, (seat, text) in enumerate(steps):
            if text == "pass":
                evs.append(Event("pass", i + 1, seat=seat))
            else:
                pid += 1
                evs.append(Event("play", i + 1, seat=seat, cards=parse_cards(text), play_id=pid))
        return Deal(GameLog(Path("x"), evs), 1)

    def test_steps_and_amends(self):
        d = self.deal(("left", "4S"), ("self", "pass"))
        d.log.events.append(Event("amend", 9, seat="left", cards=parse_cards("4S 4H"), play_id=1))
        d = Deal(d.log, 1)
        self.assertEqual(d.steps, 2)
        self.assertEqual(d.snapshot(0)["actionCount"], 0)
        # Every moment shows the settled reading of a play.
        self.assertEqual(len(d.snapshot(1)["tricks"][0]["entries"][0]["cards"]), 2)

    def test_verdict_against_the_advice(self):
        d = self.deal(("self", "3S"), ("right", "pass"), ("top", "pass"), ("left", "pass"), ("self", "9S"))
        for k in d.my_turns():
            d.snapshot(k)
        adv = d.snapshot(4)["advice"]
        self.assertEqual(adv["mode"], "lead")
        played_as_advised = [c["r"] for c in adv["play"]["cards"]] == ["9"]
        self.assertEqual(d.verdicts[4], "same" if played_as_advised else "differ")


if __name__ == "__main__":
    unittest.main()
