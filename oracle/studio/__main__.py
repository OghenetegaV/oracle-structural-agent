"""Oracle Studio — Launcher

Purpose:
    `python -m oracle.studio` starts the Studio server on this computer and opens it in the browser.
    `--no-browser` only starts the server; `--port` picks the port (default 8765, or the next free one).

Role in Oracle:
    Entry point used by "Launch Oracle.bat".

Dependencies:
    uvicorn; oracle.studio.server.

Status:
    Oracle Studio.
"""

from __future__ import annotations

import argparse
import json
import socket
import time
import urllib.request
import sys
import threading
import webbrowser


def _free_port(start: int) -> int:
    for port in range(start, start + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("No free port found for Oracle Studio.")


def _existing(port: int):
    """The status of an Oracle Studio already answering on this port, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:                                   # noqa: BLE001 - nothing (usable) there
        return None


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _replace_old(port: int, build: str) -> bool:
    """If a Studio is already running on `port`: True when it is up to date (just use it); otherwise ask it to
    stop and wait for the port. False when the port is (now) free for this process."""
    status = _existing(port)
    if status is None:
        return False
    if status.get("build") == build:
        return True
    print("An older Oracle Studio is running; replacing it with the current one...")
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/shutdown", data=b"", method="POST")
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:                                   # noqa: BLE001 - a very old Studio has no shutdown
        print("It could not be stopped automatically. Close its window; Studio will use another port for now.")
        return False
    for _ in range(40):
        if _port_free(port):
            break
        time.sleep(0.25)
    return False


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="python -m oracle.studio", description="Oracle Studio: AI-assisted structural GA.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        import uvicorn
        from .server import create_app
    except ImportError as exc:
        raise SystemExit(f"Oracle Studio needs its packages: pip install -r requirements.txt ({exc})")
    from .server import BUILD
    if _replace_old(args.port, BUILD):
        url = f"http://127.0.0.1:{args.port}/"
        print(f"Oracle Studio is already running at {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return
    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Oracle Studio is running at {url}")
    print("Keep this window open while you work. Close it (or press Ctrl+C) to stop Studio.")
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app = create_app()
    app.state.port = port
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main(sys.argv[1:])
