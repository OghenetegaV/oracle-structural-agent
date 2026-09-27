"""Oracle Studio — AI General Arrangement

Purpose:
    Asks Claude to lay out, or revise, the GA the way an engineer would sketch it over the architect's
    plans. Claude is shown the plans as images with the building grid drawn on them, plus the measured
    facts (which grid segments carry walls on each storey, stairs, room names), and answers in a fixed
    JSON shape whose grid references are restricted by the schema to intersections that exist. The answer
    is applied through the same grid edits the engineer uses, and everything numerical (spans, sizes,
    loads, checks) is then computed by oracle.studio.ga, never by the model.

Role in Oracle:
    Oracle Studio's AI. The judgment (where columns and beams belong) is the model's; the geometry and
    the numbers are Oracle's.

Dependencies:
    anthropic; oracle.studio.project, ga; oracle.adapters.claude_client (API key from the environment
    or .env).

Consumers:
    oracle.studio.server, tests (with the client mocked).

Status:
    Oracle Studio.

Migration/Notes:
    The engineering guidance is in prompts/ga_engineer.md, so an office can adapt it to its own
    practice without touching code.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Callable, Optional

from oracle.adapters.claude_client import get_api_key

from .ga import LevelGA
from .project import Project
from .roof import frame_roof, roof_level

MODEL = "claude-opus-5"
PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "ga_engineer.md"


class AIUnavailable(Exception):
    """No API key, or the anthropic package is missing."""


class AIError(Exception):
    """Claude could not produce a usable GA (network, refusal, truncated reply)."""


def available() -> bool:
    return bool(get_api_key())


# --- what Claude is shown ---------------------------------------------------------------------------------------

def _runs(flags: dict, n_along: int, n_lines: int, orient: str, grid) -> list:
    """Grid-line runs with a wall along them, as "3: Q–K, J–A" strings."""
    out = []
    for line in range(n_lines):
        runs, start = [], None
        for k in range(n_along):
            key = (line, k) if orient == "V" else (k, line)
            on = flags.get(key, 0) >= 0.6
            if on and start is None:
                start = k
            if not on and start is not None:
                runs.append((start, k))
                start = None
        if start is not None:
            runs.append((start, n_along))
        if runs:
            if orient == "V":
                label = grid.v[line].label
                text = ", ".join(f"{grid.ref(line, a)}–{grid.ref(line, b)}" for a, b in runs)
            else:
                label = grid.h[line].label
                text = ", ".join(f"{grid.ref(a, line)}–{grid.ref(b, line)}" for a, b in runs)
            out.append(f"grid {label}: {text}")
    return out


def _storey_facts(project: Project, plan) -> dict:
    g = project.grid
    f = project.facts(plan)
    rooms = {}
    for x, y, text in f.rooms:
        bay = g.locate(x, y)
        where = g.bay_name(*bay) if bay else "outside the grid"
        rooms.setdefault(where, [])
        if text not in rooms[where]:
            rooms[where].append(text)
    stairs = []
    for x0, y0, x1, y1 in f.stairs:
        a, b = g.locate(x0 + 50, y0 + 50), g.locate(x1 - 50, y1 - 50)
        stairs.append(f"from bay {g.bay_name(*a)} to bay {g.bay_name(*b)}" if a and b else "near the grid edge")
    return {
        "storey": plan.title,
        "walls_along_vertical_grid_lines": _runs(f.wall_v, len(g.h) - 1, len(g.v), "V", g),
        "walls_along_horizontal_grid_lines": _runs(f.wall_h, len(g.v) - 1, len(g.h), "H", g),
        "stairs": stairs,
        "rooms_by_bay": [f"{bay}: {', '.join(names)}" for bay, names in list(rooms.items())[:80]],
    }



def _beam_runs(ga: LevelGA, grid) -> list:
    """The level's beam segments joined into straight runs, as (from, to)."""
    segs = set(ga.beams)

    def on(a, b):
        return "~".join(sorted((grid.ref(*a), grid.ref(*b)))) in segs

    runs = []
    for i in range(len(grid.v)):
        j = 0
        while j < len(grid.h) - 1:
            if on((i, j), (i, j + 1)):
                start = j
                while j < len(grid.h) - 1 and on((i, j), (i, j + 1)):
                    j += 1
                runs.append((grid.ref(i, start), grid.ref(i, j)))
            j += 1
    for j in range(len(grid.h)):
        i = 0
        while i < len(grid.v) - 1:
            if on((i, j), (i + 1, j)):
                start = i
                while i < len(grid.v) - 1 and on((i, j), (i + 1, j)):
                    i += 1
                runs.append((grid.ref(start, j), grid.ref(i, j)))
            i += 1
    return runs


