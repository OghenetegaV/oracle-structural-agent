"""Oracle Studio — Detail Drawings Run

Purpose:
    Produces the drawing set from the GA and its BS 8110 design, in the order a detailer works: footings (whose
    depth the columns need), foundations, columns, beams, slabs, staircases, the general arrangement of every
    level, and last the starter pages (drawing list and general note), once every sheet is counted. Writes the DXF
    drawings, their bar bending schedules (CSV) and a manifest to projects/details/<drawing>/, renders sheet
    previews on demand, and packs everything into one ZIP.

Role in Oracle:
    The Details step of Oracle Studio (oracle.studio.server).

Dependencies:
    oracle.studio.detailing.*; oracle.studio.design (results, basis).

Consumers:
    oracle.studio.server, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import logging
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

STAGES = ["Checking the design is current", "Designing the footings", "Foundation details", "Column details",
          "Beam details", "Slab design and details", "Staircase design and details", "General arrangement drawings",
          "Drawing list and general note", "Packing the drawings"]

DRAWINGS = [                                    # key, number, title, drawing scale (for previews), in the set's order
    ("starter", "S-001", "Drawing list and general note", 50),
    ("foundations", "S-101", "Foundation details", 50),
    ("columns", "S-301", "Column details", 50),
    ("stairs", "S-501", "Staircase details", 50),
    ("ga", "S-010", "General arrangement", 50),
    ("slabs", "S-401", "Slab details", 100),
    ("beams", "S-201", "Beam details", 50),
]

LIST_NAMES = {                                  # how the drawing list names each drawing (the office's wording)
    "foundations": "FOUNDATION LAYOUT & SECTIONS",
    "columns": "COLUMN REINFORCEMENT DETAILS & SECTIONS",
    "stairs": "STAIRCASE LAYOUT, REINFORCEMENT DETAILS & SECTIONS",
    "slabs": "SLAB REINFORCEMENT DETAILS & SECTIONS",
    "beams": "BEAM REINFORCEMENT DETAILS & SECTIONS",
}


class DetailError(Exception):
    """Detailing cannot start (no design, or the design is out of date)."""


def details_dir(project) -> Path:
    from ..project import home_of
    return home_of(project) / "details" / project.sheet.source.stem


def stale(project, results: Optional[dict]) -> Optional[str]:
    """Why the design results no longer describe the GA, or None when they do."""
    if not results or not results.get("levels"):
        return "Run the analysis and design first (the Design step)."
    from ..codes import code_of, info
    now = code_of(getattr(project, "basis", None) or {})
    was = code_of((results.get("basis") or {}))
    if now != was:
        return (f"The design code is now {info(now)['short']}, but the design ran to {info(was)['short']}: "
                "run the design again.")
    analysis = project.analysis()
    if len(analysis) != len(results["levels"]):
        return "The GA's levels have changed since the design: run the design again."
    for a, r in zip(analysis, results["levels"]):
        ga = {tuple(sorted((b["from"], b["to"]))): tuple(b["section"]) for b in a["beams"]}
        des = {tuple(sorted((b["from"], b["to"]))): tuple(b["section"]) for b in r.get("beams", [])}
        if set(ga) != set(des):
            return f"The beams on {a['title'].replace(' framing', '')} have changed since the design: run the design again."
        if {c["ref"] for c in a["columns"]} != {c["ref"] for c in r.get("columns", [])}:
            return f"The columns on {a['title'].replace(' framing', '')} have changed since the design: run the design again."
        if any(ga[k] != des[k] for k in ga):
            return "Beam sizes have changed since the design: run the design again."
    return None


def run(project, results: dict, basis, progress: Optional[Callable] = None, out_dir: Optional[Path] = None) -> dict:
    from .arrangement import detail_ga
    from .beam import detail_beams
    from .column import detail_columns
    from .foundation import detail_foundations
    from .foundation_design import design_foundations
    from .slab import detail_slabs
    from .stair import detail_stairs
    from .starter import detail_starter

    def step(i, detail=""):
        if progress:
            progress(STAGES[i], detail)

    step(0)
    why = stale(project, results)
    if why:
        raise DetailError(why)
    from ..codes import code_of, not_ready, ready
    from .rules import code_context
    code = code_of(getattr(project, "basis", None) or {})
    if not ready(code, "details"):
        raise DetailError(not_ready(code, "details"))
    with code_context(basis):                       # anchorages, laps and links to the project's code
        return _run(project, results, basis, step, out_dir)


def _run(project, results: dict, basis, step, out_dir) -> dict:
    from .arrangement import detail_ga
    from .beam import detail_beams
    from .column import detail_columns
    from .foundation import detail_foundations
    from .foundation_design import design_foundations
    from .slab import detail_slabs
    from .stair import detail_stairs
    from .starter import detail_starter
    out_dir = out_dir or details_dir(project)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.png"):               # previews of an earlier run
        old.unlink()
    step(1)
    fd = design_foundations(project, results, basis)
    pads = fd.pads
    made = {}
    step(2)
    made["foundations"] = detail_foundations(project, results, basis, out_dir, pads=pads, fd=fd)
    step(3)
    made["columns"] = detail_columns(project, results, basis, out_dir, pads=pads)
    # beams and slabs: one drawing per floor, as the office issues them (S-201, S-202, ...; S-401, S-402, ...)
    per_floor = {"beams": [], "slabs": []}
    step(4)
    n = 0
    for k, lvr in enumerate(results["levels"]):
        if not lvr.get("beams"):
            continue
        n += 1
        m = detail_beams(project, results, basis, out_dir, number=f"S-2{n:02d}", levels=[k])
        if m["bars"]:
            per_floor["beams"].append((k, f"S-2{n:02d}", m))
        else:
            n -= 1
    step(5)
    from .slab import design_slabs
    designed = design_slabs(project, results, basis, project.analysis())
    for n, (k, panels) in enumerate([(k, ps) for k, ps in designed if ps], start=1):
        per_floor["slabs"].append((k, f"S-4{n:02d}", detail_slabs(project, results, basis, out_dir, designed=[(k, panels)],
                                                                  number=f"S-4{n:02d}")))
    step(6)
    made["stairs"] = detail_stairs(project, results, basis, out_dir)
    step(7)
    made["ga"] = detail_ga(project, results, basis, out_dir)
    step(8)
    # the set, in its order: each drawing (key, kind, number, title, scale, what it made)
    issue = []
    for key, number, title, scale in DRAWINGS:
        if key in per_floor:
            for k, num, m in per_floor[key]:
                floor = project.levels[k].ga.name
                issue.append((f"{key}-{k + 1}", key, num, f"{floor} {title[0].lower()}{title[1:]}",
                              scale, m, f"{floor.upper()} {LIST_NAMES[key]}"))
        elif key != "starter":
            issue.append((key, key, number, title, scale, made[key], LIST_NAMES.get(key, "")))
    entries = []
    for key, kind, number, _title, _scale, m, list_name in issue:
        if kind == "ga":
            entries += [(f"{name.upper()} GENERAL ARRANGEMENT", number, 1) for name in m["levels"]]
        else:
            entries.append((list_name, number, m["sheets"]))
    made["starter"] = detail_starter(project, entries, out_dir)
    issue.insert(0, ("starter", "starter", "S-001", "Drawing list and general note", 50, made["starter"], ""))
    step(9)
    drawings = []
    for key, kind, number, title, scale, m, _list_name in issue:
        extra = {k: m[k] for k in ("types", "panels", "stairs", "levels", "rows") if k in m}
        drawings.append({"key": key, "kind": kind, "number": number, "title": title, "scale": scale, "dxf": Path(m["dxf"]).name,
                         "csv": Path(m["csv"]).name if m.get("csv") else None, "sheets": m["sheets"], "bars": m["bars"],
                         "mass": {str(k): v for k, v in m["mass"].items()},
                         "total_kg": round(sum(m["mass"].values()), 1), "notes": list(m.get("notes", []))[:40],
                         **_json_safe(extra)})
    # every bar of every drawing in 3D, as drawn (detailing.rebar3d), for the 3D model
    sets = []
    for _key, _kind, _number, _title, _scale, m, _list_name in issue:
        sets += m.pop("rebar", None) or []
    from .rebar3d import clashes
    try:
        found = clashes(sets)
    except Exception as exc:                                # noqa: BLE001 - the drawings stand without the check
        found = []
        logging.getLogger(__name__).warning("The bar clash check failed: %s", exc)
    (out_dir / REBAR_FILE).write_text(json.dumps({"made": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                  "design_ran": results.get("ran"), "sets": sets, "clashes": found},
                                                 default=lambda v: v.item() if hasattr(v, "item") else str(v)),
                                      encoding="utf-8")
    manifest = {"made": datetime.now(timezone.utc).isoformat(timespec="seconds"), "design_ran": results.get("ran"),
                "drawings": drawings, "total_kg": round(sum(d["total_kg"] for d in drawings), 1),
                "footings": [{"ref": p.ref, "type": p.type, "B": p.B, "h": p.h} for p in pads]}
    from ..design import _plain
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1, default=_plain), encoding="utf-8")
    _zip(project, out_dir, manifest)
    return manifest


REBAR_FILE = "rebar3d.json"


def load_rebar(project, results: Optional[dict]) -> Optional[dict]:
    """The bars of the detail drawings last made, in 3D, with why they no longer match the GA and design (None
    when they do): {"sets", "made", "stale"}; None when no drawings have been made."""
    p = details_dir(project) / REBAR_FILE
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None
    why = stale(project, results)
    if why is None and results and data.get("design_ran") != results.get("ran"):
        why = "The design has run again since the detail drawings were made: make them again (Details step)."
    data["stale"] = why
    return data


def _json_safe(obj):
    return json.loads(json.dumps(obj, default=str))


def _zip(project, out_dir: Path, manifest: dict) -> Path:
    z = out_dir / f"{project.sheet.source.stem} - detail drawings.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for d in manifest["drawings"]:
            for name in (d["dxf"], d["csv"]):
                if name:
                    zf.write(out_dir / name, name)
    return z


def load_manifest(project) -> Optional[dict]:
    p = details_dir(project) / "manifest.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None


def preview(project, key: str, sheet: int) -> Path:
    """The PNG of one sheet of one drawing, rendered the first time it is asked for."""
    from .preview import render_sheets
    manifest = load_manifest(project)
    if not manifest:
        raise DetailError("Make the detail drawings first.")
    d = next((x for x in manifest["drawings"] if x["key"] == key), None)
    if d is None or not 1 <= sheet <= d["sheets"]:
        raise DetailError("No such sheet.")
    out_dir = details_dir(project)
    dxf = out_dir / d["dxf"]
    png = out_dir / f"{dxf.stem} - sheet {sheet}.png"
    if not png.exists() or png.stat().st_mtime < dxf.stat().st_mtime:
        render_sheets(dxf, d["scale"], d["sheets"], out_dir, pick=[sheet])
    return png


def apply_info(project) -> int:
    """Puts the project's title block details (Details step) into the drawings already made, without remaking
    them: every sheet's title block is rewritten, the previews redrawn when next viewed, the ZIP rebuilt."""
    from .sheet import apply_title_block
    manifest = load_manifest(project)
    if not manifest:
        return 0
    out_dir = details_dir(project)
    n = 0
    for d in manifest["drawings"]:
        path = out_dir / d["dxf"]
        if path.exists():
            n += apply_title_block(path, getattr(project, "info", {}) or {}, project.sheet.source.stem)
    for old in out_dir.glob("*.png"):
        old.unlink()
    _zip(project, out_dir, manifest)
    return n


