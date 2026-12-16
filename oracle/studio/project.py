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
import re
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


def home_of(project) -> Path:
    """The folder a project's files live in: projects/ on the desktop, the visitor's own folder on the hosted Studio."""
    return getattr(project, "_home", None) or PROJECT_DIR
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
    if key == "PENTHOUSE":
        return "Penthouse floor"
    if key == "MEZZANINE":
        return "Mezzanine"
    return "Level"


_GA_WORDS = re.compile(r"\b(GENERAL\s+ARRANGEMENTS?|G\.?\s?A\.?|FRAMING|STRUCTURAL|SLAB|BEAM|LAYOUT|PLAN|DRAWING)\b|[-–:]", re.I)


def _names_a_level(title: str) -> bool:
    """Whether a view's title says which storey it is ("PENT FLOOR GA" does; "Audit plan" does not)."""
    from oracle.interpretation.naming import LevelNamer, classify_title
    info = classify_title(title or "", LevelNamer())
    return bool(info and info.levels)


def _label_ok(label: str) -> bool:
    """A grid label: letters and digits, with primes as drawings write them (3', 15`, 15``)."""
    core = label.rstrip("'`´’″")
    return bool(core) and core.isalnum()


def title_level_name(title: str) -> Optional[str]:
    """The level a GA view's title names, in its own words: "PENT FLOOR GENERAL ARRANGEMENT" -> "Pent floor"."""
    words = " ".join(_GA_WORDS.sub(" ", title or "").split())
    if not words or len(words) > 30:
        return None
    return words[0].upper() + words[1:].lower()


