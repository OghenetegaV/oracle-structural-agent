"""Oracle Agent — the free demo (scripted, no AI)

Purpose:
    Lets anyone try the agent's whole flow without an Anthropic API key or any cost. DemoClient stands in for Claude:
    it plays the same tools in the same order the real agent's instructions give, reacting to what the tools return
    (the questions it asks follow the actual design: a stair that fails is offered its other schemes, and so on), and
    writes the closing report from the real results. Studio's engines do all the engineering exactly as in a live run.

    What is scripted rather than thought through:
      - the GA: frame_grid() puts a column at every grid intersection, a beam on every grid line and a slab in every
        bay (the real agent has Studio's GA engineer, Claude, study the walls instead), so the demo suits drawings with
        a regular grid, such as the samples;
      - the judgement: which question to ask, what to recommend, what to say in the report.
    The page, the timeline, the report and the saved run all say it was a demo.

Role in Oracle:
    oracle.studio.server starts an AgentRun with client=DemoClient() when the page asks for a demo run; AgentRun and
    the Toolbox treat it like Claude (Toolbox takes its ga_maker in place of the GA engineer).
"""

from __future__ import annotations

import json
import re
import time
from types import SimpleNamespace

DEMO_NOTE = ("> **Demo run (scripted, no AI).** The decisions and this report were scripted, not made by Claude; the GA is "
             "a simple full grid frame. Oracle's engines did all the analysis, design, drawings and calculations, as in a "
             "live run. Use a live run for a real project.")

CODES = [("Eurocode 2", "ec2", "EN 1992-1-1 with the UK National Annex"),
         ("BS 8110", "bs8110", "BS 8110-1:1997"),
         ("ACI 318-19", "aci318", "SI units")]
FOUNDATIONS = {"pads": "pad and strip", "combined": "combined", "raft": "raft", "piles": "piled"}
STAIR_SCHEMES = {"along": "Flights span along the stair, landing to landing",
                 "landings_across": "Landings span across, onto beams at their edges",
                 "across": "Steps span across the stair, onto the walls or beams either side",
                 "cantilever": "Steps cantilever from a wall along one side"}


def frame_grid(project) -> dict:
    """The demo's GA: a column at every grid intersection, a beam along every grid line, a slab in every bay."""
    g = project.grid
    if g is None or len(g.v) < 2 or len(g.h) < 2:
        raise ValueError("The demo needs a drawing with a structural grid (at least two lines each way).")
    for lv in project.levels:
        ga = lv.ga
        for i in range(len(g.v)):
            for j in range(len(g.h)):
                if g.ref(i, j) not in ga.columns:
                    ga.toggle_column(g, g.ref(i, j), source="ai")
        for i in range(len(g.v)):
            ga.set_beam(g, g.ref(i, 0), g.ref(i, len(g.h) - 1), True)
        for j in range(len(g.h)):
            ga.set_beam(g, g.ref(0, j), g.ref(len(g.v) - 1, j), True)
        ga.fill_slabs(g, g.ref(0, 0), g.ref(len(g.v) - 1, len(g.h) - 1))
    return {"summary": (f"A full grid frame (demo): columns at all {len(g.v) * len(g.h)} grid intersections, beams along "
                        f"every grid line and a slab in every bay, on {len(project.levels)} level(s)."),
            "notes": ["Demo GA: laid out by a fixed rule, not by Studio's GA engineer studying the walls."]}


# --- the fake Claude ------------------------------------------------------------------------------------------------

def _use(name, args):
    _use.n += 1
    return SimpleNamespace(type="tool_use", id=f"demo_{_use.n}_{name}", name=name, input=args)


_use.n = 0


def _text(t):
    return SimpleNamespace(type="text", text=t)


class _Stream:
    def __init__(self, thinking: str, content: list, pace: float):
        self.thinking, self.pace = thinking, pace
        stop = "tool_use" if any(b.type == "tool_use" for b in content) else "end_turn"
        self.message = SimpleNamespace(content=content, stop_reason=stop,
                                       usage=SimpleNamespace(input_tokens=0, output_tokens=0,
                                                             cache_creation_input_tokens=0, cache_read_input_tokens=0))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        if self.thinking:
            yield SimpleNamespace(type="content_block_start", content_block=SimpleNamespace(type="thinking"))
            words = self.thinking.split(" ")
            for i in range(0, len(words), 6):          # a little at a time, as a live run reads
                time.sleep(self.pace)
                yield SimpleNamespace(type="content_block_delta",
                                      delta=SimpleNamespace(type="thinking_delta", thinking=" ".join(words[i:i + 6]) + " "))
        for b in self.message.content:
            if b.type == "text":
                yield SimpleNamespace(type="content_block_start", content_block=SimpleNamespace(type="text"))
                yield SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="text_delta", text=b.text))

    def get_final_message(self):
        return self.message


