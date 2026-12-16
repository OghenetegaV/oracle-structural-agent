"""Oracle Agent — the tools

Purpose:
    The actions the agent may take on an open Studio project. Each tool is a thin wrapper over the function the
    Studio step already calls (oracle.studio.ai, design, decide, detailing, calcsheets), so the agent does exactly
    what an engineer clicking through Studio would do. No tool exposes the office's rules (sections, bars, link
    spacing, foundation order, notes): the agent drives Oracle's engines, it does not change the engineering.

Role in Oracle:
    Used by oracle.studio.agent.loop, which sends TOOLS to Claude and calls Toolbox.run for each tool call.

Consumers:
    oracle.studio.agent.loop, tests.
"""

from __future__ import annotations

import base64
import json
from typing import Callable, Optional

from .. import ai, design as design_mod
from ..codes import CODES, code_of, info, listing, not_ready, ready
from ..decide import decide
from ..detailing import run as details_mod


def _tool(name: str, description: str, properties: Optional[dict] = None, required: Optional[list] = None) -> dict:
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": properties or {}, "required": required or [],
                             "additionalProperties": False}}


_S = {"type": "string"}
_REF = {"type": "string", "description": "A grid intersection, e.g. \"B/3\"."}
_LEVEL = {"type": "string", "description": "A framing level: its plan_id or its name, from project_overview."}
BASIS_FIELDS = ("fcu", "fy", "fck", "fyk", "fywk", "storey_height", "foundation_depth", "ground_above_ngl", "finishes",
                "partitions", "imposed", "roof_dead", "roof_imposed", "wall_load", "bearing", "pile_capacity")

TOOLS = [
    _tool("project_overview",
          "The open drawing: its views (plans, sections, elevations) and which are framed, the building grid, the framing "
          "levels, whether a GA exists, the design code and basis, and how far the design and drawings have got. Call it "
          "first, and again whenever you need to know where things stand."),
    _tool("choose_plans",
          "Choose which views are floor plans to frame, and their order from the ground up (Studio has already guessed). "
          "Only change what is wrong.",
          {"plans": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                               "properties": {"id": _S, "include": {"type": "boolean"},
                                                              "order": {"type": ["number", "null"]},
                                                              "title": {"type": ["string", "null"]}},
                                               "required": ["id", "include", "order", "title"]}}},
          ["plans"]),
    _tool("use_existing_ga",
          "When project_overview reports that the drawing is already a structural GA: true reads that GA as it is drawn, "
          "false lays out a new GA over the plans.", {"use": {"type": "boolean"}}, ["use"]),
    _tool("propose_ga",
          "Lay out columns, beams and slabs on every framing level (and frame the roof by the office's rules), with a "
          "reason for each element. Uses Studio's GA engineer, which studies the plans as images with the measured walls. "
          "Takes a few minutes. Replaces any GA there is.",
          {"instruction": {"type": ["string", "null"], "description": "What the engineer's brief says about the scheme, if anything."},
           "thorough": {"type": "boolean", "description": "A slower, more careful pass for a large or irregular building."}},
          ["instruction", "thorough"]),
    _tool("revise_ga",
          "Change the GA in plain words, e.g. \"remove the column at N/6 and carry the beam on the wall line\". Studio's GA "
          "engineer applies the edits on the grid. Use for changes that need judgement; use edit_ga for exact ones.",
          {"instruction": _S}, ["instruction"]),
    _tool("edit_ga",
          "Exact edits on one level: add or remove a column, a beam between two intersections on one grid line, or slabs "
          "over the bays of a rectangle.",
          {"level": _LEVEL,
           "op": {"type": "string", "enum": ["add_column", "remove_column", "add_beam", "remove_beam", "add_slabs", "remove_slabs"]},
           "at": _REF, "to": {"type": ["string", "null"], "description": "The other end (beams, slab rectangles)."}},
          ["level", "op", "at", "to"]),
    _tool("get_checks",
          "Studio's checks on the GA (errors, warnings, info) for every level, with spans and element counts. Errors must "
          "be fixed before the design can run.",
          {"level": {"type": ["string", "null"], "description": "One level, or null for all."}}, ["level"]),
    _tool("look_at_level",
          "See one framing level as an image: the architect's plan with the grid, the GA, element numbers and the checks "
          "drawn on it. Use it to check your own scheme against the walls.", {"level": _LEVEL}, ["level"]),
    _tool("set_design_code",
          "The design code for the whole project. Ask the engineer first unless the brief names it.",
          {"code": {"type": "string", "enum": list(CODES)}}, ["code"]),
    _tool("set_design_basis",
          "Change design-basis values the engineer gave (only those; leave the rest at Studio's defaults). Units: MPa; m "
          "for heights and depths; kN/m² for loads and bearing; kN for pile capacity. storey_heights lists floor-to-floor "
          "heights from the ground storey up, when they differ.",
          {"values": {"type": "object", "additionalProperties": False,
                      "properties": {**{k: {"type": ["number", "null"]} for k in BASIS_FIELDS},
                                     "storey_heights": {"type": ["array", "null"], "items": {"type": "number"}}},
                      "required": list(BASIS_FIELDS) + ["storey_heights"]}},
          ["values"]),
    _tool("run_design",
          "Analyse the frame (STAAD.Pro where it is installed, otherwise Oracle's own frame analysis) and design every "
          "beam, column, slab, footing and stair to the project's code; sizes the design needs go back into the GA and it "
          "runs again until nothing changes. Takes minutes. Returns what failed and the questions the design raises."),
    _tool("answer_design_question",
          "Record an answer to a question run_design raised (or to the foundation / no-wall / stair choices). key and the "
          "allowed choices come from run_design's questions.",
          {"key": _S, "choice": {"type": ["string", "array"], "items": _S},
           "section": {"type": ["array", "null"], "items": {"type": "integer"}, "description": "[b, h] mm with allow150."}},
          ["key", "choice", "section"]),
    _tool("set_title_block",
          "The title block on every drawing. Fill only what the engineer gave you.",
          {"title": {"type": ["string", "null"]}, "location": {"type": ["string", "null"]},
           "client": {"type": ["string", "null"]}, "engineer": {"type": ["string", "null"]}},
          ["title", "location", "client", "engineer"]),
    _tool("make_drawings",
          "Produce the detail drawings (foundations, columns, beams per floor, slabs per floor, stairs) with bar bending "
          "schedules, from the current design. The design must be current."),
    _tool("make_calc_sheets", "Produce the design calculation sheets (PDF) from the current design."),
    _tool("ask_engineer",
          "Ask the engineer a question and wait for the answer. Give 2–4 options, the one you recommend first, and a one-"
          "line reason. Use it for the decisions that are theirs: the design code and basis when the brief does not give "
          "them, approval of the GA before the first design run, the foundation system when pads will not do, beams with "
          "no wall under them, anything you had to guess. Do not ask what the drawing or Studio can tell you.",
          {"question": _S, "why": _S,
           "options": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                 "properties": {"label": _S, "detail": _S}, "required": ["label", "detail"]}}},
          ["question", "why", "options"]),
]

