"""Look back at logged deals (复盘).

Every event the tracker produces is written to a log, one file per deal. The
engine is event-sourced, so feeding a prefix of a deal's events into a fresh
Game gives exactly what the panel showed at that moment, advice included. At
each of my turns the advice is compared with what I actually played.
"""
from __future__ import annotations

import json
import threading
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from .cards import Card
from .engine import SEAT_NAME, Game, card_json
from .tracker import Event

ACTIONS = ("play", "pass")
KEEP_GAMES = 12     # only the most recent deals are kept on disk and shown


# --------------------------------------------------------------------------- loading


def event_from_dict(d: dict) -> Event:
    return Event(
        kind=d["kind"],
        ts=float(d.get("ts") or 0.0),
        seat=d.get("seat"),
        cards=[Card(r, s) for r, s in d.get("cards") or []],
        play_id=d.get("play_id"),
        level=d.get("level"),
        partial=bool(d.get("partial")),
    )


@dataclass
class GameLog:
    source: Path
    events: list[Event] = field(default_factory=list)
    deleted: set[int] = field(default_factory=set)
    level_override: Optional[str] = None

    @property
    def started(self) -> float:
        return self.events[0].ts if self.events else 0.0

    @property
    def level(self) -> Optional[str]:
        if self.level_override:
            return self.level_override
        level = None
        for e in self.events:
            if e.kind in ("game_start", "level") and e.level:
                level = e.level
            elif e.kind in ACTIONS:
                break
        return level

    @property
    def n_actions(self) -> int:
        return sum(1 for e in self.events if e.kind in ACTIONS)

    def info(self) -> dict:
        t = time.localtime(self.started)
        return {
            "title": time.strftime("%m-%d %H:%M", t),
            "level": self.level,
            "actions": self.n_actions,
            "partial": bool(self.events and self.events[0].partial),
        }


def split_games(records: list[dict], source: Path) -> list[GameLog]:
    """Cut a log into deals the same way Session does: a game_start opens a
    new deal and every later record belongs to it."""
    games: list[GameLog] = []
    cur: Optional[GameLog] = None
    for d in records:
        kind = d.get("kind")
        if kind == "game_start":
            cur = GameLog(source)
            games.append(cur)
        if cur is None:
            continue
        if kind == "delete":
            cur.deleted.add(int(d["play_id"]))
        elif kind == "restore":
            cur.deleted.discard(int(d["play_id"]))
        elif kind == "level_override":
            cur.level_override = d.get("level") or None
        else:
            try:
                cur.events.append(event_from_dict(d))
            except (KeyError, TypeError, ValueError):
                continue
    return games