def _current_ga(project: Project) -> list:
    """The GA as the engineer sees it: element numbers, grid positions, who placed what."""
    out = []
    g = project.grid
    for lv, res in zip(project.levels, project.analysis()):
        ga = lv.ga
        out.append({
            "level": ga.plan_id, "name": res["title"],
            "columns": [f"{c['id']} at {c['ref']}" + (" (engineer)" if c["source"] == "engineer" else "") for c in res["columns"]],
            "beam_runs": [f"{a} to {b}" for a, b in _beam_runs(ga, g)],
            "beam_members": [f"{b['id']}: {b['from']}-{b['to']} {b['span'] / 1000:.1f} m" for b in res["beams"]],
            "engineer_beams": sorted(k for k, m in ga.beams.items() if m.get("source") == "engineer"),
            "slabs": [f"{sl['id']}: bays {', '.join(g.bay_name(i, j) for i, j in sl['bays'][:6])}"
                      f"{' ...' if len(sl['bays']) > 6 else ''}" for sl in res["slabs"]],
        })
    return out


def _item(extra: dict) -> dict:
    return {"type": "object", "properties": {**extra, "why": {"type": "string"}}, "required": list(extra) + ["why"],
            "additionalProperties": False}


def _roof_schema() -> dict:
    ref = {"$ref": "#/$defs/ref"}
    return {"type": "object", "properties": {
        "zones": {"type": "array", "items": {
            "type": "object",
            "properties": {"from": ref, "to": ref, "flow": {"type": "string", "enum": ["left-right", "up-down", "both"]},
                           "why": {"type": "string"}},
            "required": ["from", "to", "flow", "why"], "additionalProperties": False}},
        "note": {"type": "string"}},
        "required": ["zones", "note"], "additionalProperties": False}


def _schema(project: Project) -> dict:
    """The full-layout answer (for a new GA)."""
    ref = {"$ref": "#/$defs/ref"}
    return {
        "type": "object",
        "$defs": {"ref": {"type": "string", "enum": project.grid.all_refs()}},
        "properties": {
            "summary": {"type": "string"},
            **({"roof": _roof_schema()} if roof_level(project) is not None else {}),
            "levels": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "level": {"type": "string", "enum": [lv.ga.plan_id for lv in project.levels]},
                    "columns": {"type": "array", "items": _item({"at": ref})},
                    "beams": {"type": "array", "items": _item({"from": ref, "to": ref})},
                    "slabs": {"type": "array", "items": _item({"from": ref, "to": ref})},
                    "note": {"type": "string"},
                },
                "required": ["level", "columns", "beams", "slabs", "note"],
                "additionalProperties": False}},
        },
        "required": ["summary", "levels"] + (["roof"] if roof_level(project) is not None else []),
        "additionalProperties": False,
    }