LABELS = {"project_overview": "Reading the project", "choose_plans": "Choosing the floor plans",
          "use_existing_ga": "Reading the drawing's GA", "propose_ga": "Laying out the GA",
          "revise_ga": "Revising the GA", "edit_ga": "Editing the GA", "get_checks": "Running Studio's checks",
          "look_at_level": "Looking at a level", "set_design_code": "Setting the design code",
          "set_design_basis": "Setting the design basis", "run_design": "Analysing and designing",
          "answer_design_question": "Recording a design decision", "set_title_block": "Filling the title block",
          "make_drawings": "Drawing the details", "make_calc_sheets": "Writing the calculation sheets",
          "ask_engineer": "Asking you"}


class ToolError(Exception):
    """A tool could not do what was asked; the message goes back to Claude as an error result."""


class Toolbox:
    """Runs the agent's tools on one project. `ask(question, why, options)` blocks until the engineer answers and
    returns the answer text; `progress(stage, detail)` reports a slow tool's progress; `lock` guards the project."""

    def __init__(self, project, lock, ask: Callable, progress: Callable, on_change: Callable = lambda: None,
                 ga_maker: Optional[Callable] = None):
        self.p, self.lock, self.ask, self.progress, self.on_change = project, lock, ask, progress, on_change
        self.ga_maker = ga_maker                    # the demo's fixed GA rule in place of Studio's GA engineer (Claude)

    def run(self, name: str, args: dict):
        """Returns a string, or a list of content blocks (for images)."""
        fn = getattr(self, "t_" + name, None)
        if fn is None:
            raise ToolError(f"There is no tool {name!r}.")
        if name == "ask_engineer":                      # waits for the engineer: never hold the project's lock
            return fn(**args)
        with self.lock:
            out = fn(**args)
        self.on_change()
        return out

    # --- helpers ------------------------------------------------------------------------------------------------

    def _level(self, which: str):
        p = self.p
        for lv in p.levels:
            if which in (lv.ga.plan_id, lv.ga.name, f"{lv.ga.name} framing", lv.plan.title):
                return lv
        names = ", ".join(f"{lv.ga.name} ({lv.ga.plan_id})" for lv in p.levels)
        raise ToolError(f"No framing level {which!r}. The levels are: {names or 'none (choose the plans first)'}.")

    def _basis(self):
        return design_mod.DesignBasis.from_dict(self.p.basis)

    def _checks(self, only=None) -> dict:
        out = []
        for lv, r in zip(self.p.levels, self.p.analysis()):
            if only is not None and lv is not only:
                continue
            issues = r.get("issues", [])
            out.append({"level": lv.ga.name, "plan_id": lv.ga.plan_id, "over": lv.plan.title,
                        "columns": len(r["columns"]), "beams": len(r["beams"]), "slabs": len(r["slabs"]),
                        "longest_span_m": round(max((b["span"] for b in r["beams"]), default=0) / 1000, 2),
                        "errors": [i["message"] for i in issues if i["severity"] == "error"],
                        "warnings": [i["message"] for i in issues if i["severity"] == "warning"][:25],
                        "info": len([i for i in issues if i["severity"] == "info"])})
        return {"levels": out, "errors": sum(len(x["errors"]) for x in out),
                "warnings": sum(len(x["warnings"]) for x in out)}

    # --- the tools ---------------------------------------------------------------------------------------------

    def t_project_overview(self) -> str:
        p = self.p
        s = p.summary_dict()
        results = design_mod.load_results(p)
        g = p.grid
        code = (p.basis or {}).get("design_code")
        manifest = details_mod.load_manifest(p)
        out = {
            "file": s["file"], "units": s["unit"],
            "views": [{"id": v["id"], "title": v["title"], "kind": v["kind"], "framed": v["include"], "order": v["order"]}
                      for v in s["views"]],
            "drawing_is_a_ga": bool(s["ga_detected"]), "mode": s["mode"],
            "grid": None if g is None else {
                "vertical": [a.label for a in g.v], "horizontal": [a.label for a in g.h],
                "spacings_m": {"vertical": [round((b.pos - a.pos) / 1000, 2) for a, b in zip(g.v, g.v[1:])],
                               "horizontal": [round((b.pos - a.pos) / 1000, 2) for a, b in zip(g.h, g.h[1:])]},
                "notes": g.notes[:10]},
            "levels": [{"name": lv["name"], "plan_id": lv["plan_id"], "over": lv["over"], "walls_above_from": lv["above"]}
                       for lv in s["levels"]],
            "has_ga": s["has_ga"], "roof": s["roof"] or None,
            "design_code": code, "design_code_name": info(code)["name"] if code else None,
            "codes_available": [c["key"] + ": " + c["name"] for c in listing()],
            "basis": {k: v for k, v in self._basis().to_dict().items() if k in BASIS_FIELDS + ("storey_heights", "design_code")},
            "design": None if not results else {"ran": results.get("ran"), "counts": results.get("counts"),
                                                "analysis": results.get("analysis_engine", "STAAD.Pro")},
            "design_current": results is not None and details_mod.stale(p, results) is None,
            "drawings": None if not manifest else [d.get("title") or d.get("key") for d in manifest.get("drawings", [])],
            "decisions": p.decisions or {},
        }
        return json.dumps(out, default=str)

    def t_choose_plans(self, plans: list) -> str:
        try:
            self.p.set_plans([{k: v for k, v in c.items() if v is not None} for c in plans])
        except (KeyError, ValueError) as exc:
            raise ToolError(f"Could not set the plans: {exc}")
        self.p.save()
        return json.dumps({"levels": [f"{lv.ga.name} over {lv.plan.title}" for lv in self.p.levels]})

    def t_use_existing_ga(self, use: bool) -> str:
        if use:
            report = self.p.use_existing_ga()
            self.p.save()
            return json.dumps({"read": report}, default=str)[:6000]
        self.p.create_new_ga()
        self.p.save()
        return "A new GA will be laid out over the plans."

    def _ai_progress(self, stage, detail):
        if stage == "thinking":
            self.progress("Studio's GA engineer is studying the plans", str(detail)[-300:])
        else:
            self.progress("Studio's GA engineer is drawing the GA", f"{detail:,} characters")

    def t_propose_ga(self, instruction: Optional[str], thorough: bool) -> str:
        if self.ga_maker is not None:
            self.progress("Laying out the demo GA", "a column at every grid intersection, beams on the grid lines")
            try:
                out = self.ga_maker(self.p)
            except ValueError as exc:
                raise ToolError(str(exc))
        else:
            out = ai.generate(self.p, instruction or None, progress=self._ai_progress, thorough=thorough)
        self.p.save()
        return json.dumps({"summary": out["summary"], "notes": out["notes"], "checks": self._checks()})

    def t_revise_ga(self, instruction: str) -> str:
        out = ai.revise(self.p, instruction, progress=self._ai_progress)
        self.p.save()
        return json.dumps({"reply": out["reply"], "changed": out["changed"], "checks": self._checks()})

    def t_edit_ga(self, level: str, op: str, at: str, to: Optional[str]) -> str:
        lv, g, p = self._level(level), self.p.grid, self.p
        if g.parse(at) is None or (to is not None and g.parse(to) is None):
            raise ToolError(f"{at if g.parse(at) is None else to} is not a grid intersection.")
        p.checkpoint()
        try:
            if op == "add_column":
                lv.ga.columns.setdefault(at, {"reason": "Placed by the agent.", "source": "ai"})
            elif op == "remove_column":
                lv.ga.columns.pop(at, None)
            elif op in ("add_beam", "remove_beam"):
                if to is None:
                    raise ToolError("A beam needs both ends.")
                lv.ga.set_beam(g, at, to, op == "add_beam")
            else:
                if to is None:
                    raise ToolError("A slab rectangle needs two opposite corners.")
                if op == "add_slabs":
                    lv.ga.fill_slabs(g, at, to, reason="Placed by the agent.", source="ai")
                else:
                    a, b = g.parse(at), g.parse(to)
                    for i in range(min(a[0], b[0]), max(a[0], b[0])):
                        for j in range(min(a[1], b[1]), max(a[1], b[1])):
                            lv.ga.slabs.pop(g.bay_name(i, j), None)
                p._facts = {}
        except (ValueError, KeyError) as exc:
            p.undo()
            p.redo_stack.clear()
            raise ToolError(str(exc).strip("'\""))
        p.save()
        return json.dumps(self._checks(lv))

    def t_get_checks(self, level: Optional[str]) -> str:
        return json.dumps(self._checks(self._level(level) if level else None))

    def t_look_at_level(self, level: str) -> list:
        lv = self._level(level)
        png = self.p.image(lv.plan.id, with_ga=True, long_side=1400)
        return [{"type": "text", "text": f"{lv.ga.name} framing over {lv.plan.title}:"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                             "data": base64.standard_b64encode(png).decode("ascii")}}]

    def t_set_design_code(self, code: str) -> str:
        p = self.p
        p.basis = {**self._basis().to_dict(), "design_code": code, **info(code)["steel"], **info(code).get("covers", {})}
        p.save()
        missing = [part for part in ("frame", "slabs", "foundations", "stairs", "details", "calcs") if not ready(code, part)]
        return f"Design code: {info(code)['name']}." + (" Not yet available: " + "; ".join(not_ready(code, m) for m in missing)
                                                        if missing else "")

    def t_set_design_basis(self, values: dict) -> str:
        given = {k: v for k, v in values.items() if v is not None}
        for k, v in given.items():
            if k == "storey_heights":
                if not all(isinstance(h, (int, float)) and 2.0 <= h <= 8.0 for h in v):
                    raise ToolError("Storey heights are floor to floor, in metres (2–8 m).")
            elif not isinstance(v, (int, float)) or v < 0:
                raise ToolError(f"{k} must be a positive number.")
        self.p.basis = {**self._basis().to_dict(), **given}
        self.p.save()
        return "Design basis now: " + json.dumps({k: v for k, v in self.p.basis.items()
                                                  if k in BASIS_FIELDS + ("storey_heights", "design_code")})

    def t_run_design(self) -> str:
        p = self.p
        checks = self._checks()
        if checks["errors"]:
            raise ToolError("Fix the GA's errors first: " + json.dumps([e for lv in checks["levels"] for e in lv["errors"]][:10]))
        if not (p.basis or {}).get("design_code"):
            raise ToolError("Set the design code first (ask the engineer unless the brief gives it).")
        try:
            out = design_mod.run_until_settled(p, self.progress)
        except (design_mod.ModelError, design_mod.StaadError) as exc:
            raise ToolError(str(exc))
        p.save()
        return json.dumps(summarise_design(out, p.decisions))

    def t_answer_design_question(self, key: str, choice, section: Optional[list]) -> str:
        try:
            out = decide(self.p, key, choice, section)
        except ValueError as exc:
            raise ToolError(str(exc))
        self.p.save()
        res = out.get("results")
        fnd = ((res or {}).get("elements") or {}).get("foundation")
        return json.dumps({"recorded": {key: choice}, "foundation": _foundation_summary(fnd) if fnd else None,
                           "note": "Beam answers take effect on the next run_design." if key.startswith("beam:") else ""})

    def t_set_title_block(self, **fields) -> str:
        for k, v in fields.items():
            if v:
                self.p.info[k] = str(v)[:120]
        self.p.save()
        details_mod.apply_info(self.p)
        return "Title block: " + json.dumps({k: self.p.info.get(k) for k in fields})

    def t_make_drawings(self) -> str:
        p = self.p
        results = design_mod.load_results(p)
        why = details_mod.stale(p, results)
        if why:
            raise ToolError(why)
        if not ready(code_of(p.basis or {}), "details"):
            raise ToolError(not_ready(code_of(p.basis or {}), "details"))
        try:
            manifest = details_mod.run(p, results, self._basis(), progress=self.progress)
        except details_mod.DetailError as exc:
            raise ToolError(str(exc))
        drawings = manifest.get("drawings", [])
        return json.dumps({"drawings": [{"number": d.get("number"), "title": d.get("title"), "sheets": d.get("sheets"),
                                         "notes": (d.get("notes") or [])[:5]} for d in drawings],
                           "notes": (manifest.get("notes") or [])[:10]}, default=str)

    def t_make_calc_sheets(self) -> str:
        from .. import calcsheets
        from ..project import home_of
        p = self.p
        results = design_mod.load_results(p)
        if not results or not results.get("levels"):
            raise ToolError("Run the design first.")
        if not ready(code_of(p.basis or {}), "calcs"):
            raise ToolError(not_ready(code_of(p.basis or {}), "calcs"))
        out = calcs_path(p)
        out.parent.mkdir(parents=True, exist_ok=True)
        made = calcsheets.make(p, results, self._basis(), out, stale=details_mod.stale(p, results),
                               progress=lambda n, t: self.progress("Writing the calculation sheets", f"sheet {n} of {t}"))
        return json.dumps({"sheets": made["sheets"], "status": made["status"], "failed": made["failed"]}, default=str)

    def t_ask_engineer(self, question: str, why: str, options: list) -> str:
        return self.ask(question, why, options)