def read_records(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass  # a line cut short by a crash
    except OSError:
        pass
    return out


def load_games(paths: list[Path], limit: Optional[int] = None) -> list[GameLog]:
    """Deals with at least one action, newest first (at most `limit`)."""
    games: list[GameLog] = []
    for p in paths:
        files = sorted(p.glob("*.jsonl")) if p.is_dir() else [p]
        for f in files:
            games.extend(split_games(read_records(f), f))
    games = [g for g in games if g.n_actions > 0]
    games.sort(key=lambda g: g.started, reverse=True)
    return games[:limit]


# --------------------------------------------------------------------------- one deal


def _settled(events: list[Event]) -> list[Event]:
    """Fold amends into their plays, so every moment shows the final reading."""
    final: dict[int, list[Card]] = {}
    for e in events:
        if e.kind == "amend" and e.play_id is not None:
            final[e.play_id] = e.cards
    out = []
    for e in events:
        if e.kind == "amend":
            continue
        if e.kind == "play" and e.play_id in final:
            e = replace(e, cards=list(final[e.play_id]))
        out.append(e)
    return out


def _same_play(a: list[Card], b: list[Card]) -> bool:
    if Counter(a) == Counter(b):
        return True
    return Counter(c.rank for c in a) == Counter(c.rank for c in b)  # a suit read differently


class Deal:
    """Snapshots of one logged deal at every step. Step k = after k actions."""

    def __init__(self, log: GameLog, number: int) -> None:
        self.log = log
        self.number = number
        self.events = _settled(log.events)
        idx = [i for i, e in enumerate(self.events) if e.kind in ACTIONS]
        self.actions = [self.events[i] for i in idx]
        # Step k holds every event before action k (and step n everything).
        self.ends = idx + [len(self.events)]
        self.cache: dict[int, dict] = {}
        self.lock = threading.Lock()
        self.verdicts: dict[int, str] = {}       # step → same | differ | none

    @property
    def steps(self) -> int:
        return len(self.actions)

    def snapshot(self, step: int) -> dict:
        step = max(0, min(self.steps, step))
        with self.lock:
            if step in self.cache:
                return self.cache[step]
        g = Game(number=self.number)
        g.events = self.events[: self.ends[step]]
        g.deleted = set(self.log.deleted)
        g.level_override = self.log.level_override
        snap = g.snapshot()
        with self.lock:
            self.cache[step] = snap
            self._judge(step, snap)
        return snap

    def my_turns(self) -> list[int]:
        return [k for k, a in enumerate(self.actions) if a.seat == "self"]

    def _judge(self, step: int, snap: dict) -> None:
        if step >= self.steps or self.actions[step].seat != "self":
            return
        adv = snap.get("advice")
        if not adv or adv.get("mode") not in ("lead", "follow"):
            self.verdicts[step] = "none"
            return
        act = self.actions[step]
        if adv.get("pass") or not adv.get("play"):
            same = act.kind == "pass"
        else:
            adv_cards = [Card(c["r"], c["s"]) for c in adv["play"]["cards"]]
            same = act.kind == "play" and _same_play(act.cards, adv_cards)
        self.verdicts[step] = "same" if same else "differ"

    def describe(self, k: int) -> Optional[dict]:
        if not 0 <= k < self.steps:
            return None
        a = self.actions[k]
        d = {"seat": a.seat, "name": SEAT_NAME.get(a.seat, a.seat), "kind": a.kind}
        if a.kind == "play":
            d["cards"] = [card_json(c, self.log.level) for c in a.cards]
        return d


# --------------------------------------------------------------------------- session


class Review:
    """What the review window shows: a list of deals and a cursor in one."""

    def __init__(self, paths: list[Path]) -> None:
        self.paths = paths
        self.games = load_games(paths, KEEP_GAMES)
        self.lock = threading.RLock()
        self.deal: Optional[Deal] = None
        self.index = -1
        self.step = 0
        self.version = 0
        self._worker: Optional[threading.Thread] = None
        if self.games:
            self.open(0)

    def open(self, index: int) -> None:
        with self.lock:
            if not 0 <= index < len(self.games):
                return
            self.index = index
            self.deal = Deal(self.games[index], number=len(self.games) - index)
            self.step = self.deal.steps   # start at the end of the deal
            self.version += 1
            deal = self.deal
        # Judge every one of my turns in the background, so the timeline fills in.
        self._worker = threading.Thread(target=self._judge_all, args=(deal,), daemon=True)
        self._worker.start()

    def _judge_all(self, deal: Deal) -> None:
        for k in deal.my_turns():
            if self.deal is not deal:
                return
            try:
                deal.snapshot(k)
            except Exception:
                deal.verdicts[k] = "none"
            self.version += 1

    def seek(self, step: int) -> None:
        with self.lock:
            if self.deal:
                self.step = max(0, min(self.deal.steps, int(step)))
                self.version += 1

    def state(self) -> dict:
        with self.lock:
            deal, step = self.deal, self.step
            games = [g.info() for g in self.games]
        if deal is None:
            return {"review": {"games": games, "game": -1}, "snap": {"game": None, "games": 0}}
        snap = deal.snapshot(step)
        actual = deal.describe(step) if step < deal.steps and deal.actions[step].seat == "self" else None
        with deal.lock:
            verdicts = dict(deal.verdicts)
        marks = [{"step": k, "v": verdicts.get(k, "wait")} for k in deal.my_turns()]
        review = {
            "games": games,
            "game": self.index,
            "step": step,
            "steps": deal.steps,
            "last": deal.describe(step - 1),
            "actual": actual,
            "verdict": verdicts.get(step) if actual else None,
            "marks": marks,
            "judged": sum(1 for m in marks if m["v"] != "wait"),
        }
        return {"review": review, "snap": {"game": snap, "games": len(games)}}
