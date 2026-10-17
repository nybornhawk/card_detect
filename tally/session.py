"""Glue between the tracker's event stream and per-deal Game objects."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Optional

from .engine import Game
from .review import KEEP_GAMES, read_records, split_games
from .tracker import Event, Tracker
from .vision import Observation


class Session:
    def __init__(self, log_dir: Optional[Path] = None, old_log: Optional[Path] = None) -> None:
        self.tracker = Tracker()
        self.games: list[Game] = []
        self.lock = threading.RLock()
        self.log_dir = log_dir                  # one .jsonl per deal, read back by review.py
        self.log_path: Optional[Path] = None
        self.old_log = old_log                  # every deal in one file, from before per-deal logs
        self._snap_cache: Optional[dict] = None

    @property
    def game(self) -> Optional[Game]:
        return self.games[-1] if self.games else None

    def feed(self, obs: Observation, ts: Optional[float] = None) -> list[Event]:
        ts = time.time() if ts is None else ts
        with self.lock:
            events = self.tracker.update(obs, ts)
            for ev in events:
                if ev.kind == "game_start":
                    self.games.append(Game(number=len(self.games) + 1))
                    self.games = self.games[-KEEP_GAMES:]
                    self._new_log(ev.ts)
                if self.game is not None:
                    self.game.add(ev)
            if events:
                self._snap_cache = None
                self._log(events)
            return events

    def _new_log(self, ts: float) -> None:
        if not self.log_dir:
            return
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(ts))
        self.log_path = self.log_dir / f"{stamp}.jsonl"
        self._prune()

    def _prune(self) -> None:
        """Keep the newest KEEP_GAMES deals on disk, counting the one just
        starting; logs without a single play or pass are dropped too."""
        kept = 0
        try:
            for f in sorted(self.log_dir.glob("*.jsonl"), reverse=True):   # names are timestamps
                if f == self.log_path:
                    continue
                if kept < KEEP_GAMES - 1 and any(g.n_actions for g in split_games(read_records(f), f)):
                    kept += 1
                else:
                    f.unlink()
            if kept == KEEP_GAMES - 1 and self.old_log:
                self.old_log.unlink(missing_ok=True)   # all older than the deals kept
        except OSError:
            pass

    def _log(self, events: list[Event]) -> None:
        self._write([ev.to_dict() for ev in events])

    def _write(self, records: list[dict]) -> None:
        if not self.log_path:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                for r in records:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # -- manual corrections from the UI -------------------------------------

    def set_level(self, rank: Optional[str]) -> None:
        with self.lock:
            if self.game:
                self.game.level_override = rank or None
                self._write([{"kind": "level_override", "level": rank or None}])
            self._snap_cache = None

    def toggle_play(self, play_id: int) -> None:
        with self.lock:
            if self.game:
                if play_id in self.game.deleted:
                    self.game.restore_play(play_id)
                    self._write([{"kind": "restore", "play_id": play_id}])
                else:
                    self.game.delete_play(play_id)
                    self._write([{"kind": "delete", "play_id": play_id}])
            self._snap_cache = None

    def new_game(self) -> None:
        """Forget the current deal; the next visible hand starts a fresh one."""
        with self.lock:
            self.tracker = Tracker()
            self._snap_cache = None

    # -- view -----------------------------------------------------------------

    def snapshot(self) -> dict:
        with self.lock:
            if self._snap_cache is None:
                self._snap_cache = {
                    "game": self.game.snapshot() if self.game else None,
                    "games": len(self.games),
                }
            return self._snap_cache
