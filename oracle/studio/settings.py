"""Oracle Studio — Settings

Purpose:
    Saves the engineer's Anthropic API key to the local, gitignored `.env` file in the Oracle folder, after
    checking with Anthropic that the key works. Other lines in `.env` are kept as they are.

Role in Oracle:
    Studio's first-run set-up ("Connect Claude" on the home screen). The key is only ever read back by
    oracle.adapters.claude_client.get_api_key.

Dependencies:
    anthropic (for the check); standard library.

Consumers:
    oracle.studio.server.

Status:
    Oracle Studio.
"""

from __future__ import annotations

import re
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class KeyRejected(Exception):
    """The key is malformed or Anthropic does not accept it."""


def check_key(key: str, model: str) -> None:
    key = key.strip()
    if not re.fullmatch(r"sk-ant-[A-Za-z0-9_\-]{20,}", key):
        raise KeyRejected("That does not look like an Anthropic API key (they start with sk-ant-).")
    import anthropic
    try:
        anthropic.Anthropic(api_key=key, max_retries=1, timeout=20.0).models.retrieve(model)
    except anthropic.AuthenticationError as exc:
        raise KeyRejected("Anthropic did not accept that key. Check it at console.anthropic.com.") from exc
    except anthropic.PermissionDeniedError as exc:
        raise KeyRejected(f"That key cannot use {model}. Check the key's workspace at console.anthropic.com.") from exc
    except anthropic.APIConnectionError as exc:
        raise KeyRejected("Could not reach Anthropic to check the key. Check the internet connection.") from exc


def save_api_key(key: str, env_file: Path = ENV_FILE) -> None:
    key = key.strip()
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    out, done = [], False
    for line in lines:
        if re.match(r"\s*ANTHROPIC_API_KEY\s*=", line):
            if not done:
                out.append(f"ANTHROPIC_API_KEY={key}")
                done = True
            continue
        out.append(line)
    if not done:
        out.append(f"ANTHROPIC_API_KEY={key}")
    env_file.write_text("\n".join(out) + "\n", encoding="utf-8")