def pdf_name(d: dict) -> str:
    return Path(d["dxf"]).stem + ".pdf"


def set_pdf_path(project) -> Path:
    return details_dir(project) / f"{project.sheet.source.stem} - drawing set.pdf"


def plot(project, key: Optional[str] = None, progress: Optional[Callable] = None) -> Path:
    """The plotted PDF of one drawing (`key`) or of the whole set, ready to print: made from the DXF the first time
    it is asked for (and again when the drawings are remade), every sheet an A3 page."""
    from .preview import plot_pdfs
    manifest = load_manifest(project)
    if not manifest:
        raise DetailError("Make the detail drawings first.")
    out_dir = details_dir(project)
    drawings = manifest["drawings"]
    if key:
        drawings = [d for d in drawings if d["key"] == key]
        if not drawings:
            raise DetailError("No such drawing.")
    target = out_dir / pdf_name(drawings[0]) if key else set_pdf_path(project)
    newest = max((out_dir / d["dxf"]).stat().st_mtime for d in drawings)
    if target.exists() and target.stat().st_mtime >= newest:
        return target
    jobs = [(out_dir / d["dxf"], out_dir / pdf_name(d)) for d in drawings]

    def tick(done, total):
        if progress:
            progress(f"Plotting sheet {done} of {total}", "")
    plot_pdfs(jobs, set_pdf=None if key else target, progress=tick)
    return target


def zip_path(project) -> Path:
    return details_dir(project) / f"{project.sheet.source.stem} - detail drawings.zip"
