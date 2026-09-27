"""Oracle Studio — Project

Purpose:
    One Studio project: the drawing, the plans the engineer chose to frame (in order, bottom to top), the
    single building grid every level is placed on, the GA of each framing level, the conversation with
    the AI, and an undo history. Works out the whole building at once (column numbering shared by all
    levels, column loads accumulated from the top down, what stacks on what) and saves to / reopens
    from a small JSON file next to the drawing's name in projects/.

Role in Oracle:
    Oracle Studio's state. The server calls it; it calls the grid, GA and raster modules.

Dependencies:
    oracle.studio.sheet, grid, ga, raster. Standard library.

Consumers:
    oracle.studio.server, oracle.studio.ai, oracle.studio.export, tests.

Status:
    Oracle Studio.

Migration/Notes:
    Level semantics: framing level k sits on top of the storey drawn on framed plan k. Its columns are
    the ones rising through that storey; its beams and slabs make the floor above (or the roof, for the
    top storey). So "First floor" framing is drawn over the ground floor plan, with the first floor's
    walls checked for support.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .ga import LevelGA, analyse_level
from .loads import table as loads_table
from .grid import Grid, align_to, extract_grid, plan_facts
from .raster import render_plan
from .sheet import PlanView, Sheet, open_sheet

PROJECT_DIR = Path(__file__).resolve().parents[2] / "projects"
FORMAT = "oracle-studio/1"

_ORDINALS = ["Ground", "First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth", "Tenth"]


def level_name(key: Optional[str]) -> str:
    if key == "GROUND":
        return "Ground floor"
    if key == "ROOF":
        return "Roof"
    if key and key.startswith("FLOOR:"):
        n = int(key.split(":")[1])
        return f"{_ORDINALS[n]} floor" if n < len(_ORDINALS) else f"Level {n}"
    if key and key.startswith("BASEMENT:"):
        return f"Basement {key.split(':')[1]}"
    return "Level"


def level_prefix(key: Optional[str]) -> str:
    if key == "GROUND":
        return "G"
    if key and key.startswith("FLOOR:"):
        return key.split(":")[1]
    if key and key.startswith("BASEMENT:"):
        return "B" + key.split(":")[1]
    return "R"


@dataclass
class Level:
    ga: LevelGA
    plan: PlanView                  # the storey below this framing
    above: Optional[PlanView]       # the storey on top of it (walls to support), if drawn


class Project:
    def __init__(self, sheet: Sheet):
        self.sheet = sheet
        self.grid: Optional[Grid] = None
        self.grid_plan_id: Optional[str] = None
        self.shifts: dict = {}           # plan id -> (dx, dy) plan-local -> building grid
        self.levels: list = []
        self.chat: list = []             # {"role": "engineer" | "ai" | "system", "text": ...}
        self.summary: str = ""
        self.basis: dict = {}            # design basis (oracle.studio.staad.DesignBasis as a dict)
        self.info: dict = {}             # the drawings' title block: title, location, drawn/checked/approved by and dates
        self.decisions: dict = {}        # the engineer's answers to the design's questions ("links_150", "dismissed": beam keys)
        self.roof: dict = {}             # {"zones": [{"from", "to", "flow", "why"}], "note", "source"}: the roof's water flow
        self.extra_axes: list = []       # grid lines Studio added (e.g. "1a" for an intermediate roof beam)
        self.mode: str = "architecture"  # "architecture": lay out a GA over the plans; "ga": the drawing is the GA
        self.mode_chosen: bool = False
        from .ga_import import detect_ga
        self.detected = detect_ga(sheet)
        self.history: list = []
        self.redo_stack: list = []
        self.updated = _now()
        self._facts: dict = {}
        self.setup()

    # --- set-up ----------------------------------------------------------------------------------------------

    @property
    def framed_plans(self) -> list:
        if self.mode == "ga":                # every GA view (the roof GA included) is a framing level of its own
            return sorted([p for p in self.sheet.plans if p.include], key=lambda p: p.order)
        return sorted([p for p in self.sheet.plans if p.include and p.kind != "roof"], key=lambda p: p.order)

    def setup(self, keep: Optional[dict] = None) -> None:
        """(Re)build the grid and levels from the plans currently chosen. `keep` maps plan ids to existing
        LevelGA so a GA survives a change of plan choice."""
        plans = self.framed_plans
        self._facts = {}
        if not plans:
            self.grid, self.grid_plan_id, self.shifts, self.levels = None, None, {}, []
            return
        grids = {p.id: extract_grid(self.sheet, p) for p in self.sheet.plans if p.include or p.kind == "roof"}
        master = max(plans, key=lambda p: (grids[p.id].source == "drawn", len(grids[p.id].v) + len(grids[p.id].h), -p.order))
        self.grid, self.grid_plan_id = grids[master.id], master.id
        for ax in getattr(self, "extra_axes", []):
            if not any(a.label == ax["label"] for a in self.grid.v + self.grid.h):
                self.grid.insert(ax["orient"], ax["pos"], ax["label"])
        self.shifts = {master.id: (0.0, 0.0)}
        for pid, g in grids.items():
            if pid != master.id:
                shift = align_to(self.grid, g)
                if shift is None:
                    shift = (0.0, 0.0)
                    self.grid.notes.append(f"{self.sheet.view(pid).title} could not be lined up with the building grid; "
                                           "it is placed by its corner.")
                self.shifts[pid] = shift
        storeys = sorted([p for p in self.sheet.plans if p.include], key=lambda p: p.order)
        keep = keep or {}
        self.levels = []
        for k, plan in enumerate(plans):
            if self.mode == "ga":
                key, above = plan.level_key or f"FLOOR:{k + 1}", None
            else:
                above = next((p for p in storeys if p.order > plan.order), None)
                key = above.level_key if above is not None else "ROOF"
            ga = keep.get(plan.id) or LevelGA(plan.id, level_name(key), level_prefix(key))
            ga.name, ga.prefix = level_name(key), level_prefix(key)
            self.levels.append(Level(ga, plan, above if above is not None and above.kind != "roof" else None))

    def use_existing_ga(self) -> dict:
        """The drawing is a GA: read it in, one framing level per GA view."""
        from .ga_import import ga_views, import_levels
        self.checkpoint()
        self.mode, self.mode_chosen = "ga", True
        chosen = {v.id for v in ga_views(self.sheet)}
        for v in self.sheet.views:
            v.include = v.id in chosen
        self.setup()
        report = import_levels(self)
        parts = [f"{l['name']}: {l['columns']} columns, {l['beam_segments']} beam segments, {l['slab_bays']} slab bays"
                 for l in report["levels"]]
        skipped = []
        if report["off_grid_columns"]:
            skipped.append(f"{report['off_grid_columns']} column(s) off the grid")
        if report["off_grid_beams"]:
            skipped.append(f"{report['off_grid_beams']} beam line(s) off the grid or not straight along it")
        self.chat.append({"role": "note", "text": "Read the existing GA. " + "; ".join(parts)
                          + (f". Not read: {', '.join(skipped)}." if skipped else ".")
                          + " Every member starts at the standard initial size; the Design step sets the real ones."})
        return report

    def create_new_ga(self) -> None:
        self.mode, self.mode_chosen = "architecture", True

    def facts(self, plan: PlanView):
        if plan.id not in self._facts:
            self._facts[plan.id] = plan_facts(self.sheet, plan, self.grid, self.shifts.get(plan.id, (0.0, 0.0)))
        return self._facts[plan.id]

    def level(self, plan_id: str) -> Level:
        for lv in self.levels:
            if lv.ga.plan_id == plan_id:
                return lv
        raise KeyError(f"No framing level for plan {plan_id}.")

    def set_plans(self, choices: list) -> None:
        """choices: [{"id", "include", "order"?}] from the Plans step."""
        for c in choices:
            v = self.sheet.view(c["id"])
            v.include = bool(c.get("include", v.include))
            if c.get("order") is not None:
                v.order = float(c["order"])
            if v.include and v.kind not in ("floor", "roof"):
                v.kind = "floor" if v.kind in ("other_plan", "other") else v.kind
        self.checkpoint()
        self.setup(keep={lv.ga.plan_id: lv.ga for lv in self.levels})

    # --- the engineer's own grid lines -------------------------------------------------------------------------

    def add_grid(self, orient: str, pos: float, label: Optional[str] = None) -> str:
        """A new grid line at `pos` (mm; x for a vertical line, y for a horizontal one), kept with the project.
        Beams and slabs it cuts through are split in two. Returns its label."""
        from .roof import insert_line
        if self.grid is None:
            raise ValueError("There is no grid yet: choose the plans first.")
        if orient not in ("V", "H"):
            raise ValueError("A grid line is vertical (V) or horizontal (H).")
        axes = self.grid.v if orient == "V" else self.grid.h
        near = min(axes, key=lambda a: abs(a.pos - pos))
        if abs(near.pos - pos) < 100:
            raise ValueError(f"That is within 100 mm of grid line {near.label}.")
        label = (label or "").strip() or None
        if label is not None:
            if len(label) > 6 or not label.replace("'", "").isalnum():
                raise ValueError("A grid label is up to 6 letters or numbers, e.g. 3a or D1.")
            if any(a.label.lower() == label.lower() for a in self.grid.v + self.grid.h):
                raise ValueError(f"There is already a grid line {label}.")
        k = insert_line(self, orient, pos, label)
        return axes[k].label

    def remove_grid(self, label: str) -> None:
        """Take away a grid line that was added in Studio. Refused while a column stands on it; beams along it
        go, and beams and slabs it had split are joined up again."""
        from .roof import remove_line
        extra = next((ax for ax in self.extra_axes if ax["label"] == label), None)
        if extra is None:
            raise ValueError(f"Grid line {label} is from the drawing; only lines added in Studio can be removed.")
        remove_line(self, extra["orient"], label)

    # --- undo --------------------------------------------------------------------------------------------------

    def _state(self) -> str:
        return json.dumps({"levels": [lv.ga.to_dict() for lv in self.levels],
                           "grid": self.grid.to_dict() if self.grid is not None else None,
                           "extra_axes": list(self.extra_axes)})

    def checkpoint(self) -> None:
        self.history.append(self._state())
        self.history = self.history[-50:]
        self.redo_stack.clear()
        self.updated = _now()

    def _restore(self, state: str) -> None:
        data = json.loads(state)
        if isinstance(data, dict):
            if data.get("grid") is not None:
                self.grid = Grid.from_dict(data["grid"])
                self._facts = {}
            self.extra_axes = list(data.get("extra_axes", []))
            data = data["levels"]
        by_plan = {d["plan_id"]: LevelGA.from_dict(d) for d in data}
        for lv in self.levels:
            if lv.ga.plan_id in by_plan:
                lv.ga = by_plan[lv.ga.plan_id]

    def undo(self) -> bool:
        if not self.history:
            return False
        self.redo_stack.append(self._state())
        self._restore(self.history.pop())
        return True

    def redo(self) -> bool:
        if not self.redo_stack:
            return False
        self.history.append(self._state())
        self._restore(self.redo_stack.pop())
        return True

    # --- analysis ----------------------------------------------------------------------------------------------

    def numbering(self) -> dict:
        refs = set()
        for lv in self.levels:
            refs |= set(lv.ga.columns)
        g = self.grid

        def key(r):
            i, j = g.parse(r) or (0, 0)
            return (-g.h[j].pos, g.v[i].pos)
        return {r: n for n, r in enumerate(sorted((r for r in refs if g.parse(r) is not None), key=key), start=1)}

    def analysis(self) -> list:
        if not self.levels:
            return []
        numbering = self.numbering()
        results: list = [None] * len(self.levels)
        loads_above: dict = {}
        for k in range(len(self.levels) - 1, -1, -1):
            lv = self.levels[k]
            below = set(self.levels[k - 1].ga.columns) if k > 0 else None
            above_facts = self.facts(lv.above) if lv.above is not None else None
            below_beams = set(self.levels[k - 1].ga.beams) if k > 0 else None
            res = analyse_level(lv.ga, self.grid, self.facts(lv.plan), above_facts, below, loads_above, numbering, below_beams)
            res["title"] = f"{lv.ga.name} framing"
            res["over"] = lv.plan.title
            res["ghost_columns"] = sorted(self.levels[k - 1].ga.columns) if k > 0 else []
            results[k] = res
            loads_above = res["column_loads"]
        return results

    # --- views of the project ---------------------------------------------------------------------------------

    def summary_dict(self) -> dict:
        s = self.sheet
        return {
            "format": FORMAT, "file": s.source.name, "path": str(s.source), "unit": s.unit, "unit_note": s.unit_note,
            "views": [v.to_dict(s.factor) for v in s.views],
            "grid": self.grid.to_dict() if self.grid else None, "grid_plan": self.grid_plan_id,
            "levels": [{"plan_id": lv.ga.plan_id, "name": lv.ga.name, "prefix": lv.ga.prefix, "over": lv.plan.title,
                        "above": lv.above.title if lv.above else None} for lv in self.levels],
            "chat": self.chat[-60:], "summary": self.summary, "can_undo": bool(self.history), "can_redo": bool(self.redo_stack),
            "has_ga": any(lv.ga.columns or lv.ga.beams or lv.ga.slabs for lv in self.levels),
            "mode": self.mode, "ga_detected": self.detected if self.detected and not self.mode_chosen else None,
            "extra_axes": self.extra_axes, "uses": loads_table(), "roof": self.roof, "roof_level": self.levels[-1].ga.plan_id if self.levels and self.levels[-1].ga.is_roof and self.mode != "ga" else None,
        }

    def plan_drawing(self, plan_id: str) -> dict:
        """The architecture of one plan, in building-grid millimetres, for the viewer."""
        plan = self.sheet.view(plan_id)
        dx, dy = self.shifts.get(plan_id, (0.0, 0.0))
        data = self.sheet.plan_linework(plan)
        if dx or dy:
            for group, polys in data["groups"].items():
                data["groups"][group] = [[round(v + (dx if k % 2 == 0 else dy)) for k, v in enumerate(flat)] for flat in polys]
            for t in data["texts"]:
                t["x"], t["y"] = round(t["x"] + dx), round(t["y"] + dy)
        w, h = self.sheet.local_size(plan)
        data["box"] = [round(dx), round(dy), round(w + dx), round(h + dy)]
        facts = self.facts(plan) if self.grid else None
        data["stairs"] = facts.stairs if facts else []
        return data

    def image(self, plan_id: str, with_ga: bool = True, long_side: int = 1568) -> bytes:
        lv = next((l for l in self.levels if l.plan.id == plan_id), None)
        plan = self.sheet.view(plan_id)
        ga, ghosts, title = None, None, plan.title
        if with_ga and lv is not None:
            k = self.levels.index(lv)
            ga = self.analysis()[k]
            title = f"{ga['title']} (from the {plan.title.lower()})" if self.mode == "ga" else f"{ga['title']} over {plan.title}"
            if k > 0:
                ghosts = [self.grid.node(*self.grid.parse(r)) for r in self.levels[k - 1].ga.columns if self.grid.parse(r)]
        return render_plan(self.sheet, plan, self.grid, ga=ga, long_side=long_side, title=title, ghost_columns=ghosts,
                           shift=self.shifts.get(plan_id, (0.0, 0.0)))

    # --- persistence -------------------------------------------------------------------------------------------

    def default_path(self) -> Path:
        return PROJECT_DIR / (self.sheet.source.stem + ".studio.json")

    def save(self, path: Optional[Path] = None) -> Path:
        path = Path(path or self.default_path())
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"format": FORMAT, "drawing": str(self.sheet.source), "saved": _now(),
                "plans": [{"id": v.id, "title": v.title, "include": v.include, "order": v.order} for v in self.sheet.views],
                "levels": [lv.ga.to_dict() for lv in self.levels], "chat": self.chat, "summary": self.summary,
                "design_basis": self.basis, "info": self.info, "decisions": self.decisions, "mode": self.mode, "mode_chosen": self.mode_chosen, "roof": self.roof,
                "extra_axes": self.extra_axes}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(path)
        return path

    @classmethod
    def open(cls, drawing, *, restore: bool = True) -> "Project":
        """Open a drawing; if a saved Studio project for it exists, restore the plan choice and the GA."""
        project = cls(open_sheet(drawing))
        saved = project.default_path()
        if restore and saved.exists():
            try:
                project._load(json.loads(saved.read_text(encoding="utf-8")))
            except (ValueError, KeyError):
                project.chat.append({"role": "system", "text": f"The saved project {saved.name} could not be read; starting fresh."})
        return project

    def _load(self, data: dict) -> None:
        self.mode = data.get("mode", "architecture")
        self.extra_axes = list(data.get("extra_axes", []))
        self.roof = data.get("roof", {}) or {}
        self.mode_chosen = bool(data.get("mode_chosen", False)) or any(d.get("columns") for d in data.get("levels", []))
        by_title = {v.title: v for v in self.sheet.views}
        for p in data.get("plans", []):
            v = next((x for x in self.sheet.views if x.id == p["id"] and x.title == p["title"]), None) or by_title.get(p["title"])
            if v is not None:
                v.include, v.order = p["include"], p["order"]
                if v.include and v.kind in ("other_plan", "other"):
                    v.kind = "floor"
        keep = {d["plan_id"]: LevelGA.from_dict(d) for d in data.get("levels", [])}
        self.setup(keep=keep)
        self.chat = data.get("chat", [])
        self.summary = data.get("summary", "")
        self.basis = data.get("design_basis", {}) or {}
        self.info = data.get("info", {}) or {}
        self.decisions = data.get("decisions", {}) or {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
