"""Oracle Studio — Detail Drawings Run

Purpose:
    Produces the five detail drawings from the GA and its BS 8110 design, in the order a detailer works:
    footings (whose depth the columns need), foundations, columns, beams, slabs, staircases. Writes the DXF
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

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

STAGES = ["Checking the design is current", "Designing the footings", "Foundation details", "Column details",
          "Beam details", "Slab design and details", "Staircase design and details", "Packing the drawings"]

DRAWINGS = [                                    # key, number, title, drawing scale (for previews)
    ("foundations", "S-101", "Foundation details", 50),
    ("columns", "S-301", "Column details", 50),
    ("beams", "S-201", "Beam details", 50),
    ("slabs", "S-401", "Slab details", 100),
    ("stairs", "S-501", "Staircase details", 50),
]


class DetailError(Exception):
    """Detailing cannot start (no design, or the design is out of date)."""


def details_dir(project) -> Path:
    from ..project import PROJECT_DIR
    return PROJECT_DIR / "details" / project.sheet.source.stem


def stale(project, results: Optional[dict]) -> Optional[str]:
    """Why the design results no longer describe the GA, or None when they do."""
    if not results or not results.get("levels"):
        return "Run the analysis and design first (the Design step)."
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
    from .beam import detail_beams
    from .column import detail_columns
    from .foundation import design_all_pads, detail_foundations
    from .slab import detail_slabs
    from .stair import detail_stairs

    def step(i, detail=""):
        if progress:
            progress(STAGES[i], detail)

    step(0)
    why = stale(project, results)
    if why:
        raise DetailError(why)
    out_dir = out_dir or details_dir(project)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.png"):               # previews of an earlier run
        old.unlink()
    step(1)
    pads = design_all_pads(project, results, basis)
    made = {}
    step(2)
    made["foundations"] = detail_foundations(project, results, basis, out_dir, pads=pads)
    step(3)
    made["columns"] = detail_columns(project, results, basis, out_dir, pads=pads)
    step(4)
    made["beams"] = detail_beams(project, results, basis, out_dir)
    step(5)
    made["slabs"] = detail_slabs(project, results, basis, out_dir)
    step(6)
    made["stairs"] = detail_stairs(project, results, basis, out_dir)
    step(7)
    drawings = []
    for key, number, title, scale in DRAWINGS:
        m = made[key]
        extra = {k: m[k] for k in ("types", "panels", "stairs") if k in m}
        drawings.append({"key": key, "number": number, "title": title, "scale": scale, "dxf": Path(m["dxf"]).name,
                         "csv": Path(m["csv"]).name, "sheets": m["sheets"], "bars": m["bars"],
                         "mass": {str(k): v for k, v in m["mass"].items()},
                         "total_kg": round(sum(m["mass"].values()), 1), "notes": list(m.get("notes", []))[:40],
                         **_json_safe(extra)})
    manifest = {"made": datetime.now(timezone.utc).isoformat(timespec="seconds"), "design_ran": results.get("ran"),
                "drawings": drawings, "total_kg": round(sum(d["total_kg"] for d in drawings), 1),
                "footings": [{"ref": p.ref, "type": p.type, "B": p.B, "h": p.h} for p in pads]}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    _zip(project, out_dir, manifest)
    return manifest


def _json_safe(obj):
    return json.loads(json.dumps(obj, default=str))


def _zip(project, out_dir: Path, manifest: dict) -> Path:
    z = out_dir / f"{project.sheet.source.stem} - detail drawings.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for d in manifest["drawings"]:
            for name in (d["dxf"], d["csv"]):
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


def zip_path(project) -> Path:
    return details_dir(project) / f"{project.sheet.source.stem} - detail drawings.zip"
