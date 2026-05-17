#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import queue
import subprocess
import sys
import threading
import time
import webbrowser
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse


ROOT_DIR = Path(__file__).resolve().parent.parent
PLUGIN_DIR = ROOT_DIR / "card_plugin"
REALTIME_SCRIPT = ROOT_DIR / "realtime_card_events.py"
VALID_MAIN_RANKS = {"2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"}
BASE_RANK_ORDER_DESC = ["A", "K", "Q", "J", "10", "9", "8", "7", "6", "5", "4", "3", "2"]
SEAT_TO_WEB_PLAYER = {
    "left": "up",
    "top": "partner",
    "right": "down",
    "self": "self",
}


def normalize_rank_text(text: Any) -> str:
    s = str(text or "").strip().upper()
    if s == "T":
        return "10"
    if s == "1":
        return "A"
    if s == "JOKER":
        return "BLACK_JOKER"
    return s


def card_token_power(token: str, main_rank: str) -> tuple[int, int]:
    if token == "X":
        return (5, 0)
    if token == "Y":
        return (4, 0)
    if token == "H":
        return (3, 0)
    if token == main_rank:
        return (2, 0)
    if token in BASE_RANK_ORDER_DESC:
        # Smaller index means stronger rank in BASE_RANK_ORDER_DESC.
        return (1, -BASE_RANK_ORDER_DESC.index(token))
    return (0, 0)


def cards_to_quick_text(cards: List[Dict[str, Any]], main_rank: str = "", sort_by_power: bool = False) -> str:
    out: List[str] = []
    for card in cards:
        rank = normalize_rank_text(card.get("rank", ""))
        wildcard = bool(card.get("wildcard", False))
        if wildcard:
            out.append("H")
            continue
        if rank == "RED_JOKER":
            out.append("X")
            continue
        if rank in {"BLACK_JOKER", "JOKER"}:
            out.append("Y")
            continue
        if rank in VALID_MAIN_RANKS:
            out.append(rank)
    if sort_by_power:
        norm_main = normalize_rank_text(main_rank)
        out.sort(key=lambda t: card_token_power(t, norm_main), reverse=True)
    return "".join(out)


class EventHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: List[queue.Queue[dict[str, Any]]] = []

    def register(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=2048)
        with self._lock:
            self._clients.append(q)
        return q

    def unregister(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    def publish(self, payload: dict[str, Any]) -> None:
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    continue


class BridgeState:
    def __init__(self, recognizer_cmd: List[str]) -> None:
        self._lock = threading.Lock()
        self._next_seq = 1
        self._events: List[dict[str, Any]] = []
        self._recognizer_cmd = recognizer_cmd
        self._seen_source_ids: set[str] = set()
        self._last_warning = ""
        self.hub = EventHub()

    def _next(self) -> int:
        seq = self._next_seq
        self._next_seq += 1
        return seq

    def _append_event(self, payload: dict[str, Any]) -> None:
        with self._lock:
            payload["seq"] = self._next()
            self._events.append(payload)
            if len(self._events) > 5000:
                self._events = self._events[-5000:]
        self.hub.publish(payload)

    def note_warning(self, message: str) -> None:
        with self._lock:
            self._last_warning = message
        self._append_event({"kind": "warning", "message": message})

    def add_recognizer_event(self, raw: Dict[str, Any]) -> None:
        src_id = str(raw.get("event_id", ""))
        if src_id:
            with self._lock:
                if src_id in self._seen_source_ids:
                    return
                self._seen_source_ids.add(src_id)
        etype = str(raw.get("type", ""))
        if etype == "init_hand":
            rank = normalize_rank_text(raw.get("trump_rank", ""))
            if rank not in VALID_MAIN_RANKS:
                self.note_warning(
                    f"收到 init_hand 但主牌为空或非法（trump_rank={raw.get('trump_rank', '')}），已等待下一次 init_hand。"
                )
                return
            cards = raw.get("cards") or []
            if not isinstance(cards, list):
                cards = []
            if len(cards) != 27:
                self.note_warning(
                    f"收到 init_hand 但手牌数={len(cards)}（期望27），已忽略本次自动开始。"
                )
                return
            hand_quick = cards_to_quick_text(cards, main_rank=rank, sort_by_power=True)
            self._append_event(
                {
                    "kind": "init",
                    "mainRank": rank,
                    "handQuick": hand_quick,
                    "raw": raw,
                }
            )
            return

        if etype == "play":
            seat = str(raw.get("player", ""))
            web_player = SEAT_TO_WEB_PLAYER.get(seat, "")
            if not web_player:
                return
            cards = raw.get("cards") or []
            if not isinstance(cards, list):
                cards = []
            play_text = cards_to_quick_text(cards)
            if not play_text:
                return
            self._append_event(
                {
                    "kind": "play",
                    "player": web_player,
                    "cardsText": play_text,
                    "raw": raw,
                }
            )
            return

        if etype == "clear":
            # 网页计牌不需要 clear 事件，忽略。
            return

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "recognizer_cmd": self._recognizer_cmd,
                "events": list(self._events),
                "next_seq": self._next_seq,
                "warning": self._last_warning,
            }

    def events_after(self, seq: int) -> List[dict[str, Any]]:
        with self._lock:
            return [e for e in self._events if int(e.get("seq", 0)) > seq]