def level_prefix(key: Optional[str]) -> str:
    if key == "GROUND":
        return "G"
    if key == "PENTHOUSE":
        return "P"                  # not "R": a penthouse floor is a floor, with slab, not a roof
    if key == "MEZZANINE":
        return "M"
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
    def __init__(self, sheet: Sheet, home: Optional[Path] = None):
        self.sheet = sheet
        self._home: Optional[Path] = Path(home) if home else None   # None: projects/ (PROJECT_DIR), read when used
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
        self.removed_axes: list = []     # labels (as drawn) of the drawing's grid lines the engineer deleted
        self.renamed_axes: dict = {}     # drawn label -> the engineer's label
        self.mode: str = "architecture"  # "architecture": lay out a GA over the plans; "ga": the drawing is the GA
        self.mode_chosen: bool = False
        from .ga_import import detect_ga
        self.detected = detect_ga(sheet)
        self.history: list = []
        self.redo_stack: list = []
        self.updated = _now()
        self._facts: dict = {}
        self.setup()

    @property
    def home(self) -> Path:
        """The folder the project's files live in: projects/ on the desktop, the visitor's own when hosted."""
        return self._home or PROJECT_DIR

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
        renamed, removed = getattr(self, "renamed_axes", {}), set(getattr(self, "removed_axes", []))
        self.grid.v = [a for a in self.grid.v if a.label not in removed]
        self.grid.h = [a for a in self.grid.h if a.label not in removed]
        for a in self.grid.v + self.grid.h:
            a.label = renamed.get(a.label, a.label)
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
        merged = self._merge_grids(grids, master.id)
        if keep:
            self._keep_used_lines(keep, grids)
        storeys =sorted([p for p in self.sheet.plans if p.include], key=lambda p: p.order)
        keep = keep or {}
        self.levels = []
        for k, plan in enumerate(plans):
            if self.mode == "ga":
                key, above = plan.level_key or f"FLOOR:{k + 1}", None
            else:
                above = next((p for p in storeys if p.order > plan.order), None)
                key = above.level_key if above is not None else "ROOF"
            name = (title_level_name(plan.title) if self.mode == "ga" and _names_a_level(plan.title) else None) or level_name(key)
            ga = keep.get(plan.id) or LevelGA(plan.id, name, level_prefix(key))
            ga.name, ga.prefix = name, level_prefix(key)
            self.levels.append(Level(ga, plan, above if above is not None and above.kind != "roof" else None))
        if merged and keep:
            # a GA kept from before a line joined the grid: split what it stored across that line (a GA made
            # with the line already has nothing spanning it, so this changes nothing on a reload)
            from .roof import remap_after_insert
            for orient, label in merged:
                axes = self.grid.v if orient == "V" else self.grid.h
                k = next(n for n, x in enumerate(axes) if x.label == label)
                if 0 < k < len(axes) - 1:
                    remap_after_insert(self, orient, k)

    def _keep_used_lines(self, keep: dict, grids: dict) -> None:
        """A grid line the GA still uses stays in the grid when the view that drew it is no longer framed (else
        the elements on it would drop out of the model unseen): it is taken back from any plan view that draws it."""
        g = self.grid
        have = {a.label for a in g.v + g.h}
        used: set = set()
        for ga in keep.values():
            for key in list(ga.columns) + list(ga.beams) + list(ga.slabs) + list(ga.openings):
                used.update(t for t in re.split(r"[~/-]", key) if t)
        missing = used - have - set(getattr(self, "removed_axes", []))
        if not missing:
            return
        for view in self.sheet.plans:
            if not missing:
                break
            other = grids.get(view.id) or extract_grid(self.sheet, view)
            if other.source != "drawn":
                continue
            shift = self.shifts.get(view.id) or align_to(g, other) or (0.0, 0.0)
            for orient, axes, d in (("V", other.v, shift[0]), ("H", other.h, shift[1])):
                mine = g.v if orient == "V" else g.h
                for a in axes:
                    if a.label in missing and not any(abs(b.pos - (a.pos + d)) < 300 for b in mine):
                        g.insert(orient, round(a.pos + d, 1), a.label)
                        missing.discard(a.label)
                        g.notes.append(f"Grid line {a.label} is kept from the {view.title.lower()}: the GA uses it.")

    def _merge_grids(self, grids: dict, master_id: str) -> list:
        """A grid line drawn on some framed views only (a line that serves one floor) joins the building grid, by
        its label, where the view that draws it puts it. Returns [(orient, label)] of the lines it added."""
        from .grid import _made_up
        g = self.grid
        added: list = []
        if g.source != "drawn" or _made_up(g):
            return added
        framed = {p.id for p in self.framed_plans}
        removed = set(getattr(self, "removed_axes", []))
        for pid, other in grids.items():
            if pid == master_id or pid not in framed or other.source != "drawn" or _made_up(other):
                continue
            sx, sy = self.shifts.get(pid, (0.0, 0.0))
            for orient, axes, d in (("V", other.v, sx), ("H", other.h, sy)):
                mine = g.v if orient == "V" else g.h
                for a in axes:
                    if a.label in removed or a.label.startswith(orient) and a.label[1:].isdigit():
                        continue                                 # deleted by the engineer, or a made-up name
                    if any(b.label == a.label for b in g.v + g.h) or any(abs(b.pos - (a.pos + d)) < 300 for b in mine):
                        continue
                    g.insert(orient, round(a.pos + d, 1), a.label)
                    added.append((orient, a.label))
                    g.notes.append(f"Grid line {a.label} is drawn on the {self.sheet.view(pid).title.lower()} only; "
                                   "it is part of the building grid.")
        return added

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
        added = self._grid_for_off_grid_beams(report)
        if added:                                       # read the GA again, on the grid with its new lines
            self.setup()
            report = import_levels(self)
        parts = [f"{l['name']}: {l['columns']} columns, {l['beam_segments']} beam segments, {l['slab_bays']} slab bays"
                 + (f", {l['void_bays']} void bay{'s' if l['void_bays'] != 1 else ''}" if l.get("void_bays") else "")
                 + (f", {l['stair_bays']} stair bay{'s' if l['stair_bays'] != 1 else ''}" if l.get("stair_bays") else "")
                 for l in report["levels"]]
        text = "Read the existing GA, bottom to top. " + "; ".join(parts) + "."
        check = []
        if report["off_grid_columns"]:
            check.append(f"{report['off_grid_columns']} column(s) are off the grid and were not read.")
        if added:
            text += (f" Added grid line{'s' if len(added) > 1 else ''} {', '.join(added)} for beams drawn off the grid; "
                     "rename or delete them on the Grid step.")
        for l in report["levels"]:
            off = l.get("off_grid") or []
            if off:
                check.append(f"{l['name']}: {len(off)} beam{'s are' if len(off) != 1 else ' is'} drawn off the grid and "
                             f"not read ({'; '.join(off[:4])}{'; …' if len(off) > 4 else ''}). To include one, add a grid "
                             "line there with the Grid tool (Osnap picks the beam's end) and draw the beam on it.")
            if l.get("unlabelled_areas"):
                check.append(f"{l['name']}: {l['unlabelled_areas']} area(s) closed in by beams carry no panel label, so "
                             "they were left without slab (a pergola or a light well, say). Add slab with the Slab tool if "
                             "one is meant.")
        check += [n for n in (self.grid.notes if self.grid else []) if "bubble" in n or "drawn on the" in n]
        if check:
            text += " To check: " + " ".join(check)
        text += " Every member starts at the standard initial size; the Design step sets the real ones."
        self.chat.append({"role": "note", "text": text})
        return report

    def _grid_for_off_grid_beams(self, report: dict) -> list:
        """A grid line under every beam the GA draws off the grid (the office's rule: Studio adds them, named after
        the line before them, "3a"), so the beam is read and designed like any other. Lines the beams of several
        levels share are added once. Returns the labels added."""
        from .ga_import import SNAP_BEAM_MM
        if self.grid is None:
            return []
        lines = []
        for lv in report.get("levels", []):
            for orient, pos, lo, hi in lv.get("off_grid_lines") or []:
                across = [a.pos for a in (self.grid.h if orient == "V" else self.grid.v)]
                if not any(min(hi, b) - max(lo, a) >= 0.6 * (b - a) for a, b in zip(across, across[1:])):
                    continue                            # a stub that frames into nothing: it would not be read

                same = next((q for q in lines if q[0] == orient and abs(q[1] - pos) < 150), None)
                if same is None:
                    lines.append([orient, pos])
        added = []
        for orient, pos in lines:
            axes = self.grid.v if orient == "V" else self.grid.h
            if any(abs(a.pos - pos) < SNAP_BEAM_MM for a in axes):
                continue                                # snapped to a line already (or one just added)
            if not axes or pos < min(a.pos for a in axes) - 3000 or pos > max(a.pos for a in axes) + 3000:
                continue                                # far outside the building: not a beam of it
            k = self.grid.insert(orient, round(pos, 1))
            ax = axes[k]
            self.extra_axes.append({"orient": orient, "pos": ax.pos, "label": ax.label})
            added.append(ax.label)
        return added

    def create_new_ga(self) -> None:
        self.mode, self.mode_chosen = "architecture", True

    def facts(self, plan: PlanView):
        if plan.id not in self._facts:
            f = plan_facts(self.sheet, plan, self.grid, self.shifts.get(plan.id, (0.0, 0.0)))
            # stairwells the engineer or the imported GA marked, where no stair is drawn: a stair zone each
            lv = next((l for l in self.levels if l.plan.id == plan.id), None)
            if lv is not None and self.grid is not None and lv.ga.openings:
                from .grid import _union_boxes
                from .ga import _bays
                bays = _bays(self.grid)
                boxes = [[self.grid.v[i].pos, self.grid.h[j].pos, self.grid.v[i + 1].pos, self.grid.h[j + 1].pos]
                         for name, meta in lv.ga.openings.items() if meta.get("kind") == "stair" and name in bays
                         for i, j in [bays[name]]]
                for b in _union_boxes(boxes, 1.0):
                    if not any(b[0] < s[2] and s[0] < b[2] and b[1] < s[3] and s[1] < b[3] for s in f.stairs):
                        f.stairs.append(tuple(b))
            self._facts[plan.id] = f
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
            if c.get("title") is not None:
                self.rename_plan(v, str(c["title"]))
            v.include = bool(c.get("include", v.include))
            if c.get("order") is not None:
                v.order = float(c["order"])
            if v.include and v.kind not in ("floor", "roof"):
                v.kind = "floor" if v.kind in ("other_plan", "other") else v.kind
        self.checkpoint()
        self.setup(keep={lv.ga.plan_id: lv.ga for lv in self.levels})

    @staticmethod
    def rename_plan(v, title: str) -> None:
        """The engineer's name for a view. A name that says which floor it is ("Second floor plan") also sets the
        level it frames; the drawing's own title is kept to find the view again when the project reopens."""
        from oracle.interpretation.naming import LevelNamer, classify_title
        title = " ".join(title.split())
        if not title:
            raise ValueError("A plan needs a name.")
        if len(title) > 80:
            raise ValueError("Keep the name under 80 characters.")
        if title == v.title:
            return
        if not v.drawn_title:
            v.drawn_title = v.title
        v.title = title
        if title == v.drawn_title:
            v.drawn_title = ""
        info = classify_title(title, LevelNamer())
        if info and info.levels:
            v.level_key = info.levels[0].key
            if v.level_key == "ROOF" and v.kind in ("floor", "other_plan", "other"):
                v.kind = "roof"
            elif v.level_key != "ROOF" and v.kind in ("roof", "other_plan", "other"):
                v.kind = "floor"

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
            if len(label) > 6 or not _label_ok(label):
                raise ValueError("A grid label is up to 6 letters or numbers, e.g. 3a or D1.")
            if any(a.label.lower() == label.lower() for a in self.grid.v + self.grid.h):
                raise ValueError(f"There is already a grid line {label}.")
        k = insert_line(self, orient, pos, label)
        return axes[k].label

    def remove_grid(self, label: str) -> None:
        """Take away a grid line, added in Studio or from the drawing. Refused while a column stands on it; beams
        along it go, and beams and slabs it had split are joined up again."""
        from .roof import remove_line
        if self.grid is None:
            raise ValueError("There is no grid yet: choose the plans first.")
        axis = next((a for a in self.grid.v + self.grid.h if a.label == label), None)
        if axis is None:
            raise ValueError(f"There is no grid line {label}.")
        if len(self.grid.v if axis.orient == "V" else self.grid.h) <= 2:
            raise ValueError("The grid needs at least two lines each way.")
        extra = any(ax["label"] == label for ax in self.extra_axes)
        remove_line(self, axis.orient, label)
        if not extra:
            drawn = next((k for k, v in self.renamed_axes.items() if v == label), label)
            self.renamed_axes.pop(drawn, None)
            self.removed_axes.append(drawn)

    def rename_grid(self, old: str, new: str) -> None:
        """Give a grid line a new label; every column, beam, slab, size and roof zone on it follows."""
        import re
        if self.grid is None:
            raise ValueError("There is no grid yet: choose the plans first.")
        new = (new or "").strip()
        axis = next((a for a in self.grid.v + self.grid.h if a.label == old), None)
        if axis is None:
            raise ValueError(f"There is no grid line {old}.")
        if new == old:
            return
        if not new or len(new) > 6 or not _label_ok(new):
            raise ValueError("A grid label is up to 6 letters or numbers, e.g. 3a or D1.")
        if any(a.label.lower() == new.lower() and a is not axis for a in self.grid.v + self.grid.h):
            raise ValueError(f"There is already a grid line {new}.")
        # a label is letters, digits and primes (' ` ´ ’ ″): 14` must not match inside 14``
        word = re.compile(r"(?<![A-Za-z0-9'`´’″])" + re.escape(old) + r"(?![A-Za-z0-9'`´’″])")

        def sub(s):
            if not isinstance(s, str):
                return s
            s = word.sub(new, s)
            # a beam segment's key is its two ends in text order (ga.seg_key), and the new name can sort the other
            # way round ("C/1~Da/1" -> "C'/1~C/1"); a key left unsorted is never found, and its beam drops out
            ends = s.split("~")
            return "~".join(sorted(ends)) if len(ends) == 2 and ":" not in s else s

        def keys(d):
            return {sub(k): v for k, v in d.items()}
        for lv in self.levels:
            ga = lv.ga
            ga.columns, ga.beams, ga.slabs = keys(ga.columns), keys(ga.beams), keys(ga.slabs)
            ga.sizes, ga.sized_by, ga.openings = keys(ga.sizes), keys(ga.sized_by), keys(ga.openings)
        for z in (self.roof or {}).get("zones", []):
            z["from"], z["to"] = sub(z.get("from", "")), sub(z.get("to", ""))
        if isinstance(self.decisions.get("dismissed"), list):
            self.decisions["dismissed"] = [sub(k) for k in self.decisions["dismissed"]]
        axis.label = new
        extra = next((ax for ax in self.extra_axes if ax["label"] == old), None)
        if extra is not None:
            extra["label"] = new
        else:
            drawn = next((k for k, v in self.renamed_axes.items() if v == old), old)
            if drawn == new:
                self.renamed_axes.pop(drawn, None)
            else:
                self.renamed_axes[drawn] = new
        self._facts = {}

    # --- undo --------------------------------------------------------------------------------------------------

    def _state(self) -> str:
        return json.dumps({"levels": [lv.ga.to_dict() for lv in self.levels],
                           "grid": self.grid.to_dict() if self.grid is not None else None,
                           "extra_axes": list(self.extra_axes), "removed_axes": list(self.removed_axes),
                           "renamed_axes": dict(self.renamed_axes), "roof": self.roof, "decisions": self.decisions})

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
            self.removed_axes = list(data.get("removed_axes", []))
            self.renamed_axes = dict(data.get("renamed_axes", {}))
            if "roof" in data:
                self.roof = data["roof"] or {}
            if "decisions" in data:
                self.decisions = data["decisions"] or {}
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
        return self.home / (self.sheet.source.stem + ".studio.json")

    def save(self, path: Optional[Path] = None) -> Path:
        path = Path(path or self.default_path())
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"format": FORMAT, "drawing": str(self.sheet.source), "saved": _now(),
                "plans": [{"id": v.id, "title": v.title, "include": v.include, "order": v.order,
                           **({"drawn": v.drawn_title} if v.drawn_title else {})} for v in self.sheet.views],
                "levels": [lv.ga.to_dict() for lv in self.levels], "chat": self.chat, "summary": self.summary,
                "design_basis": self.basis, "info": self.info, "decisions": self.decisions, "mode": self.mode, "mode_chosen": self.mode_chosen, "roof": self.roof,
                "extra_axes": self.extra_axes, "removed_axes": self.removed_axes, "renamed_axes": self.renamed_axes}
        tmp = path.with_suffix(".tmp")
        from .design import _plain
        tmp.write_text(json.dumps(data, indent=1, default=_plain), encoding="utf-8")
        tmp.replace(path)
        return path

    @classmethod
    def open(cls, drawing, *, restore: bool = True, home: Optional[Path] = None) -> "Project":
        """Open a drawing; if a saved Studio project for it exists, restore the plan choice and the GA."""
        project = cls(open_sheet(drawing), home=home)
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
        self.removed_axes = list(data.get("removed_axes", []))
        self.renamed_axes = dict(data.get("renamed_axes", {}))
        self.roof = data.get("roof", {}) or {}
        self.mode_chosen = bool(data.get("mode_chosen", False)) or any(d.get("columns") for d in data.get("levels", []))
        by_title = {v.title: v for v in self.sheet.views}
        for p in data.get("plans", []):
            drawn = p.get("drawn") or p["title"]
            v = next((x for x in self.sheet.views if x.id == p["id"] and x.title == drawn), None) or by_title.get(drawn)
            if v is not None:
                if p.get("drawn"):
                    self.rename_plan(v, p["title"])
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