def calcs_path(p):
    from ..project import home_of
    return home_of(p) / "exports" / f"{p.sheet.source.stem} - design calculations.pdf"


def _foundation_summary(fnd: dict) -> dict:
    """The foundation system, who chose it, the choices (key "foundation"), and the design's own summary lines."""
    return {"system": fnd.get("system"), "chosen_by": fnd.get("chosen_by"),
            "choices": [s.get("key") for s in fnd.get("systems") or []], "summary": (fnd.get("calc") or [])[:4],
            "notes": (fnd.get("notes") or [])[:5], "footprint_m2": fnd.get("footprint"), "covered_m2": fnd.get("covered")}


def summarise_design(out: dict, decisions: dict) -> dict:
    """What the agent needs from a design run: counts, what failed and why, the questions, the GA changes."""
    failed, questions = [], []
    for lv in out.get("levels", []):
        for kind in ("beams", "columns"):
            for m in lv.get(kind, []):
                if not m.get("ok"):
                    failed.append({"level": lv["name"], "member": m["id"], "key": m["key"], "section": m["section"],
                                   "problems": (m.get("problems") or [])[:3]})
                if m.get("question"):
                    questions.append({"key": m["key"], "member": m["id"], "level": lv["name"], "question": m["question"]})
    elements = out.get("elements") or {}
    fnd = elements.get("foundation")
    stairs = elements.get("stairs") or []
    return {"analysis": out.get("analysis_engine", "STAAD.Pro"), "rounds": out.get("rounds"), "counts": out.get("counts"),
            "ga_changes": (out.get("ga_changes") or [])[:30], "failed": failed[:30], "questions": questions[:20],
            "foundation": _foundation_summary(fnd) if fnd else None,
            "stairs": [{"key": "stair:" + str(s.get("key")), "scheme": s.get("scheme"), "ok": s.get("ok"),
                        "schemes": [x.get("key") for x in s.get("schemes") or []], "problems": (s.get("problems") or [])[:3]}
                       for s in stairs][:6],
            "totals_kN": out.get("totals"), "notes": (out.get("notes") or [])[:10],
            "decisions_so_far": decisions or {}}