def _edit_schema(project: Project) -> dict:
    """The change answer (for a revision): only what is added or removed."""
    ref = {"$ref": "#/$defs/ref"}
    return {
        "type": "object",
        "$defs": {"ref": {"type": "string", "enum": project.grid.all_refs()}},
        "properties": {
            "changed": {"type": "boolean"},
            "reply": {"type": "string"},
            "edits": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "level": {"type": "string", "enum": [lv.ga.plan_id for lv in project.levels]},
                    "action": {"type": "string", "enum": ["add", "remove"]},
                    "element": {"type": "string", "enum": ["column", "beam", "slab"]},
                    "from": ref, "to": ref, "why": {"type": "string"},
                },
                "required": ["level", "action", "element", "from", "to", "why"],
                "additionalProperties": False}},
        },
        "required": ["changed", "reply", "edits"],
        "additionalProperties": False,
    }


def build_request(project: Project, instruction: Optional[str], revise: bool) -> tuple:
    """(system, content blocks, schema) for one call."""
    g = project.grid
    system = PROMPT_FILE.read_text(encoding="utf-8")
    content: list = []
    storeys = sorted([p for p in project.sheet.plans if p.include], key=lambda p: p.order)
    roof = next((p for p in project.sheet.plans if p.kind == "roof" and p.include), None) \
        or next((p for p in project.sheet.plans if p.kind == "roof"), None)
    shown = storeys + ([roof] if roof is not None and roof not in storeys else [])
    framed = {lv.plan.id for lv in project.levels}
    for n, plan in enumerate(shown, start=1):
        with_ga = revise and plan.id in framed
        png = project.image(plan.id, with_ga=with_ga, long_side=1568)
        role = "roof plan (for the roof shape only)" if plan.kind == "roof" else \
            "storey plan, with the current framing over it" if with_ga else "storey plan"
        content.append({"type": "text", "text": f"Image {n}: {plan.title} ({role})."})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                    "data": base64.standard_b64encode(png).decode("ascii")}})
    spacing_v = [round(g.v[k + 1].pos - g.v[k].pos) for k in range(len(g.v) - 1)]
    spacing_h = [round(g.h[k + 1].pos - g.h[k].pos) for k in range(len(g.h) - 1)]
    data = {
        "grid": {
            "vertical_lines_left_to_right": [a.label for a in g.v],
            "spacing_between_them_mm": spacing_v,
            "horizontal_lines_bottom_to_top": [a.label for a in g.h],
            "spacing_between_them_mm_bottom_to_top": spacing_h,
            "reference_format": f"'{g.ref(0, 0)}' is the intersection of vertical line {g.v[0].label} and horizontal "
                                f"line {g.h[0].label}",
            "source": g.source, "notes": g.notes,
        },
        "framing_levels": [{"level": lv.ga.plan_id, "name": f"{lv.ga.name} framing",
                            "columns_rise_through": lv.plan.title,
                            "carries_walls_of": lv.above.title if lv.above else "nothing (roof)"} for lv in project.levels],
        "storeys": [_storey_facts(project, p) for p in storeys],
    }
    content.append({"type": "text", "text": "Measured from the drawings:\n" + json.dumps(data, indent=1)})
    if revise:
        analysis = project.analysis()
        issues = [f"{r['title']}: {i['message']}" for r in analysis for i in r["issues"] if i["severity"] != "info"][:60]
        recent = [f"{m['role']}: {m['text']}" for m in project.chat[-7:-1] if m["role"] in ("engineer", "ai")]
        content.append({"type": "text", "text": "The current GA:\n" + json.dumps(_current_ga(project), indent=0)
                        + "\n\nOracle's checks on it:\n" + ("\n".join(issues) or "none")
                        + ("\n\nThe conversation so far:\n" + "\n".join(recent) if recent else "")})
        content.append({"type": "text", "text": f"The engineer says: {instruction}\n\nAnswer with the edits that make the "
                        "change: add or remove a column (`from` = `to` = its intersection), a beam run (`from`/`to` along one "
                        "grid line) or a rectangle of slab bays (`from`/`to` = opposite corners). Include every consequential "
                        "edit (for example a beam through a node whose column you removed). If the engineer only asked a "
                        "question, set changed=false, give no edits and answer in `reply`."})
        return system, content, _edit_schema(project)
    extra = f"\n\nThe engineer adds: {instruction}" if instruction else ""
    roof_text = ""
    rl = roof_level(project)
    if rl is not None:
        roof_text = (f" The top framing level ({rl.ga.plan_id}, {rl.ga.name} framing) is the roof: return empty lists for it, "
                     "and instead read the water flow from the roof plan into `roof` (see \"The roof\" in your instructions).")
    content.append({"type": "text", "text": "Lay out the GA for every framing level listed. Return every column, beam "
                    "and slab. In `summary`, describe the scheme in two or three sentences as you would to the engineer "
                    "(bay sizes, where the columns went and why, anything you were unsure about). Keep each `why` under "
                    "twelve words." + roof_text + extra})
    return system, content, _schema(project)


