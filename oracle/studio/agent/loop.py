"""Oracle Agent — the run

Purpose:
    One agent run on an open Studio project: Claude (claude-opus-5-5) is given the engineer's brief and Studio's
    tools (oracle.studio.agent.tools) and works through the project, pausing whenever it asks the engineer
    something. The run keeps a timeline of events (Claude's reasoning summaries, each tool call and its result, the
    questions and answers, the final report) that the Agent page polls.

    - The conversation is append-only: every response's content goes back unchanged (thinking blocks included), so
      Claude's earlier reasoning stays valid across turns.
    - The system prompt and tools are a stable prefix, cached (top-level automatic caching moves the breakpoint
      forward each turn).
    - A run stops at a spending cap (ORACLE_RUN_CAP_USD, default 8) and a turn limit, and can be stopped by the
      engineer at any time.

Role in Oracle:
    The agent version of Studio. The engine work stays in Studio's modules; this only decides what to do next.

Consumers:
    oracle.studio.server (/api/agent/*), tests (with a fake client).
"""

from __future__ import annotations

import json
import os
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Callable, Optional

from ..ai import AIError, AIUnavailable
from .tools import LABELS, TOOLS, ToolError, Toolbox

MODEL = "claude-opus-5-5"
EFFORT = "high"
PROMPT = (Path(__file__).resolve().parent / "prompt.md").read_text(encoding="utf-8")
MAX_TURNS = 80
# USD per million tokens, claude-opus-5-5: input, output, cache write (5 min), cache read
PRICE = {"in": 4.0, "out": 20.0, "write": 5.0, "read": 0.20}


def run_cap() -> float:
    try:
        return float(os.environ.get("ORACLE_RUN_CAP_USD", "8"))
    except ValueError:
        return 8.0


class Stopped(Exception):
    pass


