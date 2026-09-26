"""Oracle — Claude API Client (thin wrapper)

Purpose:
    A small, self-contained wrapper around the `anthropic` SDK: reads the API key from the environment or
    the local `.env` file (read-only -- this module never writes to `.env`), sends one request, and
    retries once or twice with a corrective follow-up if the reply is not valid JSON (the single most
    common failure mode for structured model output, per the existing legacy `claude_ga_generator.py`
    pattern this mirrors).

Role in Oracle:
    An adapter, like `oracle.adapters.legacy_ga`: it depends on something outside oracle.core (here, the
    `anthropic` package and a network call) so nothing above it has to. It is imported only by other
    adapters (`claude_structural_provider.py`) and by the application layer; oracle.core and
    oracle.structural_intent's deterministic engine never import it and never require it to run.

Dependencies:
    anthropic (only if a key is configured; ImportError is reported clearly if the package is missing),
    standard library.

Consumers:
    oracle.adapters.claude_structural_provider, oracle.application.chat.

Status:
    Phase 4C (AI-backed structural proposals and chat).

Migration/Notes:
    No API key is required anywhere else in Oracle: every call site here is optional, and a missing key
    raises ClaudeUnavailable, which callers catch and fall back on (or report plainly in the chat).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Optional

_ENV_FILE = Path(__file__).resolve().parent.parent.parent / ".env"
MODEL = "claude-sonnet-5"


class ClaudeUnavailable(Exception):
    """No API key is configured, or the `anthropic` package is not installed."""


def _read_env_file() -> dict:
    values = {}
    if _ENV_FILE.exists():
        for line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def get_api_key() -> Optional[str]:
    """ANTHROPIC_API_KEY from the environment, else the local .env file (read-only), else None."""
    return os.environ.get("ANTHROPIC_API_KEY") or _read_env_file().get("ANTHROPIC_API_KEY")


def available() -> bool:
    return bool(get_api_key())


def _extract_json(text: str) -> dict:
    """Claude was asked for JSON only; this tolerates the odd stray code fence or sentence around it."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"```\s*$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


def call_claude_json(system: str, user: str, *, max_tokens: int = 8000, max_attempts: int = 3, timeout: float = 120.0) -> dict:
    """One request, expecting a JSON object back. Retries with a corrective follow-up (in the same
    conversation) if the reply does not parse; raises RuntimeError only after every attempt fails, and
    ClaudeUnavailable if there is no key or the SDK is missing. Never logs the key or the raw prompt
    content beyond what the caller already has in the project."""
    key = get_api_key()
    if not key:
        raise ClaudeUnavailable("No ANTHROPIC_API_KEY is configured (environment or .env).")
    try:
        import anthropic
    except ImportError as exc:
        raise ClaudeUnavailable(f"The anthropic package is not installed: {exc}") from exc

    client = anthropic.Anthropic(api_key=key, timeout=timeout)
    messages = [{"role": "user", "content": user}]
    last_error = ""
    for attempt in range(1, max_attempts + 1):
        try:
            message = client.messages.create(model=MODEL, max_tokens=max_tokens, system=system, messages=messages)
        except Exception as exc:  # noqa: BLE001 - any SDK/network failure is reported the same way
            raise RuntimeError(f"Could not reach Claude: {exc}") from exc
        text = next((b.text for b in message.content if hasattr(b, "text") and b.text), None)
        if not text:
            last_error = f"empty reply (stop_reason={message.stop_reason!r})"
            messages += [{"role": "assistant", "content": "(empty reply)"},
                        {"role": "user", "content": "That reply had no content. Please resend the complete JSON object, nothing else."}]
            continue
        try:
            return _extract_json(text)
        except json.JSONDecodeError as exc:
            last_error = f"invalid JSON: {exc}"
            messages += [{"role": "assistant", "content": text},
                        {"role": "user", "content": "That was not valid JSON. Reply again with ONLY the JSON object, no other text."}]
    raise RuntimeError(f"Claude did not return valid JSON after {max_attempts} attempt(s): {last_error}")


def call_claude_text(system: str, user: str, *, max_tokens: int = 1200, timeout: float = 60.0) -> str:
    """One request, expecting plain text back (for the free-form 'Ask Oracle' chat, not a structured
    proposal). Raises the same exceptions as call_claude_json."""
    key = get_api_key()
    if not key:
        raise ClaudeUnavailable("No ANTHROPIC_API_KEY is configured (environment or .env).")
    try:
        import anthropic
    except ImportError as exc:
        raise ClaudeUnavailable(f"The anthropic package is not installed: {exc}") from exc

    client = anthropic.Anthropic(api_key=key, timeout=timeout)
    try:
        message = client.messages.create(model=MODEL, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": user}])
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Could not reach Claude: {exc}") from exc
    text = next((b.text for b in message.content if hasattr(b, "text") and b.text), None)
    return text or "(Claude returned no text.)"
