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
import socket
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
    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"Oracle Studio is running at {url}")
    print("Keep this window open while you work. Close it (or press Ctrl+C) to stop Studio.")
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main(sys.argv[1:])