class DemoClient:
    """Stands in for the Anthropic client: client.beta.messages.stream(**request) plays the demo's next turn."""

    demo = True
    ga_maker = staticmethod(frame_grid)

    def __init__(self, pace: float = 0.12):
        class Messages:
            def stream(self, **request):
                thinking, content = next_turn(request["messages"])
                return _Stream(thinking, content, pace)
        self.beta = SimpleNamespace(messages=Messages())


# --- the script -----------------------------------------------------------------------------------------------------

def _history(messages: list) -> list:
    """[(name, input, result, is_error)] for every tool called so far, in order."""
    results = {}
    for m in messages:
        if m["role"] == "user" and isinstance(m["content"], list):
            for r in m["content"]:
                if isinstance(r, dict) and r.get("type") == "tool_result":
                    results[r["tool_use_id"]] = (r.get("content"), bool(r.get("is_error")))
    out = []
    for m in messages:
        if m["role"] == "assistant":
            for b in m["content"]:
                if getattr(b, "type", "") == "tool_use":
                    res, err = results.get(b.id, (None, False))
                    out.append((b.name, b.input, res, err))
    return out


def _json(text):
    try:
        return json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None


def _last(hist, name):
    return next((h for h in reversed(hist) if h[0] == name), None)


def _asked(hist, topic):
    return next((h for h in hist if h[0] == "ask_engineer" and h[1].get("question", "").startswith(topic)), None)


def _brief(messages) -> str:
    first = messages[0]["content"] if messages else ""
    m = re.search(r"brief:\n\n(.*?)\n\n", first, re.S)
    return (m.group(1) if m else first).strip()


def _code_in(brief: str):
    b = brief.lower()
    if re.search(r"eurocode|\bec ?2\b|en 1992", b):
        return "ec2"
    if re.search(r"bs ?8110", b):
        return "bs8110"
    if re.search(r"\baci\b", b):
        return "aci318"
    return None


def _bearing_in(brief: str):
    """The allowable bearing pressure the brief gives, in kN/m² (e.g. "bearing pressure 150 kN/m²"), or None."""
    m = re.search(r"bearing[^0-9]{0,40}?(\d+(?:\.\d+)?)\s*kn", brief.lower())
    return float(m.group(1)) if m else None


def _pick(answer: str, options: list) -> int:
    """Which option an answer chose (the first one when it was a default or not recognised)."""
    a = (answer or "").replace("(default)", "").strip().lower()
    for i, (label, *_rest) in enumerate(options):
        if a.startswith(label.lower()) or label.lower() in a:
            return i
    return 0


def _stair_name(key: str) -> str:
    """"stair:First floor|1–2 / C–B" -> "in bay 1–2 / C–B (First floor)"."""
    level, _, bay = key[len("stair:"):].partition("|")
    return f"in bay {bay} ({level})" if bay else level


def _stairs_failing(design: dict) -> list:
    return [s for s in (design or {}).get("stairs") or [] if not s.get("ok")]