class BridgeHandler(SimpleHTTPRequestHandler):
    server: "BridgeHTTPServer"

    def __init__(self, *args: Any, directory: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(PLUGIN_DIR), **kwargs)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            return self._handle_state()
        if parsed.path == "/api/events":
            return self._handle_events(parsed.query)
        if parsed.path == "/api/health":
            return self._handle_health()
        return super().do_GET()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/control/recognizer":
            return self._handle_control_recognizer()
        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def _write_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_health(self) -> None:
        proc = self.server.recognizer_process
        alive = proc is not None and proc.poll() is None
        self._write_json({"ok": True, "recognizer_alive": alive})

    def _handle_state(self) -> None:
        self._write_json(self.server.state.snapshot())

    def _handle_control_recognizer(self) -> None:
        try:
            content_len = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            content_len = 0
        body = b""
        if content_len > 0:
            body = self.rfile.read(content_len)
        try:
            payload = json.loads(body.decode("utf-8") or "{}")
        except Exception:
            payload = {}
        action = str(payload.get("action", "")).strip().lower()
        if action != "stop":
            return self._write_json(
                {"ok": False, "error": "unsupported_action", "hint": "use action=stop"},
                status=HTTPStatus.BAD_REQUEST,
            )

        stopped = self.server.stop_recognizer()
        proc = self.server.recognizer_process
        alive = proc is not None and proc.poll() is None
        self._write_json(
            {
                "ok": True,
                "action": "stop",
                "stopped": stopped,
                "recognizer_alive": alive,
            }
        )

    def _send_sse(self, payload: dict[str, Any]) -> None:
        seq = int(payload.get("seq", 0))
        data = json.dumps(payload, ensure_ascii=False)
        chunk = f"id: {seq}\nevent: bridge\ndata: {data}\n\n".encode("utf-8")
        self.wfile.write(chunk)
        self.wfile.flush()

    def _handle_events(self, query: str) -> None:
        params = parse_qs(query, keep_blank_values=False)
        since_q = params.get("since", ["0"])[0]
        try:
            since = int(since_q)
        except ValueError:
            since = 0

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        backlog = self.server.state.events_after(since)
        for event in backlog:
            self._send_sse(event)

        q = self.server.state.hub.register()
        try:
            while True:
                try:
                    payload = q.get(timeout=20.0)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                if int(payload.get("seq", 0)) <= since:
                    continue
                self._send_sse(payload)
                since = int(payload.get("seq", 0))
        except (BrokenPipeError, ConnectionResetError):
            return
        finally:
            self.server.state.hub.unregister(q)


class BridgeHTTPServer(ThreadingHTTPServer):
    def __init__(self, server_address: tuple[str, int], state: BridgeState):
        self.state = state
        self.recognizer_process: Optional[subprocess.Popen[str]] = None
        self._proc_lock = threading.Lock()
        super().__init__(server_address, partial(BridgeHandler, directory=str(PLUGIN_DIR)))

    def stop_recognizer(self) -> bool:
        with self._proc_lock:
            proc = self.recognizer_process
            if proc is None:
                return False
            if proc.poll() is not None:
                return False
            proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        return True


