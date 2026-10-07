"""Turn per-frame observations into a clean stream of game events.

The game shows each seat's latest play until that seat's next turn, so every
seat is tracked as a small state machine over what its play area shows:
cards, a "不出" label, or nothing.

Robustness rules (each one exists because the replay showed the problem):
* A display must be seen in N_STABLE consecutive frames before it counts
  (deal/fly-in animations, one-frame explosions).
* Banners and buttons can hide part of a play when it first appears. A later,
  larger view of the same display *amends* the play instead of adding one.
* If cards vanish briefly (a bomb effect covers the table) and the same cards
  come back while nobody else has acted, it is the same play, not a new one.
* Suits are voted per card position over the whole display; frames where an
  overlay tints the cards gold are not allowed to vote.
"""
from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from .cards import Card
from .vision import SEATS, CardHit, Observation

N_STABLE = 2
AMEND_WINDOW = 6.0      # seconds after a play during which a bigger view amends it
NEW_DEAL_MIN = 25       # a fresh hand shows (almost) all 27 cards


# --------------------------------------------------------------------------- events


@dataclass
class Event:
    kind: str                       # game_start | hand | level | play | amend | pass | partner_hand
    ts: float
    seat: Optional[str] = None
    cards: list[Card] = field(default_factory=list)
    play_id: Optional[int] = None
    level: Optional[str] = None
    partial: bool = False

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "ts": round(self.ts, 3),
            "seat": self.seat,
            "cards": [[c.rank, c.suit] for c in self.cards],
            "play_id": self.play_id,
            "level": self.level,
            "partial": self.partial,
        }


# --------------------------------------------------------------------------- helpers


def _key(hits: list[CardHit]) -> tuple:
    return tuple(sorted(h.card.rank for h in hits))


def _contains(big: tuple, small: tuple) -> bool:
    cb, cs = Counter(big), Counter(small)
    return all(cb[r] >= n for r, n in cs.items())


@dataclass
class _Display:
    """One continuous showing of a seat's play."""
    play_id: int
    key: tuple
    started: float
    votes: list[Counter] = field(default_factory=list)
    ranks: list[str] = field(default_factory=list)

    def vote(self, hits: list[CardHit], level: Optional[str]) -> bool:
        """Accumulate suit votes from a view with exactly this key. Returns True
        if the voted suits changed."""
        hits = sorted(hits, key=lambda h: h.x)
        if _key(hits) != self.key:
            return False
        # Gold on a non-level card means an overlay is tinting the cards: ignore.
        if any(h.wild and level and h.card.rank != level for h in hits):
            return False
        before = self.cards()
        if not self.votes:
            self.votes = [Counter() for _ in hits]
            self.ranks = [h.card.rank for h in hits]
        if [h.card.rank for h in hits] != self.ranks:
            return False
        for v, h in zip(self.votes, hits):
            if h.card.suit:
                v[h.card.suit] += 1
        return self.cards() != before

    def cards(self) -> list[Card]:
        if not self.votes:
            return [Card(r) for r in self.key]  # suits unknown until a clean view
        return [Card(r, v.most_common(1)[0][0] if v else None) for r, v in zip(self.ranks, self.votes)]


@dataclass
class _Seat:
    name: str
    stable: str = "empty"                 # "empty" | "pass" | "cards"
    stable_key: tuple = ()
    cand: tuple = ("empty", ())
    cand_n: int = 0
    display: Optional[_Display] = None     # the last play (may be off-screen now)
    display_on: bool = False
    acted_at: int = 0                     # length of the action log at our last play/pass
    played: int = 0


# --------------------------------------------------------------------------- tracker