# --- the call ----------------------------------------------------------------------------------------------------

EFFORT = {"draft": "medium", "thorough": "high", "edit": "medium"}


def call(system: str, content: list, schema: dict, progress: Optional[Callable] = None, client=None,
         effort: str = "medium") -> dict:
    if client is None:
        key = get_api_key()
        if not key:
            raise AIUnavailable("No Anthropic API key is set. Add ANTHROPIC_API_KEY to the .env file in the Oracle folder.")
        try:
            import anthropic
        except ImportError as exc:
            raise AIUnavailable(f"The anthropic package is not installed ({exc}). Run: pip install -r requirements.txt") from exc
        client = anthropic.Anthropic(api_key=key)
    import anthropic
    try:
        with client.beta.messages.stream(
            model=MODEL, max_tokens=64000, system=system, messages=[{"role": "user", "content": content}],
            thinking={"type": "adaptive", "display": "summarized"},
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        ) as stream:
            chars, thought = 0, ""
            for event in stream:
                if not progress or getattr(event, "type", "") != "content_block_delta":
                    continue
                delta = getattr(event, "delta", None)
                kind = getattr(delta, "type", "")
                if kind == "text_delta":
                    chars += len(delta.text)
                    progress("writing", chars)
                elif kind == "thinking_delta":
                    thought += delta.thinking
                    progress("thinking", thought[-700:])
            message = stream.get_final_message()
    except anthropic.AuthenticationError as exc:
        raise AIUnavailable("The Anthropic API key was rejected. Check ANTHROPIC_API_KEY in the .env file.") from exc
    except anthropic.RateLimitError as exc:
        raise AIError("Claude is rate-limited right now. Wait a minute and try again.") from exc
    except anthropic.APIConnectionError as exc:
        raise AIError("Could not reach Claude. Check the internet connection.") from exc
    except anthropic.APIStatusError as exc:
        if "credit balance" in str(exc.message).lower():
            raise AIUnavailable("Your Anthropic account is out of credit, so Claude cannot be used. Top it up at "
                                "console.anthropic.com (Plans & Billing), then try again.") from exc
        raise AIError(f"Claude returned an error ({exc.status_code}): {exc.message}") from exc
    if message.stop_reason == "refusal":
        raise AIError("Claude declined this request.")
    if message.stop_reason == "max_tokens":
        raise AIError("Claude's answer was too long and was cut off. Try framing fewer levels at once.")
    text = next((b.text for b in message.content if b.type == "text"), None)
    if not text:
        raise AIError("Claude returned no answer.")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise AIError(f"Claude's answer was not valid JSON: {exc}") from exc