def tail_jsonl_events(
    state: BridgeState,
    jsonl_path: Path,
    stop_flag: threading.Event,
    process_holder: BridgeHTTPServer,
) -> threading.Thread:
    def runner() -> None:
        offset = 0
        while not stop_flag.is_set():
            if not jsonl_path.exists():
                stop_flag.wait(0.15)
                proc = process_holder.recognizer_process
                if proc is not None and proc.poll() is not None:
                    return
                continue
            try:
                with jsonl_path.open("r", encoding="utf-8", errors="replace") as f:
                    f.seek(offset)
                    while not stop_flag.is_set():
                        line = f.readline()
                        if not line:
                            offset = f.tell()
                            proc = process_holder.recognizer_process
                            if proc is not None and proc.poll() is not None:
                                return
                            stop_flag.wait(0.15)
                            continue
                        text = line.strip()
                        if not text:
                            continue
                        try:
                            payload = json.loads(text)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(payload, dict):
                            state.add_recognizer_event(payload)
            except FileNotFoundError:
                continue

    t = threading.Thread(target=runner, name="tail-jsonl-events", daemon=True)
    t.start()
    return t


def start_recognizer(
    state: BridgeState,
    recognizer_cmd: List[str],
    process_holder: BridgeHTTPServer,
    stop_flag: threading.Event,
) -> threading.Thread:
    def runner() -> None:
        proc = subprocess.Popen(
            recognizer_cmd,
            cwd=str(ROOT_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        process_holder.recognizer_process = proc
        if proc.stdout is None:
            return
        for line in proc.stdout:
            text = line.strip()
            if text:
                print(f"[recognizer] {text}", flush=True)
        ret = proc.wait()
        stop_flag.set()
        state.note_warning(f"识别进程已退出，退出码={ret}")

    t = threading.Thread(target=runner, name="recognizer-bridge", daemon=True)
    t.start()
    return t


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Bridge realtime_card_events.py to card_plugin web UI (auto init + auto play feed)."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bridge server host.")
    parser.add_argument("--port", type=int, default=8788, help="Bridge server port.")
    parser.add_argument("--open-browser", action="store_true", help="Open browser automatically.")
    parser.add_argument(
        "--open-path",
        default="/",
        help="Page path to open, default '/'.",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python executable used to launch realtime_card_events.py.",
    )
    args, passthrough = parser.parse_known_args()
    args.passthrough = passthrough
    return args


def build_recognizer_cmd(args: argparse.Namespace, jsonl_path: Path) -> List[str]:
    cmd = [
        args.python,
        str(REALTIME_SCRIPT),
        "--jsonl",
        str(jsonl_path),
        "--detail-log",
        "-",
        "--simple-log",
        "-",
    ]
    cmd.extend(args.passthrough)
    return cmd


def main() -> None:
    args = parse_args()
    # Keep bridge jsonl outside replay/, because realtime_card_events.py may run
    # with --clear-replay and delete everything under replay/ on startup.
    jsonl_path = ROOT_DIR / "tmp_seq" / "bridge_events_live.jsonl"
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    jsonl_path.write_text("", encoding="utf-8")

    recognizer_cmd = build_recognizer_cmd(args, jsonl_path)
    state = BridgeState(recognizer_cmd=recognizer_cmd)
    server = BridgeHTTPServer((args.host, args.port), state)
    stop_flag = threading.Event()
    start_recognizer(state, recognizer_cmd, server, stop_flag)
    tail_jsonl_events(state, jsonl_path, stop_flag, server)

    open_suffix = f"_v={int(time.time())}"
    if "?" in args.open_path:
        open_path = f"{args.open_path}&{open_suffix}"
    else:
        open_path = f"{args.open_path}?{open_suffix}"
    url = f"http://{args.host}:{args.port}{open_path}"
    print(f"[bridge] serving card_plugin at: {url}", flush=True)
    print("[bridge] waiting for recognizer events...", flush=True)
    if args.open_browser:
        webbrowser.open(url)

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n[bridge] stopping...", flush=True)
    finally:
        stop_flag.set()
        server.shutdown()
        proc = server.recognizer_process
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
