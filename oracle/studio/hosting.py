"""Oracle Studio — hosted (web) mode

Purpose:
    What changes when Studio is served on the internet rather than on the engineer's own PC:
      - every visitor gets a session (a cookie) with their own State, project folder and uploads, under
        ORACLE_WORK_DIR/<session>/, so no visitor sees another's drawings;
      - an access code (ORACLE_ACCESS_CODE), when set, is needed before anything else works, so only the people
        it is given to can spend the server's Claude credit;
      - sessions untouched for ORACLE_KEEP_DAYS days (default 7) are deleted with all their files.

    StateProxy stands where Studio's single State stands on the desktop: the server's code is unchanged, and
    each request (and each background job it starts) sees its own visitor's State through a context variable.

Role in Oracle:
    Used by oracle.studio.server.create_app(hosted=True) and oracle.studio.web_main (the hosted launcher).
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "samples"
COOKIE, ACCESS_COOKIE = "oracle_sid", "oracle_access"
_SID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
current: contextvars.ContextVar = contextvars.ContextVar("oracle_state", default=None)


def work_dir() -> Path:
    return Path(os.environ.get("ORACLE_WORK_DIR") or (ROOT / "workspaces"))


def keep_days() -> float:
    try:
        return float(os.environ.get("ORACLE_KEEP_DAYS", "7"))
    except ValueError:
        return 7.0


def access_code() -> str:
    return os.environ.get("ORACLE_ACCESS_CODE", "").strip()


def access_token(code: str) -> str:
    """What the access cookie holds: a keyed hash of the code (the code itself never goes in a cookie)."""
    secret = os.environ.get("ORACLE_SECRET") or access_code()
    return hmac.new(secret.encode(), ("oracle-access:" + code).encode(), hashlib.sha256).hexdigest()


def has_access(cookie: Optional[str]) -> bool:
    code = access_code()
    if not code:
        return True
    return bool(cookie) and hmac.compare_digest(cookie, access_token(code))


def check_code(given: str) -> bool:
    code = access_code()
    return bool(code) and hmac.compare_digest(given.strip().encode(), code.encode())


class Sessions:
    """The visitors' States, created on first use, each with its own folder."""

    def __init__(self, make_state):
        self.make_state = make_state
        self.states: dict = {}
        self.lock = threading.Lock()

    def new_id(self) -> str:
        return secrets.token_urlsafe(18)

    def get(self, sid: str):
        if not _SID.match(sid or ""):
            raise ValueError("bad session")
        with self.lock:
            st = self.states.get(sid)
            if st is None:
                home = work_dir() / sid
                st = self.make_state()
                st.home = home / "projects"
                st.uploads = home / "uploads"
                st.sid = sid
                self.states[sid] = st
            st.seen = time.time()
            folder = work_dir() / sid
            folder.mkdir(parents=True, exist_ok=True)
            (folder / ".seen").write_text(str(int(st.seen)))
            return st

    def sweep(self) -> list:
        """Delete the sessions (in memory and on disk) untouched for longer than keep_days()."""
        cutoff = time.time() - keep_days() * 86400
        gone = []
        root = work_dir()
        if not root.exists():
            return gone
        for folder in root.iterdir():
            if not folder.is_dir():
                continue
            seen_file = folder / ".seen"
            try:
                seen = float(seen_file.read_text()) if seen_file.exists() else folder.stat().st_mtime
            except (OSError, ValueError):
                seen = folder.stat().st_mtime
            if seen < cutoff:
                with self.lock:
                    st = self.states.pop(folder.name, None)
                    agent = getattr(st, "agent", None) if st else None
                    if agent is not None:
                        agent.stop()
                shutil.rmtree(folder, ignore_errors=True)
                gone.append(folder.name)
        return gone

    def start_sweeper(self, every_s: float = 3600.0) -> None:
        def loop():
            while True:
                try:
                    self.sweep()
                except Exception:                   # noqa: BLE001 - the sweeper must not die
                    pass
                time.sleep(every_s)
        threading.Thread(target=loop, daemon=True).start()


class StateProxy:
    """Looks like a State; every attribute is the current visitor's (set per request from the session cookie)."""

    def __init__(self, sessions: Sessions):
        object.__setattr__(self, "_sessions", sessions)

    def _real(self):
        st = current.get()
        if st is None:
            raise RuntimeError("No visitor session for this request.")
        return st

    def __getattr__(self, name):
        return getattr(self._real(), name)

    def __setattr__(self, name, value):
        setattr(self._real(), name, value)


def samples() -> list:
    """The sample drawings offered to every visitor (shipped with the app, copied into the session when opened)."""
    if not SAMPLES.exists():
        return []
    return sorted(f for f in SAMPLES.iterdir() if f.is_file() and f.suffix.lower() == ".dxf")