def apply_layout(project: Project, answer: dict) -> list:
    """A complete new GA from Claude replaces each level's layout (engineer size overrides are cleared).
    Returns notes about anything that could not be applied."""
    g = project.grid
    notes = []
    by_level = {lv.ga.plan_id: lv for lv in project.levels}
    for item in answer.get("levels", []):
        lv = by_level.get(item.get("level"))
        if lv is None:
            continue
        ga = LevelGA(lv.ga.plan_id, lv.ga.name, lv.ga.prefix)
        for c in item.get("columns", []):
            if g.parse(c["at"]) is not None:
                ga.columns[c["at"]] = {"reason": c.get("why", ""), "source": "ai"}
        for b in item.get("beams", []):
            try:
                ga.set_beam(g, b["from"], b["to"], True, reason=b.get("why", ""), source="ai")
            except ValueError as exc:
                notes.append(f"{lv.ga.name}: beam {b['from']}–{b['to']} skipped ({exc})")
        for s in item.get("slabs", []):
            try:
                ga.fill_slabs(g, s["from"], s["to"], reason=s.get("why", ""), source="ai")
            except ValueError as exc:
                notes.append(f"{lv.ga.name}: slab {s['from']}–{s['to']} skipped ({exc})")
        ga.notes = item.get("note", "")
        lv.ga = ga
    return notes


def apply_edits(project: Project, edits: list) -> tuple:
    """Claude's add/remove edits, through the ordinary grid edits. Returns (applied count, notes)."""
    g = project.grid
    by_level = {lv.ga.plan_id: lv for lv in project.levels}
    applied, notes = 0, []
    for e in edits:
        lv = by_level.get(e.get("level"))
        if lv is None:
            continue
        ga, add, why = lv.ga, e["action"] == "add", e.get("why", "")
        try:
            if e["element"] == "column":
                if add:
                    ga.columns[e["from"]] = {"reason": why, "source": "ai"}
                else:
                    ga.columns.pop(e["from"], None)
            elif e["element"] == "beam":
                ga.set_beam(g, e["from"], e["to"], add, reason=why, source="ai")
            elif e["element"] == "slab":
                a, b = g.parse(e["from"]), g.parse(e["to"])
                if a is None or b is None or a[0] == b[0] or a[1] == b[1]:
                    raise ValueError("a slab needs two opposite corners of a rectangle of bays")
                (i0, i1), (j0, j1) = sorted((a[0], b[0])), sorted((a[1], b[1]))
                for i in range(i0, i1):
                    for j in range(j0, j1):
                        bay = g.bay_name(i, j)
                        if add:
                            ga.slabs[bay] = {"reason": why, "source": "ai"}
                        else:
                            ga.slabs.pop(bay, None)
            applied += 1
        except ValueError as exc:
            notes.append(f"{lv.ga.name}: {e['action']} {e['element']} {e['from']}–{e['to']} skipped ({exc})")
    return applied, notes


def generate(project: Project, instruction: Optional[str] = None, progress: Optional[Callable] = None, client=None,
             thorough: bool = False) -> dict:
    """Lay out a new GA for every framing level. Returns {"summary", "notes"}."""
    if project.grid is None or not project.levels:
        raise AIError("Choose at least one floor plan to frame first.")
    system, content, schema = build_request(project, instruction, revise=False)
    answer = call(system, content, schema, progress, client, EFFORT["thorough" if thorough else "draft"])
    project.checkpoint()
    notes = apply_layout(project, answer)
    roof_text = _apply_roof(project, answer.get("roof"))
    project.summary = answer.get("summary", "") + (("\n\n" + roof_text) if roof_text else "")
    if instruction:
        project.chat.append({"role": "engineer", "text": f"Generate a GA. {instruction}"})
    project.chat.append({"role": "ai", "kind": "scheme",
                         "text": project.summary + (("\n\n" + "\n".join(notes)) if notes else "")})
    return {"summary": project.summary, "notes": notes}


def _apply_roof(project: Project, roof: Optional[dict], source: str = "ai") -> str:
    """Frame the roof by the office's rules from the water flow Claude read. Returns a plain summary."""
    if not roof or roof_level(project) is None:
        return ""
    zones = [z for z in roof.get("zones", []) if z.get("from") and z.get("to")]
    project.roof = {"zones": zones, "note": roof.get("note", ""), "source": source}
    if not zones:
        return "Roof: no water flow could be read from the roof plan, so the roof was not framed. Set the flow on the roof level."
    report = frame_roof(project, zones)
    return roof_summary(project, report)


