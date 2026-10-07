"""Single-frame recognition for Tencent 大掼蛋.

Pipeline (all coordinates live in a normalised 1119x630 *canvas*, i.e. the
game area below the mini-program title bar):

1. normalise_frame   – cut the white title bar, scale to the reference canvas.
2. glyph matching    – normalised cross-correlation of the rank glyphs at the two
                       sizes the game uses (hand cards and table cards). One
                       match = one visible card corner, so overlapping fans need
                       no segmentation at all.
3. card attributes   – suit pip next to the glyph (shape + colour), the gold
                       wildcard heart, the green 级 badge that marks level cards.
4. layout            – hand cards vs the four seats' play areas, "不出" labels.

Nothing here keeps state between frames; see tracker.py for that.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from .cards import BJ, SJ, Card

ASSETS = Path(__file__).resolve().parent / "assets"
CANVAS_W, CANVAS_H = 1119, 630
SEATS = ("self", "right", "top", "left")

# Search windows (x0, y0, x1, y1) in canvas coordinates.
HAND_ROI = (40, 100, 1080, 600)
TABLE_ROI = (90, 70, 1030, 300)

# Table rows: glyph top y for each play area (canvas coords).
ROW_TOP_Y, ROW_SIDE_Y, ROW_SELF_Y = 100, 178, 206
TABLE_STRIDE = 34
LEFT_ANCHOR_X, RIGHT_ANCHOR_X = 137, 924  # first glyph of left seat / last glyph of right seat

GLYPH_THRESHOLD = {"hand": 0.78, "table": 0.78}
PASS_THRESHOLD = 0.62
PIP_THRESHOLD = 0.6     # below this the suit is reported as unknown (None)
SURE_GLYPH = 0.9        # glyph score that stands on its own even without a readable pip


@dataclass
class CardHit:
    card: Card
    x: int
    y: int
    w: int
    h: int
    score: float
    scale: str            # "hand" | "table"
    wild: bool = False
    level_badge: bool = False

    @property
    def cx(self) -> float:
        return self.x + self.w / 2


@dataclass
class Observation:
    ok: bool                               # a game table is visible
    hand: list[CardHit] = field(default_factory=list)
    seats: dict[str, list[CardHit]] = field(default_factory=dict)
    passed: dict[str, bool] = field(default_factory=dict)
    level_votes: dict[str, int] = field(default_factory=dict)
    hits: list[CardHit] = field(default_factory=list)  # everything, for debugging

    def level_guess(self) -> Optional[str]:
        if not self.level_votes:
            return None
        return max(self.level_votes.items(), key=lambda kv: kv[1])[0]


# --------------------------------------------------------------------------- frame


def normalise_frame(img: np.ndarray) -> Optional[np.ndarray]:
    """BGR window capture → BGR canvas of CANVAS_W x CANVAS_H (or None)."""
    if img is None or img.ndim != 3 or img.shape[0] < 100 or img.shape[1] < 200:
        return None
    h, w = img.shape[:2]
    # The mini-program title bar is pure white; the game canvas below it is not.
    # (A thin window border may sit above it.)
    white = (img[: h // 4].min(axis=2) > 235).mean(axis=1) > 0.6
    top, run = 0, 0
    for i, is_white in enumerate(white):
        if is_white:
            run += 1
        elif run >= 20:
            top = i
            break
        elif i > 6:
            break
    canvas = img[top:]
    ch = canvas.shape[0]
    # Expect ~16:9. If the remainder is taller, keep the top 16:9 part.
    want_h = int(round(w * CANVAS_H / CANVAS_W))
    if ch > want_h * 1.03:
        canvas = canvas[:want_h]
    if abs(canvas.shape[0] - want_h) > want_h * 0.06:
        return None
    if canvas.shape[1] != CANVAS_W or canvas.shape[0] != CANVAS_H:
        interp = cv2.INTER_AREA if canvas.shape[1] > CANVAS_W else cv2.INTER_LINEAR
        canvas = cv2.resize(canvas, (CANVAS_W, CANVAS_H), interpolation=interp)
    return canvas


# --------------------------------------------------------------------------- detector


def _load_gray_dir(path: Path) -> dict[str, np.ndarray]:
    out = {}
    for p in sorted(path.glob("*.png")):
        img = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is not None:
            out[p.stem] = img
    return out


def _load_color(path: Path) -> Optional[np.ndarray]:
    if not path.exists():
        return None
    return cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)


class Detector:
    def __init__(self, assets: Path = ASSETS):
        # Glyph files are named <rank>.png or <rank>_<variant>.png (e.g. Q_2.png).
        self.glyphs: dict[str, list[tuple[str, np.ndarray, np.ndarray]]] = {}
        for scale in ("hand", "table"):
            entries = []
            for name, tpl in _load_gray_dir(assets / "glyphs" / scale).items():
                half = cv2.resize(tpl, (tpl.shape[1] // 2, tpl.shape[0] // 2), interpolation=cv2.INTER_AREA)
                entries.append((name.split("_")[0], tpl, half))
            self.glyphs[scale] = entries
        self.pips = {s: _load_gray_dir(assets / "pips" / s) for s in ("hand", "table")}
        self.pass_tpl = _load_color(assets / "ui" / "pass.png")
        self.board_tpl = _load_color(assets / "ui" / "scoreboard.png")

    # -- glyphs -------------------------------------------------------------

    def _match_glyphs(self, gray: np.ndarray, scale: str) -> list[tuple]:
        """Coarse-to-fine NCC: find peaks at half resolution, confirm at full."""
        x0, y0, x1, y1 = HAND_ROI if scale == "hand" else TABLE_ROI
        roi = gray[y0:y1, x0:x1]
        small = cv2.resize(roi, (roi.shape[1] // 2, roi.shape[0] // 2), interpolation=cv2.INTER_AREA)
        thr = GLYPH_THRESHOLD[scale]
        cands = []
        for rank, tpl, half in self.glyphs[scale]:
            th, tw = tpl.shape
            res = cv2.matchTemplate(small, half, cv2.TM_CCOEFF_NORMED)
            peaks = (res >= thr - 0.15) & (res == cv2.dilate(res, np.ones((3, 3), np.uint8)))
            for yy, xx in zip(*np.nonzero(peaks)):
                fx, fy = 2 * int(xx) - 3, 2 * int(yy) - 3
                fx0, fy0 = max(0, fx), max(0, fy)
                win = roi[fy0 : fy + th + 7, fx0 : fx + tw + 7]
                if win.shape[0] < th or win.shape[1] < tw:
                    continue
                r2 = cv2.matchTemplate(win, tpl, cv2.TM_CCOEFF_NORMED)
                _, score, _, (bx, by) = cv2.minMaxLoc(r2)
                if score >= thr:
                    cands.append((float(score), x0 + fx0 + bx, y0 + fy0 + by, tw, th, rank, scale))
        return cands

    @staticmethod
    def _nms(cands: list[tuple]) -> list[tuple]:
        cands = sorted(cands, key=lambda c: -c[0])
        kept: list[tuple] = []
        for c in cands:
            s, x, y, w, h = c[:5]
            ok = True
            for k in kept:
                _, kx, ky, kw, kh = k[:5]
                ix = min(x + w, kx + kw) - max(x, kx)
                iy = min(y + h, ky + kh) - max(y, ky)
                if ix > 0 and iy > 0 and ix * iy > 0.25 * min(w * h, kw * kh):
                    ok = False
                    break
            if ok:
                kept.append(c)
        return kept

    # -- pips / attributes --------------------------------------------------

    def _pip_box(self, hit: tuple) -> tuple[int, int, int, int]:
        _, x, y, w, h, rank, scale = hit
        if scale == "table":  # pip sits under the rank glyph
            return x - 2, y + h - 2, x + 22, y + h + 22
        return x + w - 2, y + 2, x + w + 30, y + 32  # hand: pip right of the glyph

    def _classify_pip(self, canvas: np.ndarray, hit: tuple) -> tuple[Optional[str], bool]:
        """Return (suit, is_gold_heart)."""
        x0, y0, x1, y1 = self._pip_box(hit)
        x0, y0 = max(0, x0), max(0, y0)
        patch = canvas[y0:y1, x0:x1]
        if patch.size == 0:
            return None, False
        b, g, r = (patch[..., i].astype(np.int16) for i in range(3))
        gold = (r > 190) & (g > 120) & (r - b > 70) & (g - b > 45)
        red = (r > 150) & (g < 110) & (b < 110)
        black = (r < 90) & (g < 90) & (b < 90)
        n_gold, n_red, n_black = int(gold.sum()), int(red.sum()), int(black.sum())
        if n_gold >= 25 and n_gold > n_red and self._heart_shaped(gold, hit[6]):
            return "H", True
        colour = "red" if n_red > n_black else "black"
        if max(n_red, n_black) < 15:
            return None, False
        options = ("H", "D") if colour == "red" else ("S", "C")
        tpls = self.pips[hit[6]]
        gray = patch[..., 1]
        best, best_s = None, PIP_THRESHOLD
        for s in options:
            t = tpls.get(s)
            if t is None or t.shape[0] > gray.shape[0] or t.shape[1] > gray.shape[1]:
                continue
            v = float(cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED).max())
            if v > best_s:
                best, best_s = s, v
        return best, False

    def _heart_shaped(self, mask: np.ndarray, scale: str) -> bool:
        """A gold blob only counts as the wildcard heart if it is heart-shaped
        (orange buttons sliding over a card are gold too, but not hearts)."""
        tpl = self.pips[scale].get("H")
        if tpl is None:
            return True
        heart = (tpl < 150).astype(np.float32)
        m = mask.astype(np.float32)
        if m.shape[0] < heart.shape[0] or m.shape[1] < heart.shape[1]:
            return False
        res = cv2.matchTemplate(m, heart, cv2.TM_CCOEFF_NORMED)
        res = np.nan_to_num(res, nan=0.0)
        return float(res.max()) > 0.6

    def _joker_kind(self, canvas: np.ndarray, hit: tuple) -> str:
        _, x, y, w, h, _, _ = hit
        patch = canvas[y : y + h, x : x + w].astype(np.int16)
        b, g, r = patch[..., 0], patch[..., 1], patch[..., 2]
        ink = g < 150
        if ink.sum() == 0:
            return SJ
        redness = float(((r - g)[ink]).mean())
        return BJ if redness > 50 else SJ

    def _level_badge(self, canvas: np.ndarray, hit: tuple) -> bool:
        """Green 级 corner: top-right of a hand card, bottom-left of a table card."""
        _, x, y, w, h, rank, scale = hit
        if scale == "hand":
            box = (x + 42, y - 6, x + 60, y + 8)
        else:
            box = (x - 6, y + 62, x + 14, y + 80)
        x0, y0, x1, y1 = box
        patch = canvas[max(0, y0) : y1, max(0, x0) : x1].astype(np.int16)
        if patch.size == 0:
            return False
        b, g, r = patch[..., 0], patch[..., 1], patch[..., 2]
        green = (g > 150) & (r < 140) & (b < 150) & (g - r > 50) & (g - b > 30)
        return green.mean() > 0.18

    # -- layout -------------------------------------------------------------

    @staticmethod
    def _assign_seats(table: list[CardHit]) -> dict[str, list[CardHit]]:
        seats: dict[str, list[CardHit]] = {s: [] for s in SEATS}
        rows: dict[str, list[CardHit]] = {"top": [], "side": [], "self": []}
        for hit in table:
            d = {
                "top": abs(hit.y - ROW_TOP_Y),
                "side": abs(hit.y - ROW_SIDE_Y),
                "self": abs(hit.y - ROW_SELF_Y),
            }
            row = min(d, key=d.get)
            if d[row] <= 9:
                rows[row].append(hit)
        seats["top"] = sorted(rows["top"], key=lambda h: h.x)
        seats["self"] = sorted(rows["self"], key=lambda h: h.x)
        # Side row: split into runs; runs anchored left belong to 上家, right to 下家.
        side = sorted(rows["side"], key=lambda h: h.x)
        runs: list[list[CardHit]] = []
        for hit in side:
            if runs and hit.x - runs[-1][-1].x <= TABLE_STRIDE * 1.6:
                runs[-1].append(hit)
            else:
                runs.append([hit])
        for run in runs:
            d_left = abs(run[0].x - LEFT_ANCHOR_X)
            d_right = abs(run[-1].x - RIGHT_ANCHOR_X)
            seats["left" if d_left < d_right else "right"].extend(run)
        # Top/self rows should be one contiguous run; drop stragglers.
        for s in ("top", "self"):
            seats[s] = _largest_run(seats[s])
        return seats

    def _passes(self, canvas: np.ndarray) -> dict[str, bool]:
        out = {s: False for s in SEATS}
        if self.pass_tpl is None:
            return out
        th, tw = self.pass_tpl.shape[:2]
        for seat, (cx, cy) in PASS_CENTRES.items():
            x0, y0 = max(0, cx - tw // 2 - 40), max(0, cy - th // 2 - 20)
            x1, y1 = min(CANVAS_W, cx + tw // 2 + 40), min(CANVAS_H, cy + th // 2 + 20)
            roi = canvas[y0:y1, x0:x1]
            if roi.shape[0] < th or roi.shape[1] < tw:
                continue
            v = float(cv2.matchTemplate(roi, self.pass_tpl, cv2.TM_CCOEFF_NORMED).max())
            out[seat] = v >= PASS_THRESHOLD
        return out

    def in_game(self, canvas: np.ndarray) -> bool:
        if self.board_tpl is None:
            return True
        th, tw = self.board_tpl.shape[:2]
        roi = canvas[0:60, 40:200]
        if roi.shape[0] < th or roi.shape[1] < tw:
            return False
        return float(cv2.matchTemplate(roi, self.board_tpl, cv2.TM_CCOEFF_NORMED).max()) > 0.7

    # -- entry point --------------------------------------------------------

    def detect(self, canvas: np.ndarray) -> Observation:
        if canvas is None:
            return Observation(ok=False)
        if not self.in_game(canvas):
            return Observation(ok=False)
        gray = canvas[..., 1]
        cands = self._nms(self._match_glyphs(gray, "hand") + self._match_glyphs(gray, "table"))
        hits: list[CardHit] = []
        votes: dict[str, int] = {}
        for c in cands:
            score, x, y, w, h, rank, scale = c
            if rank == "JOKER":
                card = Card(self._joker_kind(canvas, c))
                wild = badge = False
            else:
                suit, wild = self._classify_pip(canvas, c)
                if suit is None and score < SURE_GLYPH:
                    continue  # a glyph-like shape without a suit pip is not a card corner
                card = Card(rank, suit)
                badge = self._level_badge(canvas, c)
                if badge or (wild and scale == "hand"):
                    votes[rank] = votes.get(rank, 0) + (3 if wild else 1)
            hits.append(CardHit(card, x, y, w, h, score, scale, wild, badge))
        hand = sorted((h for h in hits if h.scale == "hand"), key=lambda h: (h.x, h.y))
        table = [h for h in hits if h.scale == "table"]
        return Observation(
            ok=True,
            hand=hand,
            seats=self._assign_seats(table),
            passed=self._passes(canvas),
            level_votes=votes,
            hits=hits,
        )


# Where each seat's "不出" label appears (canvas coords, label centre).
PASS_CENTRES = {
    "top": (564, 118),
    "left": (176, 224),
    "right": (950, 224),
    "self": (560, 244),
}


def _largest_run(hits: list[CardHit]) -> list[CardHit]:
    if not hits:
        return hits
    runs: list[list[CardHit]] = [[hits[0]]]
    for h in hits[1:]:
        if h.x - runs[-1][-1].x <= TABLE_STRIDE * 1.6:
            runs[-1].append(h)
        else:
            runs.append([h])
    return max(runs, key=len)


def draw_observation(canvas: np.ndarray, obs: Observation) -> np.ndarray:
    """Debug overlay."""
    out = canvas.copy()
    colours = {"self": (0, 200, 255), "right": (255, 120, 0), "top": (0, 220, 0), "left": (255, 0, 255)}
    for h in obs.hand:
        cv2.rectangle(out, (h.x, h.y), (h.x + h.w, h.y + h.h), (0, 255, 255), 1)
        cv2.putText(out, str(h.card).replace("♠", "s").replace("♥", "h").replace("♣", "c").replace("♦", "d")
                    .replace("大王", "BJ").replace("小王", "SJ") + ("*" if h.wild else ""),
                    (h.x, h.y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)
    for seat, hs in obs.seats.items():
        for h in hs:
            cv2.rectangle(out, (h.x, h.y), (h.x + h.w, h.y + h.h), colours[seat], 2)
            cv2.putText(out, h.card.rank + (h.card.suit or "") + ("*" if h.wild else ""),
                        (h.x, h.y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.4, colours[seat], 1)
    for seat, p in obs.passed.items():
        if p:
            cx, cy = PASS_CENTRES[seat]
            cv2.putText(out, "PASS", (cx - 20, cy), cv2.FONT_HERSHEY_SIMPLEX, 0.6, colours[seat], 2)
    return out
