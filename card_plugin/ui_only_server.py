#!/usr/bin/env python3
from __future__ import annotations

import argparse
import time
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent


class UIOnlyHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, directory: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(ROOT_DIR), **kwargs)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Serve card_plugin UI only (no recognizer, no screenshot capture).")
    ap.add_argument("--host", default="127.0.0.1", help="Host to bind.")
    ap.add_argument("--port", type=int, default=8788, help="Port to bind.")
    ap.add_argument("--open-browser", action="store_true", help="Open browser automatically.")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    server = ThreadingHTTPServer((args.host, args.port), partial(UIOnlyHandler, directory=str(ROOT_DIR)))
    url = f"http://{args.host}:{args.port}/?_v={int(time.time())}"
    print(f"[ui-only] serving card_plugin at: {url}", flush=True)
    if args.open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n[ui-only] stopping...", flush=True)
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