def next_turn(messages: list):
    """(thinking, content blocks) for the demo's next turn, from what the tools have returned so far."""
    hist = _history(messages)
    called = [h[0] for h in hist]
    brief = _brief(messages)

    if "project_overview" not in called:
        return ("Starting with the drawing: which plans are framed, the grid, and whether a GA exists already.",
                [_use("project_overview", {})])

    ov = _json(_last(hist, "project_overview")[2]) or {}
    if not ov.get("grid"):
        return ("", [_text(DEMO_NOTE + "\n\n## Summary\nThis drawing has no structural grid that Studio could read, and "
                           "the demo lays its GA out on the grid. Try one of the samples, or a live run for this drawing.")])

    code = ov.get("design_code") or _code_in(brief)
    if "set_design_code" not in called:
        if code:
            why = (f"The design code is already set for this project ({code}), so I keep it." if ov.get("design_code")
                   else "The brief names the design code, so I can set it without asking.")
            return (why,
                    [_use("set_design_code", {"code": code})])
        q = _asked(hist, "Which design code")
        if q is None:
            return ("The brief does not say which design code to use, and that is the engineer's decision.",
                    [_use("ask_engineer", {"question": "Which design code should I design to?",
                                           "why": "The brief does not name one, and the code changes every check.",
                                           "options": [{"label": l, "detail": d} for l, _k, d in CODES]})])
        return ("Setting the code the engineer chose.",
                [_use("set_design_code", {"code": CODES[_pick(q[2], CODES)][1]})])

    bearing = _bearing_in(brief)
    if bearing and "set_design_basis" not in called:
        return (f"The brief gives the allowable bearing pressure, {bearing:g} kN/m², so the foundations are sized to it.",
                [_use("set_design_basis", {"values": {"bearing": bearing}})])

    if "propose_ga" not in called:
        return ("Laying out the structure: in this demo, a column at every grid intersection, beams along the grid lines "
                "and a slab in every bay.", [_use("propose_ga", {"instruction": None, "thorough": False})])

    if "get_checks" not in called:
        return ("Checking the scheme for errors before anything is designed.", [_use("get_checks", {"level": None})])

    checks = _json(_last(hist, "get_checks")[2]) or {}
    levels = checks.get("levels") or []
    if "look_at_level" not in called and levels:
        return ("Looking at the first framing level over its plan.", [_use("look_at_level", {"level": levels[0]["plan_id"]})])

    if checks.get("errors"):
        lines = [f"- {lv['level']}: " + "; ".join(str(e) for e in lv["errors"][:3]) for lv in levels if lv.get("errors")]
        return ("", [_text(DEMO_NOTE + "\n\n## Summary\nThe demo's simple grid frame does not suit this drawing: the "
                           "checks found errors that need an engineer's layout.\n\n" + "\n".join(lines) +
                           "\n\nA live run lays the GA out around the walls and fixes errors like these.")])

    approve = _asked(hist, "Here is the GA")
    if approve is None:
        per = "; ".join(f"{lv['level']}: {lv['columns']} columns, {lv['beams']} beams, {lv['slabs']} slabs, longest span "
                        f"{lv['longest_span_m']} m" for lv in levels)
        return ("The GA passes its checks. Before the first design run, the engineer should approve it.",
                [_use("ask_engineer", {"question": f"Here is the GA. {per}. Shall I design it?",
                                       "why": "The scheme sets every size and load path that follows.",
                                       "options": [{"label": "Approve", "detail": "Design it as laid out"},
                                                   {"label": "Change something", "detail": "Not available in the demo"}]})])

    designs = [h for h in hist if h[0] == "run_design"]
    if not designs:
        return ("Analysing and designing the frame, the foundations and the stair.", [_use("run_design", {})])
    last_design = designs[-1]
    if last_design[3]:
        return ("", [_text(DEMO_NOTE + "\n\n## Summary\nThe design could not run: " + str(last_design[2])[:600])])
    design = _json(last_design[2]) or {}

    failing = _stairs_failing(design)
    if failing and not _asked(hist, "The stair"):
        s = failing[0]
        others = [k for k in s.get("schemes") or [] if k != s.get("scheme")]
        others.sort(key=lambda k: (k != "across", k))
        if others:
            problem = (s.get("problems") or ["it does not pass"])[-1]
            return (f"The stair does not pass as it is spanning ({s.get('scheme')}). How a stair spans depends on the walls "
                    "and beams around it, so that is the engineer's call; spanning across the stair is the usual fix.",
                    [_use("ask_engineer", {"question": f"The stair {_stair_name(s['key'])} does not pass as designed. How should it span?",
                                           "why": problem[:200],
                                           "options": [{"label": STAIR_SCHEMES.get(k, k).split(", ")[0],
                                                        "detail": (STAIR_SCHEMES.get(k, k).split(", ", 1) + [""])[1]}
                                                       for k in others[:4]]})])
    stair_q = _asked(hist, "The stair")
    if stair_q and "answer_design_question" not in called:
        s = failing[0] if failing else None
        others = [k for k in (s or {}).get("schemes") or [] if k != (s or {}).get("scheme")]
        others.sort(key=lambda k: (k != "across", k))
        opts = [(STAIR_SCHEMES.get(k, k).split(", ")[0], k) for k in others[:4]]
        if s and opts:
            return ("Recording the engineer's choice for the stair.",
                    [_use("answer_design_question", {"key": s["key"], "choice": opts[_pick(stair_q[2], opts)][1],
                                                     "section": None})])
    if "answer_design_question" in called and len(designs) < 2:
        return ("The stair answer changes the design, so I run it again.", [_use("run_design", {})])

    if "make_drawings" not in called:
        return ("The design is settled. Producing the detail drawings.", [_use("make_drawings", {})])
    if "make_calc_sheets" not in called:
        return ("And the calculation sheets.", [_use("make_calc_sheets", {})])

    return ("Writing up what I did for the engineer to check.", [_text(_report(hist, ov, checks, design, brief))])