class Tracker:
    def __init__(self) -> None:
        self.seats = {s: _Seat(s) for s in SEATS}
        self.phase = "idle"               # idle | deal | play | over
        self.partial = False
        self.log: list[tuple[str, str]] = []  # (seat, "play"|"pass") of every action, in order
        self.play_ids = itertools.count(1)
        self.level_votes: Counter = Counter()
        self.level: Optional[str] = None
        self.hand_cand: tuple = ()
        self.hand_n = 0
        self.hand_stable: Optional[tuple] = None
        self.deal_max = 0
        self.start_hand = 27
        self.self_finished = False
        self.partner_key: Optional[tuple] = None
        self.off_frames = 0
        self.seen_off_since_finish = False

    # -- public -------------------------------------------------------------

    def update(self, obs: Observation, ts: float) -> list[Event]:
        events: list[Event] = []
        if not obs.ok:
            self.off_frames += 1
            if self.off_frames >= N_STABLE and self.self_finished:
                self.seen_off_since_finish = True
            return events
        self.off_frames = 0

        self._update_level(obs, ts, events)
        self._update_hand(obs, ts, events)
        if self.phase in ("idle", "over"):
            return events
        for seat in SEATS:
            self._update_seat(self.seats[seat], obs.seats.get(seat, []), obs.passed.get(seat, False), ts, events)
        return events

    # -- level ----------------------------------------------------------------

    def _update_level(self, obs: Observation, ts: float, events: list[Event]) -> None:
        for rank, n in obs.level_votes.items():
            self.level_votes[rank] += n
        if not self.level_votes:
            return
        best, n = self.level_votes.most_common(1)[0]
        if n >= 3 and best != self.level:
            self.level = best
            events.append(Event("level", ts, level=best))

    # -- hand / lifecycle ---------------------------------------------------

    def _hand_key(self, hits: list[CardHit]) -> tuple:
        return tuple(sorted((h.card.rank, h.card.suit or "") for h in hits))

    def _update_hand(self, obs: Observation, ts: float, events: list[Event]) -> None:
        key = self._hand_key(obs.hand)
        if key == self.hand_cand:
            self.hand_n += 1
        else:
            self.hand_cand, self.hand_n = key, 1
        if self.hand_n < N_STABLE or key == self.hand_stable:
            return
        prev = Counter(r for r, _ in self.hand_stable or ())
        gained = sum((Counter(r for r, _ in key) - prev).values())  # a live hand only shrinks
        self.hand_stable = key
        count = len(key)
        tables_empty = not any(obs.seats.get(s) for s in SEATS)
        cards = [Card(r, s or None) for r, s in key]

        if self.phase == "idle":
            if count == 0:
                return
            partial = not (count >= NEW_DEAL_MIN and tables_empty)
            self._start_game(ts, cards, partial, events)
            return

        self_left = self.start_hand - self.seats["self"].played
        new_deal = count >= NEW_DEAL_MIN and tables_empty and (
            self.phase == "over" or count > self_left + 3 or (self.phase == "play" and gained >= 4)
        )
        # Once I'm out the hand area shows my partner's cards; only a result
        # screen in between makes a big hand a new deal.
        if new_deal and (not self.self_finished or self.seen_off_since_finish):
            self._start_game(ts, cards, False, events)
            return

        if self.phase == "over":
            return
        if self.phase == "deal":
            # Tribute passes through 26 or 28 cards and ends at 27; a hand that
            # shrinks below what we've seen means we just played.
            if self.deal_max <= count <= 27:
                self.deal_max = count
                events.append(Event("hand", ts, cards=cards))
            return

        if count == 0 and self.seats["self"].played > 0:
            self.self_finished = True
            return
        if self.self_finished and count and key != self.partner_key:
            self.partner_key = key
            events.append(Event("partner_hand", ts, cards=cards))

    def _start_game(self, ts: float, cards: list[Card], partial: bool, events: list[Event]) -> None:
        self.seats = {s: _Seat(s) for s in SEATS}
        self.phase = "deal"
        self.partial = partial
        self.log = []
        self.deal_max = min(len(cards), 27)
        self.start_hand = len(cards)
        self.self_finished = False
        self.partner_key = None
        self.seen_off_since_finish = False
        # Keep the level votes from this frame onward only.
        self.level_votes = Counter({self.level: 3}) if self.level else Counter()
        events.append(Event("game_start", ts, partial=partial, level=self.level))
        events.append(Event("hand", ts, cards=cards))

    # -- seats ------------------------------------------------------------------

    def _update_seat(self, st: _Seat, hits: list[CardHit], passed: bool, ts: float, events: list[Event]) -> None:
        if hits:
            raw = ("cards", _key(hits))
        elif passed:
            raw = ("pass", ())
        else:
            raw = ("empty", ())

        if raw == st.cand:
            st.cand_n += 1
        elif raw[0] == st.cand[0] == "cards" and (_contains(raw[1], st.cand[1]) or _contains(st.cand[1], raw[1])):
            # Cards still flying in, or partly covered for a frame: same display,
            # keep the most complete view.
            if len(raw[1]) > len(st.cand[1]):
                st.cand = raw
            st.cand_n += 1
        else:
            st.cand, st.cand_n = raw, 1

        # Keep voting on suits while the display is up.
        if st.display_on and st.display and raw[0] == "cards" and raw[1] == st.display.key:
            if st.display.vote(hits, self.level):
                events.append(Event("amend", ts, seat=st.name, cards=st.display.cards(), play_id=st.display.play_id))

        if st.cand_n < N_STABLE or (st.cand[0] == st.stable and st.cand[1] == st.stable_key):
            return
        kind, key = st.cand
        if kind == "cards" and _key(hits) != key:
            hits = []  # the stable view is not this frame's; suits get voted later
        self._transition(st, kind, key, hits, ts, events)

    def _act(self, st: _Seat, kind: str) -> None:
        self.log.append((st.name, kind))
        st.acted_at = len(self.log)

    def _turn_came_back(self, st: _Seat) -> bool:
        """Every other player still in the deal was seen acting since this seat's
        last move. (Not seeing it proves little: a player who passes twice in a
        row keeps the same "不出" label up.)"""
        since = {seat for seat, _ in self.log[st.acted_at:]}
        others = {
            s for s, o in self.seats.items()
            if s != st.name and not (not self.partial and o.played >= 27)
        }
        return others <= since

    def _same_play_back(self, st: _Seat) -> bool:
        """The seat's last cards vanished and the same cards are back: was it only covered?

        Yes if nobody has acted since (its own bomb effect), or if a play made by
        another seat *after* it is still on the table: that play's effect (bomb
        explosion, straight-flush banner) is what hid the cards, and this seat
        cannot have played again while that play is still unanswered by it."""
        if self._turn_came_back(st):
            return False
        if len(self.log) == st.acted_at:
            return True
        mine = st.display.play_id
        return any(
            o.display_on and o.display is not None and o.display.play_id > mine
            for name, o in self.seats.items() if name != st.name
        )

    def _transition(self, st: _Seat, kind: str, key: tuple, hits: list[CardHit], ts: float, events: list[Event]) -> None:
        old = st.stable
        if kind == "cards":
            d = st.display
            if old == "cards" and d is not None and st.display_on:
                if _contains(key, d.key) and ts - d.started <= AMEND_WINDOW:
                    self._amend(st, key, hits, ts, events)
                elif _contains(d.key, key):
                    return  # part of the display is hidden; keep what we have
                elif len(self.log) > st.acted_at:
                    # Different cards with no clear seen in between (the area was
                    # empty for under N_STABLE frames): a new play once anyone acted.
                    self._new_play(st, key, hits, ts, events)
                else:
                    self._amend(st, key, hits, ts, events)
            else:
                same = d is not None and (key == d.key or _contains(d.key, key))
                quiet = d is not None and len(self.log) == st.acted_at
                if same and self._same_play_back(st):
                    st.display_on = True  # it was only covered by an effect
                elif d is not None and _contains(key, d.key) and quiet and ts - d.started <= AMEND_WINDOW:
                    st.display_on = True
                    self._amend(st, key, hits, ts, events)
                else:
                    self._new_play(st, key, hits, ts, events)
        else:
            if old == "cards":
                st.display_on = False
            # A "不出" label flickering back is the same pass unless the table moved on:
            # someone else played since, so this seat faced something new.
            moved_on = any(k == "play" and seat != st.name for seat, k in self.log[st.acted_at:])
            if kind == "pass" and self.phase == "play" and (st.acted_at == 0 or moved_on or self._turn_came_back(st)):
                self._act(st, "pass")
                events.append(Event("pass", ts, seat=st.name))
        st.stable, st.stable_key = kind, key

    def _new_play(self, st: _Seat, key: tuple, hits: list[CardHit], ts: float, events: list[Event]) -> None:
        if self.phase == "over":
            return
        if self.phase == "deal":
            self.phase = "play"
        d = _Display(next(self.play_ids), key, ts)
        d.vote(hits, self.level)
        st.display, st.display_on = d, True
        # Joined mid-deal: cards already lying in my area left my hand before we
        # took the snapshot, so they must not be taken out of it again.
        stale = self.partial and st.name == "self" and not self.log
        if not stale:
            st.played += len(key)
        self._act(st, "play")
        events.append(Event("play", ts, seat=st.name, cards=d.cards(), play_id=d.play_id, partial=stale))
        self._check_over()

    def _check_over(self) -> None:
        """The deal ends as soon as both players of one team have gone out; after
        that the game only reveals leftover cards, which are not plays."""
        if self.partial:
            return
        done = {s for s, st in self.seats.items() if st.played >= 27}
        if {"self", "top"} <= done or {"left", "right"} <= done:
            self.phase = "over"
        if "self" in done:
            self.self_finished = True

    def _amend(self, st: _Seat, key: tuple, hits: list[CardHit], ts: float, events: list[Event]) -> None:
        d = st.display
        st.played += len(key) - len(d.key)
        d.key, d.votes, d.ranks = key, [], []
        d.vote(hits, self.level)
        events.append(Event("amend", ts, seat=st.name, cards=d.cards(), play_id=d.play_id))
        self._check_over()
