"""Oracle Studio — Local Web Server

Purpose:
    Serves the Studio interface (oracle/studio/web) on this computer only (127.0.0.1) and the small JSON
    API behind it: open or upload a drawing, choose the plans, generate and revise the GA with Claude,
    edit it by hand, undo/redo, and export DXF / PNG / CSV. Slow work (reading a drawing, asking Claude)
    runs as a background job the page polls, so the interface never freezes.

Role in Oracle:
    Oracle Studio's application layer. One project is open at a time (it is a desktop tool); every
    change is saved to projects/ automatically.

Dependencies:
    fastapi, uvicorn; oracle.studio.

Consumers:
    oracle.studio.__main__ (the launcher), tests (FastAPI TestClient).

Status:
    Oracle Studio.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from glob import escape as glob_escape
from pathlib import Path
from typing import Optional

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import ai, design as design_mod, loads as loads_mod
from .detailing import run as details_mod
from .export import export_dxf
from .project import PROJECT_DIR, Project

ROOT = Path(__file__).resolve().parents[2]
WEB = Path(__file__).resolve().parent / "web"
INPUT_DIR = ROOT / "input_dwgs"
UPLOAD_DIR = INPUT_DIR / "uploads"


def code_build() -> str:
    """A fingerprint of Studio's code on disk, so a server started before an update can tell it is out of date."""
    h = hashlib.sha1()
    here = Path(__file__).resolve().parent
    for f in sorted(list(here.rglob("*.py")) + [here.parent / "ingestion" / "render.py"]):
        try:
            h.update(f.read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:12]


BUILD = code_build()


class State:
    def __init__(self):
        self.project: Optional[Project] = None
        self.lock = threading.RLock()
        self.jobs: dict = {}

    def require(self) -> Project:
        if self.project is None:
            raise HTTPException(409, "No drawing is open.")
        return self.project


def check_size(key: str, b: int, h: int) -> None:
    """The engineer's sizes follow the office's standard sections (oracle.studio.bs8110)."""
    from .bs8110 import BEAM_DEPTH_LAST, BEAM_DEPTHS, BEAM_WIDTHS, is_column
    if key.startswith("beam:"):
        if b not in BEAM_WIDTHS:
            raise ValueError(f"Beam widths are {', '.join(map(str, BEAM_WIDTHS))} mm.")
        if h not in BEAM_DEPTHS + (BEAM_DEPTH_LAST,):
            raise ValueError(f"Beam depths are {', '.join(map(str, BEAM_DEPTHS))} mm, or {BEAM_DEPTH_LAST} where nothing "
                             "shallower will do.")
    elif key.startswith("col:"):
        if min(b, h) < 225 or b % 25 or h % 25:
            raise ValueError("Column sides are at least 225 mm, in steps of 25 mm.")
        if min(b, h) == 225 and max(b, h) > 450:
            raise ValueError("225 mm wide columns go up to 225 × 450; beyond that, widen the column (250, 300, …).")
        if not is_column(b, h):
            raise ValueError(f"{b} × {h} is longer than four times its width: that is a wall, not a column "
                             "(BS 8110 cl 1.2.4.1).")
    elif not (100 <= b <= 2000 and 100 <= h <= 3000):
        raise ValueError("Sizes must be between 100 and 3000 mm.")