def _report(hist, ov, checks, design, brief) -> str:
    counts = design.get("counts") or {}
    fnd = design.get("foundation") or {}
    levels = checks.get("levels") or []
    code = next((h[1]["code"] for h in hist if h[0] == "set_design_code"), "")
    code_name = {"ec2": "Eurocode 2 (UK National Annex)", "bs8110": "BS 8110", "aci318": "ACI 318-19 (SI)"}.get(code, code)
    spans = max((lv.get("longest_span_m") or 0 for lv in levels), default=0)
    g = ov.get("grid") or {}
    analysis = design.get("analysis") or "STAAD.Pro"
    own = "Oracle" in analysis

    told = []
    for h in hist:
        if h[0] == "ask_engineer":
            ans = str(h[2] or "")
            told.append(f"- {h[1]['question'].split('.')[0]}: **{ans.replace('(default) ', '')}**"
                        + (" (my default: please confirm)" if ans.startswith("(default)") else ""))
    if any(h[0] == "set_design_code" for h in hist) and not _asked(hist, "Which design code"):
        told.append(f"- Design code: **{code_name}**" + (" (set in Studio)" if ov.get("design_code") else " (from the brief)"))
    basis = next((h[1]["values"] for h in hist if h[0] == "set_design_basis"), {})
    if basis.get("bearing"):
        told.append(f"- Allowable bearing pressure from the brief: **{basis['bearing']:g} kN/m²**")
    told.append(("- Concrete and steel grades, loads" if basis.get("bearing") else
                 "- Bearing pressure, concrete and steel grades, loads")
                + ": Studio's defaults (the brief did not give them); confirm them for the site")

    enlarged = design.get("ga_changes") or []
    failed = design.get("failed") or []
    stairs = design.get("stairs") or []
    drawings = _json(next((h[2] for h in reversed(hist) if h[0] == "make_drawings"), None)) or {}
    calcs = _json(next((h[2] for h in reversed(hist) if h[0] == "make_calc_sheets"), None)) or {}
    stair_answer = next((h[1]["choice"] for h in hist if h[0] == "answer_design_question"), None)

    out = [DEMO_NOTE, "",
           "## Summary",
           f"{len(levels)} framing level(s) on a {len(g.get('vertical', []))} × {len(g.get('horizontal', []))} grid, "
           f"designed to {code_name}. A reinforced-concrete frame: columns at the grid intersections, beams on the grid "
           f"lines, slabs in every bay, on {FOUNDATIONS.get(fnd.get('system'), fnd.get('system') or 'pad')} foundations. Analysed by {analysis}.",
           "",
           "## What I decided and why",
           f"- Scheme: a full grid frame (the demo's fixed rule); longest span {spans} m.",
           f"- Foundations: {FOUNDATIONS.get(fnd.get('system'), fnd.get('system') or 'not designed')}" + (", chosen by Studio as the first in the office's "
                                                                       "order that works." if fnd.get("chosen_by") == "auto" else "."),
           ]
    if stair_answer:
        out.append(f"- Stair: re-spanned ({stair_answer}) after it failed as drawn.")
    out += ["", "## What you told me / what I assumed", *told, "",
            "## Design results",
            f"- {counts.get('beams', 0)} beams and {counts.get('columns', 0)} columns designed; "
            f"{counts.get('failed', 0)} failing.",
            ]
    if enlarged:
        out.append("- Studio enlarged: " + "; ".join(enlarged[:8]) + ".")
    for f in failed[:6]:
        out.append(f"- Still failing: {f['member']} ({f['level']}): {'; '.join(f['problems'][:1])}")
    for s in stairs:
        out.append(f"- Stair {_stair_name(s['key'])}: {'passes' if s.get('ok') else 'still fails'} ({s.get('scheme')}).")
    out += ["", "## Drawings and calculations produced"]
    for d in drawings.get("drawings") or []:
        out.append(f"- {d.get('number')} {d.get('title')} ({d.get('sheets')} sheet(s))")
    if calcs:
        out.append(f"- Design calculations: {calcs.get('sheets')} sheets")
    checks_list = []
    if own:
        checks_list.append("**The analysis is preliminary.** It was done by Oracle's own frame analysis, not STAAD.Pro. "
                           "Run the model in STAAD.Pro before the design is relied on: Oracle's analysis has given lower "
                           "column moments than STAAD on some columns.")
    checks_list.append("The GA: the demo frames every grid line. Check it against the architecture (walls, openings, "
                       "where beams would show).")
    checks_list += (fnd.get("notes") or [])[:2] + [p for s in stairs for p in (s.get("problems") or [])][:2]
    checks_list.append("The design basis: bearing pressure, materials and loads are Studio's defaults; confirm them.")
    out += ["", "## Check before you sign"] + [f"{i}. {t}" for i, t in enumerate(checks_list, 1)]
    return "\n".join(out)
