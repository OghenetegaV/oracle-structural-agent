"""Oracle Studio — Sheet

Purpose:
    Opens an architectural DWG/DXF and turns it into what Studio works with: the unit scale, the list of
    views on the sheet (with the floor plans picked out, ordered bottom to top, and the obvious ones
    pre-selected), and each plan's linework in plan-local millimetres grouped by what it is (walls,
    doors, windows, stairs, grid, text...).

Role in Oracle:
    Oracle Studio's front door. It reuses the proven parts of the interpretation layer (layer
    classification, view segmentation, unit detection, title reading) and nothing downstream of them.

Dependencies:
    oracle.ingestion (load_sheet), oracle.interpretation (layers, segmentation, units, naming).

Consumers:
    oracle.studio.project, oracle.studio.grid, oracle.studio.raster, tests.

Status:
    Oracle Studio.

Migration/Notes:
    A plan's local frame has its origin at the plan's lower-left corner, in millimetres, y up (CAD
    convention). Views are only as good as the segmentation; the engineer can change which ones are
    framed and in what order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from oracle.ingestion.render import Linework, load_sheet
from oracle.interpretation.layers import classify_layers
from oracle.interpretation.naming import LevelNamer, classify_title
from oracle.interpretation.segmentation import segment
from oracle.interpretation.units import detect_units

# display groups, drawn in this order (first = underneath)
GROUPS = ("other", "furniture", "text", "dimension", "window", "door", "stair", "column", "wall", "grid")

_GROUP_OF = {
    "wall": "wall", "wall_external": "wall", "wall_internal": "wall", "unknown_wall_related": "wall",
    "column": "column", "structure": "column",
    "door": "door", "window": "window",
    "stair": "stair", "ramp": "stair", "lift": "stair", "handrail": "stair",
    "grid": "grid", "grid_label": "grid",
    "furniture": "furniture", "sanitary": "furniture", "casework": "furniture", "equipment": "furniture",
    "plumbing": "furniture", "interiors": "furniture",
    "dimension": "dimension",
    "text_annotation": "text", "label": "text", "symbol": "text",
}
_SKIP = {"non_plotting", "wall_pattern", "pattern", "title_block", "hidden"}


def group_of(semantic_class: str) -> str:
    if semantic_class in _GROUP_OF:
        return _GROUP_OF[semantic_class]
    if semantic_class.endswith("_label"):
        return "text"
    return "other"


def _level_order(key: Optional[str]) -> float:
    if not key:
        return 500.0
    if key == "GROUND":
        return 0.0
    if key == "ROOF":
        return 1000.0
    if key.startswith("FLOOR:"):
        return float(key.split(":")[1])
    if key.startswith("BASEMENT:"):
        return -float(key.split(":")[1])
    if key == "MEZZANINE":
        return 0.5
    if key == "PENTHOUSE":
        return 900.0                # above every numbered floor, under the roof
    return 500.0


@dataclass
class PlanView:
    id: str
    title: str
    kind: str                       # "floor" | "roof" | "other_plan" | "elevation" | "section" | "other"
    box: tuple                      # file units
    level_key: Optional[str] = None
    order: float = 500.0
    include: bool = False           # framed by Studio
    note: str = ""
    drawn_title: str = ""           # the title on the drawing, when the engineer has renamed the view

    def to_dict(self, factor: float) -> dict:
        return {"id": self.id, "title": self.title, "kind": self.kind, "level_key": self.level_key, "order": self.order,
                "include": self.include, "note": self.note, "drawn_title": self.drawn_title,
                "size_m": [round((self.box[2] - self.box[0]) * factor / 1000, 1), round((self.box[3] - self.box[1]) * factor / 1000, 1)],
                "box": [round(v, 3) for v in self.box]}


@dataclass
class Sheet:
    source: Path
    factor: float                   # file units -> mm
    unit: str
    unit_note: str
    document: object
    linework: Linework
    layer_class: dict
    views: list = field(default_factory=list)

    @property
    def plans(self) -> list:
        return [v for v in self.views if v.kind in ("floor", "roof", "other_plan")]

    def view(self, view_id: str) -> PlanView:
        for v in self.views:
            if v.id == view_id:
                return v
        raise KeyError(view_id)

    # --- coordinates ---------------------------------------------------------------------------------------

    def to_local(self, plan: PlanView, x: float, y: float) -> tuple:
        return ((x - plan.box[0]) * self.factor, (y - plan.box[1]) * self.factor)

    def local_size(self, plan: PlanView) -> tuple:
        return ((plan.box[2] - plan.box[0]) * self.factor, (plan.box[3] - plan.box[1]) * self.factor)

    def _inside(self, plan: PlanView, box: tuple, margin: float = 0.02) -> bool:
        w, h = plan.box[2] - plan.box[0], plan.box[3] - plan.box[1]
        mx, my = w * margin, h * margin
        return (box[0] >= plan.box[0] - mx and box[2] <= plan.box[2] + mx
                and box[1] >= plan.box[1] - my and box[3] <= plan.box[3] + my)

    # --- per-plan content ----------------------------------------------------------------------------------

    def plan_linework(self, plan: PlanView) -> dict:
        """{"groups": {group: [[x, y, x, y, ...], ...]}, "texts": [...]} in plan-local mm."""
        groups: dict = {g: [] for g in GROUPS}
        for layer, pts in self.linework.paths:
            cls = self.layer_class.get(layer, "unknown")
            if cls in _SKIP:
                continue
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            if not self._inside(plan, (min(xs), min(ys), max(xs), max(ys))):
                continue
            flat = []
            for x, y in pts:
                lx, ly = self.to_local(plan, x, y)
                flat += [round(lx), round(ly)]
            groups[group_of(cls)].append(flat)
        texts = []
        for layer, x, y, text, height, rot in self.linework.texts:
            cls = self.layer_class.get(layer, "unknown")
            if cls in _SKIP or not self._inside(plan, (x, y, x, y)):
                continue
            lx, ly = self.to_local(plan, x, y)
            texts.append({"x": round(lx), "y": round(ly), "t": text[:60], "h": round(height * self.factor), "r": round(rot, 1),
                          "g": group_of(cls)})
        return {"groups": groups, "texts": texts}

    def entities_in(self, plan: PlanView, classes: set) -> list:
        """DrawnEntity records of the given semantic classes inside a plan."""
        return [e for e in self.document.entities
                if self.layer_class.get(e.layer) in classes and self._inside(plan, e.box)]


def open_sheet(path) -> Sheet:
    path = Path(path)
    document, linework = load_sheet(path)
    verdicts = classify_layers(document)
    layer_class = {v.name: v.semantic_class for v in verdicts}
    units = detect_units(document)
    regions, _frames, _stray = segment(document.entities, layer_class)
    namer = LevelNamer()
    views = []
    for i, r in enumerate(regions, start=1):
        title = (r.title.text if r.title is not None and r.title.text else "") or f"View {i}"
        info = classify_title(title, namer) if r.title is not None else None
        vtype = r.view_type.value
        level_key = info.levels[0].key if info and info.levels else None
        variant = info.variant if info else None
        if vtype == "floor_plan":
            if level_key == "ROOF":
                kind = "roof"
            elif variant or not level_key:
                kind = "other_plan"
            else:
                kind = "floor"
        elif vtype in ("elevation", "section"):
            kind = vtype
        else:
            kind = "other"
        views.append(PlanView(f"V{i:02d}", title.strip(), kind, tuple(r.box), level_key, _level_order(level_key),
                              note=(f"{variant} view" if variant else "")))
    # the main plan of each level is framed by default; the largest wins when a level has two
    best: dict = {}
    for v in views:
        if v.kind == "floor":
            area = (v.box[2] - v.box[0]) * (v.box[3] - v.box[1])
            if v.level_key not in best or area > best[v.level_key][0]:
                best[v.level_key] = (area, v)
    for _area, v in best.values():
        v.include = True
    if not best:
        # no titled floor plan: the largest view that is not an elevation or section is taken as the plan
        cands = [v for v in views if v.kind not in ("elevation", "section")] or views
        if cands:
            v = max(cands, key=lambda v: (v.box[2] - v.box[0]) * (v.box[3] - v.box[1]))
            v.kind, v.include, v.level_key, v.order = "floor", True, v.level_key or "GROUND", _level_order(v.level_key or "GROUND")
            v.note = "No plan title was found; this view is assumed to be the ground floor plan."
            if v.title.startswith("View "):
                v.title = "Floor plan"
    views.sort(key=lambda v: (0 if v.kind in ("floor", "roof") else 1 if v.kind == "other_plan" else 2, v.order, v.box[0]))
    return Sheet(path, units.estimate.factor_to_mm, units.estimate.unit, units.estimate.note or "", document, linework,
                 layer_class, views)