def create_app(state: Optional[State] = None) -> FastAPI:
    state = state or State()
    app = FastAPI(title="Oracle Studio")
    app.state.studio = state

    # --- jobs ------------------------------------------------------------------------------------------------

    def start_job(kind: str, work) -> dict:
        job = {"id": uuid.uuid4().hex[:10], "kind": kind, "state": "running", "stage": "Starting", "detail": "",
               "started": time.time(), "result": None, "error": None}
        state.jobs[job["id"]] = job

        def progress(stage: str, detail: str = "") -> None:
            job["stage"], job["detail"] = stage, detail

        def run():
            try:
                job["result"] = work(progress)
                job["state"] = "done"
            except (ai.AIUnavailable, ai.AIError, ValueError, design_mod.ModelError, design_mod.StaadError,
                    details_mod.DetailError) as exc:
                job["state"], job["error"] = "error", str(exc)
            except Exception as exc:                        # noqa: BLE001 - reported to the page, logged here
                traceback.print_exc()
                job["state"], job["error"] = "error", f"Something went wrong: {exc}"
            job["elapsed"] = round(time.time() - job["started"], 1)

        threading.Thread(target=run, daemon=True).start()
        return {"job": job["id"]}

    @app.get("/api/job/{job_id}")
    def job_status(job_id: str):
        job = state.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Unknown job.")
        out = {k: v for k, v in job.items() if k != "started"}
        out["elapsed"] = job.get("elapsed", round(time.time() - job["started"], 1))
        return out

    # --- drawings ------------------------------------------------------------------------------------------

    @app.get("/api/status")
    def status():
        drawings = []
        for folder in (INPUT_DIR, UPLOAD_DIR):
            if folder.exists():
                for f in sorted(folder.iterdir()):
                    if f.suffix.lower() in (".dwg", ".dxf") and f.is_file():
                        saved = PROJECT_DIR / (f.stem + ".studio.json")
                        drawings.append({"name": f.name, "path": str(f), "size_mb": round(f.stat().st_size / 1e6, 1),
                                         "has_project": saved.exists(),
                                         "modified": saved.stat().st_mtime if saved.exists() else f.stat().st_mtime})
        drawings.sort(key=lambda d: (not d["has_project"], -d["modified"]))
        p = state.project
        return {"ai": ai.available(), "model": ai.MODEL, "drawings": drawings,
                "open": p.summary_dict() if p is not None else None, "build": BUILD, "current": code_build()}

    def _exit_soon() -> None:
        threading.Timer(0.4, lambda: os._exit(0)).start()

    @app.post("/api/shutdown")
    def shutdown():
        """Stop this server (the launcher uses it to replace an out-of-date Studio). Local only: the server
        listens on 127.0.0.1."""
        p = state.project
        if p is not None:
            p.save()
        _exit_soon()
        return {"stopping": True}

    @app.post("/api/restart")
    def restart():
        """Start a fresh Studio in a new window on the same port, then stop this one."""
        p = state.project
        if p is not None:
            p.save()
        port = getattr(app.state, "port", None) or 8765
        flags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
        subprocess.Popen([sys.executable, "-m", "oracle.studio", "--no-browser", "--port", str(port)], cwd=str(ROOT),
                         creationflags=flags)
        _exit_soon()
        return {"restarting": True, "port": port}

    @app.post("/api/key")
    def set_key(body: dict = Body(...)):
        from .settings import KeyRejected, check_key, save_api_key
        key = (body.get("key") or "").strip()
        try:
            check_key(key, ai.MODEL)
        except KeyRejected as exc:
            raise HTTPException(400, str(exc))
        save_api_key(key)
        return {"ai": ai.available()}

    def open_path(path: Path, restore: bool = True) -> dict:
        def work(progress):
            progress("Reading the drawing", path.name + (" (DWG files are converted first)" if path.suffix.lower() == ".dwg" else ""))
            project = Project.open(path, restore=restore)
            progress("Finding the plans and the grid")
            project.analysis()
            with state.lock:
                state.project = project
            project.save()
            return project.summary_dict()
        return start_job("open", work)

    @app.post("/api/open")
    def open_drawing(body: dict = Body(...)):
        path = Path(body.get("path", ""))
        if not path.is_absolute():
            path = ROOT / path
        if not path.exists() or path.suffix.lower() not in (".dwg", ".dxf"):
            raise HTTPException(400, "Choose a .dwg or .dxf file.")
        return open_path(path, restore=body.get("restore", True))

    @app.post("/api/upload")
    async def upload(request: Request, name: str):
        safe = Path(name).name
        if Path(safe).suffix.lower() not in (".dwg", ".dxf"):
            raise HTTPException(400, "Choose a .dwg or .dxf file.")
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        dest = UPLOAD_DIR / safe
        dest.write_bytes(await request.body())
        return open_path(dest)

    @app.post("/api/project/delete")
    def delete_project(body: dict = Body(...)):
        """Delete a project: Studio's saved GA, design, STAAD files, detail drawings and exports for a drawing,
        and, with {"drawing": true}, the drawing file itself. Only drawings in input_dwgs are touched."""
        path = Path(body.get("path", "")).resolve()
        inside = [d.resolve() for d in (INPUT_DIR, UPLOAD_DIR) if d.exists()]
        if path.suffix.lower() not in (".dwg", ".dxf") or path.parent not in inside:
            raise HTTPException(400, "That is not a drawing in Oracle's input_dwgs folder.")
        stem = path.stem
        with state.lock:
            p = state.project
            if p is not None and p.sheet.source.resolve() == path:
                state.project = None                        # it is open: close it without saving it again
            gone = []
            for f in (PROJECT_DIR / f"{stem}.studio.json", PROJECT_DIR / f"{stem}.design.json"):
                if f.exists():
                    f.unlink()
                    gone.append(f.name)
            for d in (PROJECT_DIR / "staad" / stem, PROJECT_DIR / "details" / stem):
                if d.is_dir():
                    shutil.rmtree(d, ignore_errors=True)
                    gone.append(d.name + "/")
            exports = PROJECT_DIR / "exports"
            if exports.is_dir():
                for f in exports.glob(f"{glob_escape(stem)} - *"):
                    if f.is_file():
                        f.unlink()
                        gone.append(f.name)
            if body.get("drawing") and path.exists():
                path.unlink()
                for side in (path.with_suffix(".bak"), path.with_suffix(".dwl"), path.with_suffix(".dwl2")):
                    if side.exists():
                        side.unlink()
                gone.append(path.name)
        return {"deleted": gone, "closed": p is not None and state.project is None}

    # --- project -------------------------------------------------------------------------------------------

    def snapshot() -> dict:
        from .codes import listing
        p = state.require()
        out = p.summary_dict()
        out["ga"] = p.analysis()
        # the design code: None until chosen for a new project (a project from before the choice is BS 8110)
        code = (p.basis or {}).get("design_code")
        has_results = design_mod.results_path(p).exists()
        out["design_code"] = code or ("bs8110" if out.get("has_ga") or has_results else None)
        out["codes"] = listing()
        return out

    def changed() -> dict:
        p = state.require()
        p.save()
        return snapshot()

    changed_snapshot = changed

    @app.get("/api/project")
    def project():
        return snapshot()

    @app.put("/api/plans")
    def plans(choices: list = Body(...)):
        with state.lock:
            try:
                state.require().set_plans(choices)
            except (ValueError, KeyError) as exc:
                raise HTTPException(400, str(exc).strip("'\""))
            return changed()

    @app.get("/api/plan/{plan_id}/drawing")
    def plan_drawing(plan_id: str):
        p = state.require()
        try:
            return JSONResponse(p.plan_drawing(plan_id))
        except KeyError:
            raise HTTPException(404, "No such plan.")

    @app.get("/api/sheet")
    def sheet_overview():
        """Every view's outline and a light sketch of the whole sheet, for the Plans step."""
        p = state.require()
        s = p.sheet
        xs = [v.box[0] for v in s.views] + [v.box[2] for v in s.views]
        ys = [v.box[1] for v in s.views] + [v.box[3] for v in s.views]
        box = (min(xs), min(ys), max(xs), max(ys))
        size = max(box[2] - box[0], box[3] - box[1])
        step = size / 1500.0
        lines = []
        for layer, pts in s.linework.paths:
            cls = s.layer_class.get(layer, "")
            if cls not in ("wall", "wall_external", "wall_internal", "grid", "stair", "roof", "window", "door"):
                continue
            (x0, y0), (x1, y1) = pts[0], pts[-1]
            if len(pts) == 2 and abs(x1 - x0) + abs(y1 - y0) < step:
                continue
            lines.append([round((v - (box[0] if k % 2 == 0 else box[1])) / step, 1)
                          for k, v in enumerate(c for pt in pts for c in pt)])
            if len(lines) > 40000:
                break
        views = [{**v.to_dict(s.factor), "rect": [round((v.box[0] - box[0]) / step, 1), round((v.box[1] - box[1]) / step, 1),
                                                   round((v.box[2] - box[0]) / step, 1), round((v.box[3] - box[1]) / step, 1)]}
                 for v in s.views]
        return {"w": round((box[2] - box[0]) / step), "h": round((box[3] - box[1]) / step), "lines": lines, "views": views}

    @app.post("/api/roof/frame")
    def roof_frame(body: dict = Body(default={})):
        """Frame the roof by the rules, with the flow zones given (the engineer's corrections) or the ones on record."""
        from .roof import FLOWS, frame_roof, roof_level
        p = state.require()
        with state.lock:
            if roof_level(p) is None:
                raise HTTPException(400, "This project has no roof framing level.")
            zones = body.get("zones", (p.roof or {}).get("zones", []))
            for z in zones:
                if z.get("flow") not in FLOWS + ("both",) or p.grid.parse(z.get("from", "")) is None \
                        or p.grid.parse(z.get("to", "")) is None:
                    raise HTTPException(400, f"Zone {z.get('from')}–{z.get('to')} needs two grid intersections and a flow of "
                                             "left-right, up-down or both.")
            if not zones:
                raise HTTPException(400, "Give the roof at least one zone of water flow first.")
            p.checkpoint()
            p.roof = {**(p.roof or {}), "zones": zones, "source": "engineer" if "zones" in body else (p.roof or {}).get("source", "ai")}
            report = frame_roof(p, zones)
            text = ai.roof_summary(p, report)
            p.chat.append({"role": "note", "text": text})
            return {"report": report, "text": text, **changed()}

    @app.post("/api/roof/read")
    def roof_read():
        p = state.require()

        def work(progress):
            progress("Preparing the roof plan for Claude")
            with state.lock:
                out = ai.read_roof(p, progress=ai_progress(progress))
            return {**out, **changed()}
        return start_job("roof", work)

    @app.post("/api/existing-ga")
    def existing_ga(body: dict = Body(...)):
        """The engineer's answer to "this drawing is already a GA": use it, or create a new GA."""
        p = state.require()
        with state.lock:
            if body.get("use"):
                report = p.use_existing_ga()
                return {"report": report, **changed()}
            p.create_new_ga()
            return changed()

    # --- the GA --------------------------------------------------------------------------------------------

    def ai_progress(progress):
        def cb(stage, detail):
            if stage == "thinking":
                progress("Claude is studying the plans", detail)
            else:
                progress("Claude is drawing the GA", f"{detail:,} characters written")
        return cb

    @app.post("/api/ga/generate")
    def generate(body: dict = Body(default={})):
        p = state.require()

        def work(progress):
            progress("Preparing the plans for Claude")
            with state.lock:
                result = ai.generate(p, body.get("instruction") or None, progress=ai_progress(progress),
                                     thorough=bool(body.get("thorough")))
            progress("Checking the scheme")
            return {**result, **changed()}
        return start_job("generate", work)

    @app.post("/api/ga/message")
    def message(body: dict = Body(...)):
        p = state.require()
        text = (body.get("text") or "").strip()
        if not text:
            raise HTTPException(400, "Type a message first.")

        def work(progress):
            progress("Preparing the plans for Claude")
            with state.lock:
                result = ai.revise(p, text, progress=ai_progress(progress))
            return {**result, **changed()}
        return start_job("message", work)

    @app.post("/api/ga/edit")
    def edit(body: dict = Body(...)):
        p = state.require()
        op = body.get("op")
        with state.lock:
            try:
                lv = p.level(body.get("level", ""))
            except KeyError:
                raise HTTPException(404, "No such framing level.")
            g, ga = p.grid, lv.ga
            p.checkpoint()
            try:
                if op == "column":
                    ga.toggle_column(g, body["ref"])
                elif op == "beam":
                    ga.set_beam(g, body["from"], body["to"], body.get("on"))
                elif op == "slab":
                    ga.set_slab(g, body["bay"], body.get("on"))
                elif op == "opening":
                    for bay in body.get("bays") or [body["bay"]]:
                        ga.set_opening(g, bay, body.get("kind"))
                    p._facts = {}
                elif op == "slab_rect":
                    if body.get("on", True):
                        ga.fill_slabs(g, body["from"], body["to"], reason="Placed by the engineer.", source="engineer")
                    else:
                        a, b = g.parse(body["from"]), g.parse(body["to"])
                        if a is None or b is None:
                            raise ValueError("Not a grid intersection.")
                        for i in range(min(a[0], b[0]), max(a[0], b[0])):
                            for j in range(min(a[1], b[1]), max(a[1], b[1])):
                                ga.slabs.pop(g.bay_name(i, j), None)
                elif op == "size":
                    key = str(body.get("key") or "")
                    if body.get("section"):
                        b, h = (int(v) for v in body["section"])
                        check_size(key, b, h)
                        ga.set_size(key, [b, h], "engineer")
                    else:
                        ga.set_size(key, None, "engineer")
                elif op == "delete":
                    key = str(body.get("key") or "")
                    if key.startswith("col:"):
                        ga.columns.pop(key[4:], None)
                    elif key.startswith("beam:"):
                        a, b = key[5:].split("-", 1)
                        ga.set_beam(g, a, b, False)
                    elif key.startswith("slab:"):
                        for bay in body.get("bays", []):
                            ga.slabs.pop(g.bay_name(*bay), None)
                elif op == "slab_use":
                    use = body.get("use")
                    if use is not None and use not in loads_mod.USES:
                        raise ValueError(f"Unknown use {use!r}.")
                    for bay in body.get("bays", []):
                        name = g.bay_name(*bay)
                        if name in ga.slabs:
                            if use:
                                ga.slabs[name]["use"] = use
                            else:
                                ga.slabs[name].pop("use", None)
                elif op == "copy_below":
                    k = p.levels.index(lv)
                    if k == 0:
                        raise ValueError("There is no level below this one.")
                    for ref, meta in p.levels[k - 1].ga.columns.items():
                        ga.columns.setdefault(ref, {"reason": "Continues the column below.", "source": "engineer"})
                elif op == "clear":
                    ga.columns.clear(), ga.beams.clear(), ga.slabs.clear(), ga.sizes.clear(), ga.openings.clear()
                    p._facts = {}
                else:
                    raise ValueError(f"Unknown edit {op!r}.")
            except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
                p.undo()
                p.redo_stack.clear()
                raise HTTPException(400, str(exc).strip("'\""))
            if op in ("slab", "slab_rect"):
                p._facts = {}                   # a slab over a marked stairwell ends that stair zone
            return changed()

    @app.post("/api/grid")
    def grid_edit(body: dict = Body(...)):
        """Add a grid line ({"op": "add", "orient": "V"|"H", "pos": mm} or {"from": "3", "offset": mm}, optional
        "label"), remove one ({"op": "remove", "label": "3a"}) or rename one ({"op": "rename", "label": "3a",
        "to": "4"})."""
        p = state.require()
        with state.lock:
            p.checkpoint()
            try:
                if body.get("op") == "remove":
                    p.remove_grid(str(body.get("label", "")))
                elif body.get("op") == "rename":
                    p.rename_grid(str(body.get("label", "")), str(body.get("to", "")))
                else:
                    orient = body.get("orient")
                    if body.get("from") is not None:
                        ref = next((a for a in p.grid.v + p.grid.h if a.label == str(body["from"])), None)
                        if ref is None:
                            raise ValueError(f"There is no grid line {body['from']}.")
                        orient, pos = ref.orient, ref.pos + float(body.get("offset", 0))
                    else:
                        pos = float(body["pos"])
                    label = p.add_grid(orient, round(pos / 5) * 5, body.get("label"))
            except (ValueError, KeyError, TypeError) as exc:
                p.undo()
                p.redo_stack.clear()
                raise HTTPException(400, str(exc).strip("'\""))
            p.save()
            out = changed()
            if body.get("op") not in ("remove", "rename"):
                out["added"] = label
            return out

    @app.post("/api/undo")
    def undo():
        with state.lock:
            if not state.require().undo():
                raise HTTPException(400, "Nothing to undo.")
            return changed()

    @app.post("/api/redo")
    def redo():
        with state.lock:
            if not state.require().redo():
                raise HTTPException(400, "Nothing to redo.")
            return changed()

    # --- analysis and design (STAAD.Pro + BS 8110) ------------------------------------------------------------

    def basis_of(p):
        return design_mod.DesignBasis.from_dict(p.basis)

    @app.get("/api/design")
    def design_state():
        from .staad import find_engine, find_gui
        p = state.require()
        return {"basis": basis_of(p).to_dict(), "results": design_mod.load_results(p),
                "staad": {"engine": find_engine(), "gui": find_gui()}}

    @app.put("/api/design/basis")
    def design_basis(body: dict = Body(...)):
        p = state.require()
        with state.lock:
            merged = {**basis_of(p).to_dict(), **{k: v for k, v in body.items() if k in design_mod.DesignBasis.__dataclass_fields__}}
            try:
                b = design_mod.DesignBasis.from_dict(merged)
                from .codes import CODES
                for k, v in b.to_dict().items():
                    if k == "design_code":
                        if v not in CODES:
                            raise ValueError(f"Unknown design code {v!r}.")
                    elif k != "storey_heights" and (not isinstance(v, (int, float)) or v < 0):
                        raise ValueError(f"{k} must be a positive number.")
            except (TypeError, ValueError) as exc:
                raise HTTPException(400, str(exc))
            p.basis = b.to_dict()
            p.save()
            return {"basis": p.basis}

    @app.post("/api/design/run")
    def design_run(body: dict = Body(default={})):
        """Analyse and design, then put the sizes the design needs into the GA and run again, until nothing
        changes (at most six rounds)."""
        p = state.require()

        def work(progress):
            with state.lock:
                rounds, out, changes = 0, None, []
                for rounds in range(1, 7):
                    tag = f" (round {rounds})" if rounds > 1 else ""
                    out = design_mod.run(p, basis_of(p), progress=lambda st, d="": progress(st + tag, d))
                    progress("Updating the GA" + tag, "the sizes the design needs")
                    p.checkpoint()
                    changed = design_mod.update_ga(p, out, basis_of(p))
                    if not changed:
                        p.history.pop()                     # nothing to undo
                        break
                    changes += changed
                    p.save()
                out["rounds"] = rounds
                out["ga_changes"] = changes
                return {"design": out, **changed_snapshot()}
        return start_job("design", work)

    @app.post("/api/design/decide")
    def design_decide(body: dict = Body(...)):
        """The engineer's answer to one of the design's questions: {"key": "beam:A/1-A/3", "choice": "allow150" |
        "ga" | "leave" | "reset", "section": [b, h] with allow150}. Kept with the project for the next run."""
        p = state.require()
        key, choice = str(body.get("key", "")), body.get("choice")
        if key.startswith("stair:"):
            # a stair's structural scheme: kept with the project, and the stairs designed again at once (no STAAD run)
            from .detailing.stair import SCHEMES
            if choice not in SCHEMES:
                raise HTTPException(400, f"Unknown scheme {choice!r}.")
            with state.lock:
                p.decisions.setdefault("stair_schemes", {})[key[6:]] = choice
                results = design_mod.load_results(p)
                if results is not None and results.get("elements") is not None:
                    results["elements"]["stairs"] = design_mod.stair_elements(p, results, basis_of(p))
                    design_mod.results_path(p).write_text(design_mod.to_json(results), encoding="utf-8")
                return {"decisions": p.decisions, "results": results, **changed()}
        if key in ("foundation", "foundation_boundary", "no_wall"):
            # the foundation system, the site boundary's grid lines, the first-floor beams with no wall under them:
            # kept with the project, and the foundation designed again at once (no STAAD run)
            from .detailing.foundation_design import SYSTEMS
            if key == "foundation" and choice not in SYSTEMS:
                raise HTTPException(400, f"Unknown foundation system {choice!r}.")
            if key != "foundation" and not (isinstance(choice, list) and all(isinstance(c, str) for c in choice)):
                raise HTTPException(400, f"{key} takes a list of names.")
            with state.lock:
                p.decisions["foundation_system" if key == "foundation" else key] = choice
                results = design_mod.load_results(p)
                if results is not None and results.get("elements") is not None:
                    results["elements"]["foundation"], results["elements"]["footings"] =                         design_mod.foundation_elements(p, results, basis_of(p))
                    design_mod.results_path(p).write_text(design_mod.to_json(results), encoding="utf-8")
                return {"decisions": p.decisions, "results": results, **changed()}
        if not key.startswith("beam:"):
            raise HTTPException(400, "Decisions are about beams, stairs and the foundation.")
        with state.lock:
            dec = p.decisions
            for name in ("links_150", "dismissed"):
                dec[name] = [k for k in dec.get(name, []) if k != key]
            if choice == "allow150":
                dec["links_150"].append(key)
                sec = body.get("section")
                if sec:
                    lv = next((l for l in p.levels if key in {b["key"] for b in p.analysis()[p.levels.index(l)]["beams"]}), None)
                    if lv is not None:
                        p.checkpoint()
                        lv.ga.set_size(key, [int(sec[0]), int(sec[1])], "design")
            elif choice == "leave":
                dec["dismissed"].append(key)
            elif choice not in ("ga", "reset"):
                raise HTTPException(400, f"Unknown choice {choice!r}.")
            return {"decisions": dec, **changed()}

    @app.get("/api/model3d")
    def model_3d():
        """The structure as solids for the 3D view: the frame, walls, stairs and foundations (oracle.studio.model3d)."""
        from . import model3d
        p = state.require()
        with state.lock:
            return model3d.build(p, basis_of(p), design_mod.load_results(p))

    @app.get("/api/rebar3d")
    def rebar_3d():
        """Every bar of the detail drawings last made, in 3D (detailing.rebar3d), and whether they are still current."""
        p = state.require()
        with state.lock:
            data = details_mod.load_rebar(p, design_mod.load_results(p))
        if data is None:
            return {"sets": [], "made": None, "stale": "Make the detail drawings first (Details step): the bars in 3D "
                                                         "are the drawings' own."}
        return data

    @app.post("/api/design/code")
    def design_code(body: dict = Body(...)):
        """The design code of the project ({"code": "bs8110" | "ec2" | "aci318"}): asked when the project starts,
        changeable later (the design then has to run again). The steel takes the code's normal grade."""
        from .codes import CODES, info
        p = state.require()
        code = body.get("code")
        if code not in CODES:
            raise HTTPException(400, f"Unknown design code {code!r}.")
        with state.lock:
            p.basis = {**design_mod.DesignBasis.from_dict(p.basis).to_dict(), "design_code": code, **info(code)["steel"],
                       **info(code).get("covers", {})}
            p.save()
            return changed()

    @app.post("/api/design/apply")
    def design_apply():
        p = state.require()
        results = design_mod.load_results(p)
        if not results:
            raise HTTPException(400, "Run the analysis first.")
        with state.lock:
            p.checkpoint()
            n = design_mod.apply_suggestions(p, results)
            return {"resized": n, **changed()}

    @app.get("/api/design/std")
    def design_std():
        p = state.require()
        try:
            _model, std = design_mod.prepare(p, basis_of(p))
        except design_mod.ModelError as exc:
            raise HTTPException(400, str(exc))
        return FileResponse(std, filename=std.name, media_type="text/plain")

    @app.post("/api/design/open")
    def design_open():
        from .staad import open_in_staad
        p = state.require()
        try:
            _model, std = design_mod.prepare(p, basis_of(p))
        except design_mod.ModelError as exc:
            raise HTTPException(400, str(exc))
        if not open_in_staad(std):
            raise HTTPException(400, "STAAD.Pro's program was not found on this computer.")
        return {"opened": str(std)}

    # --- detail drawings -------------------------------------------------------------------------------------

    @app.get("/api/details")
    def details_state():
        p = state.require()
        results = design_mod.load_results(p)
        return {"manifest": details_mod.load_manifest(p), "stale": details_mod.stale(p, results),
                "design_ran": (results or {}).get("ran"), "stages": details_mod.STAGES}

    INFO_FIELDS = ("title", "location", "project_code", "drawn_by", "drawn_date", "checked_by", "checked_date", "approved_by",
                   "approved_date", "client", "engineer", "coren")

    @app.get("/api/project/info")
    def project_info():
        p = state.require()
        return {"info": {k: p.info.get(k, "") for k in INFO_FIELDS}, "default_title": p.sheet.source.stem}

    @app.put("/api/project/info")
    def set_project_info(body: dict = Body(...)):
        """The title block of every detail drawing. The logos are left for the engineer. Drawings already made take
        the new details at once (their title blocks are rewritten; nothing is redesigned)."""
        p = state.require()
        with state.lock:
            for k in INFO_FIELDS:
                if k in body:
                    v = str(body[k] or "").strip()
                    if len(v) > 120:
                        raise HTTPException(400, f"{k.replace('_', ' ').capitalize()} is too long (120 characters at most).")
                    p.info[k] = v
            p.save()
            applied = details_mod.apply_info(p)
            return {"info": {k: p.info.get(k, "") for k in INFO_FIELDS}, "applied": applied}

    @app.post("/api/details/run")
    def details_run():
        p = state.require()
        results = design_mod.load_results(p)
        why = details_mod.stale(p, results)
        if why:
            raise HTTPException(400, why)

        def work(progress):
            with state.lock:
                return {"manifest": details_mod.run(p, results, basis_of(p), progress=progress)}
        return start_job("details", work)

    @app.get("/api/details/sheet/{key}/{sheet}")
    def details_sheet(key: str, sheet: int):
        p = state.require()
        try:
            png = details_mod.preview(p, key, sheet)
        except details_mod.DetailError as exc:
            raise HTTPException(404, str(exc))
        return FileResponse(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/details/file/{name}")
    def details_file(name: str):
        p = state.require()
        manifest = details_mod.load_manifest(p) or {"drawings": []}
        allowed = {d[k] for d in manifest["drawings"] for k in ("dxf", "csv")}
        if name not in allowed:
            raise HTTPException(404, "No such file.")
        path = details_mod.details_dir(p) / name
        media = "application/dxf" if name.endswith(".dxf") else "text/csv"
        return FileResponse(path, filename=name, media_type=media)

    @app.post("/api/details/plot")
    def details_plot(body: dict = Body(default={})):
        """Plots a drawing (`key`) or the whole set to PDF, as a job; the result names the PDF to print."""
        p = state.require()
        key = (body or {}).get("key") or None

        def work(progress):                             # reads the finished DXFs only: no lock on the project
            return {"pdf": details_mod.plot(p, key, progress=progress).name}
        return start_job("plot", work)

    @app.get("/api/details/pdf/{name}")
    def details_pdf(name: str):
        """A plotted PDF, shown in the browser (to print) rather than downloaded."""
        p = state.require()
        manifest = details_mod.load_manifest(p) or {"drawings": []}
        allowed = {details_mod.pdf_name(d) for d in manifest["drawings"]} | {details_mod.set_pdf_path(p).name}
        path = details_mod.details_dir(p) / name
        if name not in allowed or not path.exists():
            raise HTTPException(404, "Plot the drawing first.")
        return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})

    @app.get("/api/details/zip")
    def details_zip():
        p = state.require()
        z = details_mod.zip_path(p)
        if not z.exists():
            raise HTTPException(404, "Make the detail drawings first.")
        return FileResponse(z, filename=z.name, media_type="application/zip")

    # --- export --------------------------------------------------------------------------------------------

    def calcs_path(p) -> Path:
        return PROJECT_DIR / "exports" / f"{p.sheet.source.stem} - design calculations.pdf"

    @app.post("/api/export/calcs")
    def export_calcs():
        """The design calculation sheets (oracle.studio.calcsheets) as a PDF, made from the last design run."""
        from . import calcsheets
        p = state.require()
        results = design_mod.load_results(p)
        if not results or not results.get("levels"):
            raise HTTPException(400, "Run the analysis and design first (the Design step).")

        from .codes import code_of, not_ready, ready
        if not ready(code_of(p.basis or {}), "calcs"):
            raise HTTPException(400, not_ready(code_of(p.basis or {}), "calcs"))

        def work(progress):
            with state.lock:
                why = details_mod.stale(p, results)
                out = calcs_path(p)
                out.parent.mkdir(parents=True, exist_ok=True)
                progress("Writing the calculation sheets", "")
                made = calcsheets.make(p, results, basis_of(p), out, stale=why,
                                       progress=lambda n, t: progress("Writing the calculation sheets", f"sheet {n} of {t}"))
            return {"sheets": made["sheets"], "status": made["status"], "failed": made["failed"], "file": out.name}
        return start_job("calcs", work)

    @app.get("/api/export/calcs.pdf")
    def export_calcs_pdf():
        p = state.require()
        out = calcs_path(p)
        if not out.exists():
            raise HTTPException(404, "Make the calculation sheets first.")
        return FileResponse(out, filename=out.name, media_type="application/pdf")

    @app.get("/api/export/dxf")
    def export(with_architecture: bool = True):
        p = state.require()
        out = PROJECT_DIR / "exports" / f"{p.sheet.source.stem} - GA.dxf"
        export_dxf(p, out, with_architecture=with_architecture)
        return FileResponse(out, filename=out.name, media_type="application/dxf")

    @app.get("/api/export/png")
    def export_png(plan: str):
        p = state.require()
        try:
            png = p.image(plan, with_ga=True, long_side=3000)
        except KeyError:
            raise HTTPException(404, "No such plan.")
        name = f"{p.sheet.source.stem} - {p.sheet.view(plan).title}.png"
        return Response(png, media_type="image/png", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/export/schedule.csv")
    def export_csv():
        p = state.require()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Level", "Element", "Type", "Position", "Span / load", "Size (mm)", "Sized by", "Placed by", "Reason"])
        for r in p.analysis():
            for c in r["columns"]:
                w.writerow([r["title"], c["id"], "Column", c["ref"], f"{c['load_kn']} kN", "x".join(map(str, c["section"])),
                            c["sized"], c["source"], c["reason"]])
            for b in r["beams"]:
                w.writerow([r["title"], b["id"], "Beam", f"{b['from']} to {b['to']}", f"{b['span']} mm",
                            "x".join(map(str, b["section"])), b["sized"], b["source"], b["reason"]])
            for s in r["slabs"]:
                w.writerow([r["title"], s["id"], f"Slab ({s['type']})", f"{s['lx']} x {s['ly']} mm", "",
                            f"{s['thickness']} thick", "initial" if s["thickness"] == 150 else "set", s["source"], s["reason"]])
        name = f"{p.sheet.source.stem} - GA schedule.csv"
        return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # --- the page ------------------------------------------------------------------------------------------

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})

    @app.middleware("http")
    async def fresh_pages(request: Request, call_next):
        """The browser checks Studio's page and its scripts and styles with the server every time (a quick "not
        modified" when nothing has changed), so after an update it never runs yesterday's files against today's
        server."""
        response = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith("/web/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/web", StaticFiles(directory=WEB), name="web")
    return app
