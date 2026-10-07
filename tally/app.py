"""Desktop app: a floating, always-on-top panel that is invisible to screen capture.

    python -m tally                       # live: find the 大掼蛋 window and count
    python -m tally --replay shots        # replay frames saved with --save-frames
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PySide6.QtCore import QObject, QPoint, QRect, QSettings, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication, QIcon
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from . import capture
from .session import Session
from .vision import Detector, Observation, normalise_frame

UI_DIR = Path(__file__).resolve().parent / "ui"
APP_TITLE = "Tally 记牌助手"
SIZES = {"panel": (440, 780), "strip": (900, 62)}
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Tally"


# --------------------------------------------------------------------------- worker


class Worker(QThread):
    """Capture → recognise → track, off the UI thread."""

    tick = Signal(str, str, object)   # status state, status text, game window rect (physical px) or None

    def __init__(self, session: Session, args: argparse.Namespace, own_hwnd: int) -> None:
        super().__init__()
        self.session = session
        self.args = args
        self.own_hwnd = own_hwnd
        self.running = True
        self.detector = Detector()

    def frames(self):
        if self.args.replay:
            files = sorted(Path(self.args.replay).glob("*.png"))
            files = files[self.args.replay_start : self.args.replay_end or None]
            for f in files:
                img = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_COLOR)
                yield img, None, f.stem
            return
        cap = capture.GameCapture(method=self.args.capture, exclude=(self.own_hwnd,))
        while True:
            img, win = cap.grab()
            yield img, win, cap.active_method

    def run(self) -> None:
        period = 1.0 / max(0.5, self.args.fps)
        save_dir = Path(self.args.save_frames) if self.args.save_frames else None
        if save_dir:
            save_dir.mkdir(parents=True, exist_ok=True)
        n = 0
        last_state = None
        fps_t, fps_n, fps = time.time(), 0, 0.0
        for img, win, tag in self.frames():
            if not self.running:
                return
            t0 = time.time()
            rect = win.rect if win else None
            if img is None:
                state, text = "nowindow", "没找到「大掼蛋」窗口"
                obs = None
            else:
                obs = self.detector.detect(normalise_frame(img))
                self.session.feed(obs, t0)
                if self.args.replay:
                    state, text = "replay", f"回放 {tag}"
                elif obs.ok:
                    state, text = "live", f"识别中 · {fps:.0f} fps"
                else:
                    state, text = "offtable", "游戏不在牌桌画面"
                if save_dir and obs is not None and (obs.ok or n % 10 == 0):
                    cv2.imencode(".png", img)[1].tofile(str(save_dir / f"frame_{n:06d}.png"))
            n += 1
            fps_n += 1
            if time.time() - fps_t >= 2:
                fps, fps_n, fps_t = fps_n / (time.time() - fps_t), 0, time.time()
            self.tick.emit(state, text, rect)
            last_state = state
            dt = time.time() - t0
            time.sleep(max(0.0, period - dt) if last_state != "nowindow" else 1.0)
        if self.args.replay:
            self.tick.emit("replay", "回放结束", None)

    def stop(self) -> None:
        self.running = False


# --------------------------------------------------------------------------- bridge


class Bridge(QObject):
    state = Signal(str)

    def __init__(self, owner: "Overlay") -> None:
        super().__init__()
        self.owner = owner

    @Slot(str)
    def command(self, msg: str) -> None:
        try:
            self.owner.on_command(json.loads(msg))
        except Exception as e:  # never let a UI command kill the app
            print("command error:", e, file=sys.stderr)


# --------------------------------------------------------------------------- window


class Overlay(QWidget):
    def __init__(self, args: argparse.Namespace) -> None:
        super().__init__()
        self.args = args
        self.settings = QSettings("Tally", "Tally")
        self.mode = self.settings.value("mode", "panel")
        self.docked = self.settings.value("docked", "true") == "true"
        self.exclude = (self.settings.value("exclude", "true") == "true") and not args.no_exclude
        self.opacity = float(self.settings.value("opacity", 0.94))
        self.status = ("off", "启动中…")
        self.game_rect: Optional[tuple] = None
        self.last_push = ""

        self.setWindowTitle(APP_TITLE)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        icon = UI_DIR / "icon.png"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))

        self.view = QWebEngineView(self)
        self.view.page().setBackgroundColor(QColor(0, 0, 0, 0))
        s = self.view.settings()
        s.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        self.view.setContextMenuPolicy(Qt.NoContextMenu)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)

        self.bridge = Bridge(self)
        self.channel = QWebChannel(self)
        self.channel.registerObject("bridge", self.bridge)
        self.view.page().setWebChannel(self.channel)
        self.view.load(QUrl.fromLocalFile(str(UI_DIR / "index.html")))

        self.restore_geometry()

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.session = Session(log_path=DATA_DIR / "events.jsonl" if not args.replay else None)

        self.push_timer = QTimer(self)
        self.push_timer.timeout.connect(self.push)
        self.push_timer.start(250)

    # -- lifecycle -----------------------------------------------------------

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if not hasattr(self, "worker"):
            self.apply_exclusion()
            self.worker = Worker(self.session, self.args, int(self.winId()))
            self.worker.tick.connect(self.on_tick)
            self.worker.start()

    def closeEvent(self, e) -> None:
        self.save_geometry()
        if hasattr(self, "worker"):
            self.worker.stop()
            self.worker.wait(2000)
        super().closeEvent(e)

    def apply_exclusion(self) -> None:
        ok = capture.exclude_from_capture(int(self.winId()), self.exclude)
        if self.exclude and not ok:
            print("warning: could not exclude window from capture", file=sys.stderr)

    # -- geometry -----------------------------------------------------------------

    def restore_geometry(self) -> None:
        w, h = SIZES[self.mode]
        if self.mode == "panel":
            w = int(self.settings.value("panel_w", w))
            h = int(self.settings.value("panel_h", h))
        self.resize(w, h)
        pos = self.settings.value(f"pos_{self.mode}")
        if isinstance(pos, QPoint):
            self.move(pos)
        else:
            scr = QGuiApplication.primaryScreen().availableGeometry()
            self.move(scr.right() - w - 20, scr.top() + 40)

    def save_geometry(self) -> None:
        self.settings.setValue(f"pos_{self.mode}", self.pos())
        if self.mode == "panel":
            self.settings.setValue("panel_w", self.width())
            self.settings.setValue("panel_h", self.height())
        self.settings.setValue("mode", self.mode)
        self.settings.setValue("docked", "true" if self.docked else "false")
        self.settings.setValue("exclude", "true" if self.exclude else "false")
        self.settings.setValue("opacity", self.opacity)

    def dock(self) -> None:
        """Follow the game window: the panel sits beside it, the strip over its title bar."""
        if not self.docked or not self.game_rect:
            return
        dpr = self.devicePixelRatioF() or 1.0
        gx0, gy0, gx1, gy1 = (v / dpr for v in self.game_rect)
        screen = QGuiApplication.screenAt(QPoint(int(gx0 + 10), int(gy0 + 10))) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        if self.mode == "strip":
            w = int(min(SIZES["strip"][0], max(560, (gx1 - gx0) - 300)))
            h = SIZES["strip"][1]
            target = QRect(int(gx0 + 52), int(gy0) + 2, w, h)
        else:
            w, h = self.width(), self.height()
            h = min(h, area.height())
            if gx1 + w <= area.right() + 6:
                x = gx1 - 4
            elif gx0 - w >= area.left() - 6:
                x = gx0 - w + 4
            else:
                x = area.right() - w
            y = max(area.top(), min(int(gy0) - 6, area.bottom() - h))
            target = QRect(int(x), int(y), w, h)
        if self.geometry() != target:
            self.setGeometry(target)

    # -- data flow ---------------------------------------------------------------

    @Slot(str, str, object)
    def on_tick(self, state: str, text: str, rect) -> None:
        self.status = (state, text)
        if rect and rect != self.game_rect:
            self.game_rect = rect
            self.dock()

    def push(self) -> None:
        payload = {
            "status": {"state": self.status[0], "text": self.status[1]},
            "view": {"mode": self.mode, "docked": self.docked, "exclude": self.exclude, "opacity": self.opacity},
            "snap": self.session.snapshot(),
        }
        msg = json.dumps(payload, ensure_ascii=False)
        if msg != self.last_push:
            self.last_push = msg
            self.bridge.state.emit(msg)

    # -- commands from the page ------------------------------------------------------

    def on_command(self, c: dict) -> None:
        cmd = c.get("cmd")
        handle = self.windowHandle()
        if cmd == "ready":
            self.last_push = ""
            self.push()
        elif cmd == "drag" and handle:
            self.docked = False
            handle.startSystemMove()
        elif cmd == "resize" and handle:
            self.docked = False
            handle.startSystemResize(Qt.RightEdge | Qt.BottomEdge)
        elif cmd == "close":
            self.close()
        elif cmd == "mode":
            self.save_geometry()
            self.mode = "strip" if self.mode == "panel" else "panel"
            self.restore_geometry()
            self.dock()
        elif cmd == "dock":
            self.docked = not self.docked
            self.dock()
        elif cmd == "exclude":
            self.exclude = not self.exclude
            self.apply_exclusion()
        elif cmd == "opacity":
            self.opacity = float(c.get("value", 0.94))
        elif cmd == "level":
            self.session.set_level(c.get("value"))
        elif cmd == "toggle_play":
            self.session.toggle_play(int(c["id"]))
        elif cmd == "new_game":
            self.session.new_game()
        self.save_geometry()
        self.last_push = ""
        self.push()


# --------------------------------------------------------------------------- main


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="tally", description="掼蛋记牌助手")
    ap.add_argument("--fps", type=float, default=6.0, help="capture rate (frames per second)")
    ap.add_argument("--capture", choices=("auto", "window", "screen"), default="auto")
    ap.add_argument("--replay", default="", help="replay a directory of saved frames instead of capturing")
    ap.add_argument("--replay-start", type=int, default=0)
    ap.add_argument("--replay-end", type=int, default=0)
    ap.add_argument("--save-frames", default="", help="save captured frames here (for bug reports)")
    ap.add_argument("--no-exclude", action="store_true", help="let screenshots see this window")
    ap.add_argument("--screenshot", default="", help="dev: save a picture of the window and exit")
    ap.add_argument("--screenshot-after", type=float, default=6.0)
    ap.add_argument("--mode", choices=("panel", "strip"), default="")
    return ap.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-logging")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Tally")
    win = Overlay(args)
    if args.mode:
        win.mode = args.mode
        win.restore_geometry()
    win.show()
    if args.screenshot:
        def shot():
            win.view.grab().save(args.screenshot)
            win.close()
        QTimer.singleShot(int(args.screenshot_after * 1000), shot)
    sys.exit(app.exec())