class AgentRun:
    """A run in progress (or finished). Thread-safe enough for one writer (the run's thread) and polling readers."""

    def __init__(self, project, lock, brief: str, autonomy: str = "ask", client=None,
                 on_change: Callable = lambda: None, save_dir: Optional[Path] = None):
        self.id = uuid.uuid4().hex[:10]
        self.project, self.lock, self.brief = project, lock, brief
        self.autonomy = autonomy if autonomy in ("ask", "defaults") else "ask"
        self.client, self.on_change, self.save_dir = client, on_change, save_dir
        self.state = "running"                  # running | waiting | done | error | stopped
        self.events: list = []
        self.version = 0
        self.cost = 0.0
        self.usage = {"in": 0, "out": 0, "write": 0, "read": 0}
        self.report: Optional[str] = None
        self.error: Optional[str] = None
        self.started = time.time()
        self.finished: Optional[float] = None
        self._answer: Optional[str] = None
        self._answered = threading.Event()
        self._stop = False
        self.messages: list = []
        self._thread: Optional[threading.Thread] = None

    # --- the timeline ---------------------------------------------------------------------------------------------

    def _event(self, t: str, **data) -> dict:
        ev = {"n": len(self.events), "t": t, "at": round(time.time() - self.started, 1), **data}
        self.events.append(ev)
        self._touch()
        return ev

    def _touch(self) -> None:
        self.version += 1

    def snapshot(self) -> dict:
        return {"id": self.id, "state": self.state, "demo": bool(getattr(self.client, "demo", False)), "version": self.version, "brief": self.brief, "autonomy": self.autonomy,
                "events": self.events, "cost_usd": round(self.cost, 2), "cap_usd": run_cap(), "report": self.report,
                "error": self.error, "elapsed": round((self.finished or time.time()) - self.started),
                "question": next((e for e in reversed(self.events) if e["t"] == "question" and e.get("answer") is None
                                  and self.state == "waiting"), None)}

    def save(self) -> None:
        if self.save_dir is None:
            return
        try:
            self.save_dir.mkdir(parents=True, exist_ok=True)
            stem = self.project.sheet.source.stem
            (self.save_dir / f"{stem}.agent.json").write_text(json.dumps(self.snapshot(), default=str), encoding="utf-8")
            if self.report:
                (self.save_dir / "exports").mkdir(exist_ok=True)
                (self.save_dir / "exports" / f"{stem} - agent report.md").write_text(self.report, encoding="utf-8")
        except OSError:
            pass

    # --- control ---------------------------------------------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._main, daemon=True)
        self._thread.start()

    def answer(self, text: str) -> None:
        if self.state != "waiting":
            raise ValueError("The agent is not waiting for an answer.")
        self._answer = str(text).strip()[:2000]
        self._answered.set()

    def stop(self) -> None:
        self._stop = True
        self._answered.set()

    # --- the engineer's answers ------------------------------------------------------------------------------------

    def _ask(self, question: str, why: str, options: list) -> str:
        ev = self._event("question", question=question, why=why, options=options, answer=None)
        if self.autonomy == "defaults" and options:
            ev["answer"], ev["default"] = options[0]["label"], True
            self._touch()
            return f"(default) {options[0]['label']}"
        self.state = "waiting"
        self._answered.clear()
        self._touch()
        self.save()
        self._answered.wait(timeout=6 * 3600)
        if self._stop or self._answer is None:
            raise Stopped()
        ev["answer"], self._answer = self._answer, None
        self.state = "running"
        self._touch()
        return ev["answer"]

    # --- the loop --------------------------------------------------------------------------------------------------

    def _client(self):
        if self.client is not None:
            return self.client
        from oracle.adapters.claude_client import get_api_key
        key = get_api_key()
        if not key:
            raise AIUnavailable("No Anthropic API key is set on this server.")
        import anthropic
        self.client = anthropic.Anthropic(api_key=key)
        return self.client

    def _main(self) -> None:
        try:
            self._loop()
            self.state = "done"
        except Stopped:
            self.state = "stopped"
            self._event("note", text="Stopped.")
        except (AIUnavailable, AIError) as exc:
            self.state, self.error = "error", str(exc)
            self._event("error", text=str(exc))
        except Exception as exc:                            # noqa: BLE001 - shown on the page, logged here
            traceback.print_exc()
            self.state, self.error = "error", f"Something went wrong: {exc}"
            self._event("error", text=self.error)
        self.finished = time.time()
        self._touch()
        self.save()

    def _first_message(self) -> str:
        mode = ("The engineer is following along and will answer your questions." if self.autonomy == "ask" else
                "The engineer has asked you to proceed on defaults: ask_engineer will answer with your recommended option "
                "at once. Still ask where the decision is theirs, so the report records it.")
        return f"The engineer's brief:\n\n{self.brief.strip() or '(no brief given: design the building on the drawing)'}\n\n{mode}"

    def _loop(self) -> None:
        import anthropic
        client = self._client()
        box = Toolbox(self.project, self.lock, self._ask, self._progress, self.on_change,
                      ga_maker=getattr(client, "ga_maker", None))
        self.messages = [{"role": "user", "content": self._first_message()}]
        for _turn in range(MAX_TURNS):
            if self._stop:
                raise Stopped()
            if self.cost >= run_cap():
                raise AIError(f"This run reached its spending cap of ${run_cap():.2f}, so it stopped. The project is saved "
                              "as it is; start another run to carry on.")
            try:
                message = self._turn(client)
            except anthropic.AuthenticationError as exc:
                raise AIUnavailable("The Anthropic API key was rejected. The free demo runs without one.") from exc
            except anthropic.RateLimitError as exc:
                raise AIError("Claude is rate-limited right now. Wait a minute and start again.") from exc
            except anthropic.APIConnectionError as exc:
                raise AIError("Could not reach Claude.") from exc
            except anthropic.APIStatusError as exc:
                raise AIError(f"Claude returned an error ({exc.status_code}): {exc.message}") from exc
            self.messages.append({"role": "assistant", "content": message.content})
            if message.stop_reason == "refusal":
                raise AIError("Claude declined to continue this request.")
            if message.stop_reason == "max_tokens":
                raise AIError("Claude's answer was cut off (too long).")
            uses = [b for b in message.content if getattr(b, "type", "") == "tool_use"]
            if not uses:
                text = "\n\n".join(b.text for b in message.content if getattr(b, "type", "") == "text").strip()
                self.report = text
                self._event("report", text=text)
                return
            results = []
            for use in uses:                            # in order: the project is one shared state
                results.append(self._call(box, use))
            self.messages.append({"role": "user", "content": results})
            self.save()
        raise AIError(f"The run took more than {MAX_TURNS} steps and was stopped. The project is saved as it is.")

    def _turn(self, client):
        thinking_ev, text_ev = None, None
        with client.beta.messages.stream(
            model=MODEL, max_tokens=32000, system=PROMPT, tools=TOOLS, messages=self.messages,
            thinking={"type": "adaptive", "display": "summarized"}, output_config={"effort": EFFORT},
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        ) as stream:
            for event in stream:
                et = getattr(event, "type", "")
                if et == "content_block_start":
                    kind = getattr(getattr(event, "content_block", None), "type", "")
                    thinking_ev = self._event("thinking", text="") if kind == "thinking" else None
                    text_ev = self._event("text", text="") if kind == "text" else None
                elif et == "content_block_delta":
                    delta = getattr(event, "delta", None)
                    dk = getattr(delta, "type", "")
                    if dk == "thinking_delta" and thinking_ev is not None:
                        thinking_ev["text"] += delta.thinking
                        self._touch()
                    elif dk == "text_delta" and text_ev is not None:
                        text_ev["text"] += delta.text
                        self._touch()
            message = stream.get_final_message()
        # empty thinking or text blocks (nothing to show) leave the timeline
        self.events = [e for e in self.events if not (e["t"] in ("thinking", "text") and not e["text"].strip())]
        for n, e in enumerate(self.events):
            e["n"] = n
        self._count(getattr(message, "usage", None))
        return message

    def _count(self, usage) -> None:
        if usage is None:
            return
        got = {"in": getattr(usage, "input_tokens", 0) or 0, "out": getattr(usage, "output_tokens", 0) or 0,
               "write": getattr(usage, "cache_creation_input_tokens", 0) or 0,
               "read": getattr(usage, "cache_read_input_tokens", 0) or 0}
        for k, v in got.items():
            self.usage[k] += int(v)
            self.cost += int(v) * PRICE[k] / 1e6
        self._touch()

    def _progress(self, stage: str, detail: str = "") -> None:
        ev = next((e for e in reversed(self.events) if e["t"] == "tool" and e["status"] == "running"), None)
        if ev is not None:
            ev["stage"], ev["detail"] = stage, str(detail)[:300]
            self._touch()

    def _call(self, box: Toolbox, use) -> dict:
        name, args = use.name, dict(use.input or {})
        ev = None
        if name != "ask_engineer":
            ev = self._event("tool", name=name, label=LABELS.get(name, name), input=_brief_input(args), status="running",
                             stage="", detail="")
        try:
            out = box.run(name, args)
        except Stopped:
            raise
        except (ToolError, AIError, ValueError, KeyError) as exc:
            if ev is not None:
                ev["status"], ev["result"] = "error", str(exc)[:600]
                self._touch()
            return {"type": "tool_result", "tool_use_id": use.id, "content": str(exc)[:4000], "is_error": True}
        except AIUnavailable:
            raise
        except Exception as exc:                        # noqa: BLE001 - an engine failure goes back to Claude
            traceback.print_exc()
            if ev is not None:
                ev["status"], ev["result"] = "error", f"{type(exc).__name__}: {exc}"[:600]
                self._touch()
            return {"type": "tool_result", "tool_use_id": use.id, "content": f"Studio failed: {type(exc).__name__}: {exc}"[:4000],
                    "is_error": True}
        if ev is not None:
            ev["status"], ev["result"] = "done", _preview(out)
            if name in ("propose_ga", "revise_ga", "edit_ga", "run_design", "use_existing_ga", "choose_plans"):
                ev["changed"] = True
            self._touch()
        content = out if isinstance(out, list) else str(out)
        return {"type": "tool_result", "tool_use_id": use.id, "content": content}