def roof_summary(project: Project, report: dict) -> str:
    zones = (project.roof or {}).get("zones", [])
    flows = {"left-right": "left-right", "up-down": "up-down", "both": "both ways (hipped)"}
    lines = [f"Roof: {len(zones)} zone{'s' if len(zones) != 1 else ''} of water flow"
             + (f" ({project.roof.get('note')})" if project.roof.get("note") else "") + ": "
             + "; ".join(f"{z['from']}–{z['to']} flows {flows.get(z['flow'], z['flow'])}" for z in zones) + "."]
    lines.append(f"Framed by the rules: {report.get('perimeter_beams', 0)} perimeter beam segments, "
                 f"{report.get('extended_columns', 0)} perimeter columns carried up from the floor below.")
    for it in report.get("intermediate", []):
        new = f" on a new grid line {it['new_line']}" if it.get("new_line") else f" on grid {it['line']}"
        lines.append(f"Walls perpendicular to the flow in {it['zone']} are {it['span'] / 1000:.1f} m apart (over 6 m): "
                     f"an intermediate beam{new}, carried by {len(it['columns'])} column(s).")
    lines += report.get("notes", [])
    return "\n".join(lines)


def read_roof(project: Project, progress: Optional[Callable] = None, client=None) -> dict:
    """Ask Claude only to read the roof's water flow (from the roof plan and the top storey), then frame the roof."""
    rl = roof_level(project)
    if rl is None:
        raise AIError("There is no roof framing level to frame.")
    g = project.grid
    system = PROMPT_FILE.read_text(encoding="utf-8")
    content = []
    roof_plan = next((p for p in project.sheet.plans if p.kind == "roof"), None)
    for n, plan in enumerate([p for p in (roof_plan, rl.plan) if p is not None], start=1):
        png = project.image(plan.id, with_ga=False, long_side=1568)
        content.append({"type": "text", "text": f"Image {n}: {plan.title}."})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                    "data": base64.standard_b64encode(png).decode("ascii")}})
    content.append({"type": "text", "text": "Read the roof's water flow (see \"The roof\" in your instructions) and return the "
                    f"zones. Grid references are like '{g.ref(0, 0)}'."})
    schema = {"type": "object", "$defs": {"ref": {"type": "string", "enum": g.all_refs()}},
              "properties": {"roof": _roof_schema()}, "required": ["roof"], "additionalProperties": False}
    answer = call(system, content, schema, progress, client, EFFORT["edit"])
    project.checkpoint()
    text = _apply_roof(project, answer.get("roof"))
    project.chat.append({"role": "ai", "text": text})
    return {"summary": text}


def revise(project: Project, instruction: str, progress: Optional[Callable] = None, client=None) -> dict:
    """Change the GA as the engineer asks (or just answer a question). Returns {"reply", "changed", "notes"}."""
    if project.grid is None or not project.levels:
        raise AIError("Choose at least one floor plan to frame first.")
    project.chat.append({"role": "engineer", "text": instruction})
    system, content, schema = build_request(project, instruction, revise=True)
    try:
        answer = call(system, content, schema, progress, client, EFFORT["edit"])
    except (AIError, AIUnavailable) as exc:
        project.chat.append({"role": "system", "text": str(exc)})
        raise
    notes, applied = [], 0
    if answer.get("changed") and answer.get("edits"):
        project.checkpoint()
        applied, notes = apply_edits(project, answer["edits"])
    reply = answer.get("reply", "") + (("\n\n" + "\n".join(notes)) if notes else "")
    project.chat.append({"role": "ai", "text": reply})
    return {"reply": reply, "changed": applied > 0, "notes": notes}