def _brief_input(args: dict) -> dict:
    return {k: (v if len(json.dumps(v, default=str)) < 300 else json.dumps(v, default=str)[:300] + "…") for k, v in args.items()}


def _preview(out) -> str:
    """A short line for the timeline: the tool result's own summary where it has one."""
    if isinstance(out, list):
        return "Image of the level"
    text = str(out)
    if text.startswith("Design basis now:"):
        return "Design basis updated"
    try:
        data = json.loads(text)
    except ValueError:
        return text[:400]
    if isinstance(data, dict):
        if "views" in data and "file" in data:            # project_overview: the drawing in a line
            views, g = data.get("views") or [], data.get("grid") or {}
            grid = f"grid {'–'.join([g['vertical'][0], g['vertical'][-1]])} × {'–'.join([g['horizontal'][0], g['horizontal'][-1]])}" \
                if g.get("vertical") and g.get("horizontal") else "no grid found"
            return (f"{len(views)} plan(s), {sum(1 for v in views if v.get('framed'))} framed; {grid}; "
                    f"{len(data.get('levels') or [])} framing level(s)" + ("; a GA exists" if data.get("has_ga") else ""))
        for key in ("summary", "reply"):
            if data.get(key):
                return str(data[key])[:400]
        if "counts" in data:
            c = data["counts"] or {}
            return (f"{c.get('beams', 0)} beams and {c.get('columns', 0)} columns designed, {c.get('failed', 0)} failing, "
                    f"{len(data.get('questions') or [])} question(s); analysis by {data.get('analysis')}")
        if "errors" in data and "levels" in data:
            return f"{data['errors']} error(s), {data['warnings']} warning(s)"
        if "drawings" in data and isinstance(data["drawings"], list):
            return ", ".join(f"{d.get('number')} {d.get('title')}" for d in data["drawings"] if isinstance(d, dict))[:400]
    return text[:400]
