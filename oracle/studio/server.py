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
import io
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Optional

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import ai
from .export import export_dxf
from .project import PROJECT_DIR, Project

ROOT = Path(__file__).resolve().parents[2]
WEB = Path(__file__).resolve().parent / "web"
INPUT_DIR = ROOT / "input_dwgs"
UPLOAD_DIR = INPUT_DIR / "uploads"


class State:
    def __init__(self):
        self.project: Optional[Project] = None
        self.lock = threading.RLock()
        self.jobs: dict = {}

    def require(self) -> Project:
        if self.project is None:
            raise HTTPException(409, "No drawing is open.")
        return self.project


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
            except (ai.AIUnavailable, ai.AIError, ValueError) as exc:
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
                "open": p.summary_dict() if p is not None else None}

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

    # --- project -------------------------------------------------------------------------------------------

    def snapshot() -> dict:
        p = state.require()
        out = p.summary_dict()
        out["ga"] = p.analysis()
        return out

    def changed() -> dict:
        p = state.require()
        p.save()
        return snapshot()

    @app.get("/api/project")
    def project():
        return snapshot()

    @app.put("/api/plans")
    def plans(choices: list = Body(...)):
        with state.lock:
            state.require().set_plans(choices)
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
                    key = body["key"]
                    if body.get("section"):
                        b, h = (int(v) for v in body["section"])
                        if not (100 <= b <= 2000 and 100 <= h <= 3000):
                            raise ValueError("Sizes must be between 100 and 3000 mm.")
                        ga.sizes[key] = [b, h]
                    else:
                        ga.sizes.pop(key, None)
                elif op == "delete":
                    key = body["key"]
                    if key.startswith("col:"):
                        ga.columns.pop(key[4:], None)
                    elif key.startswith("beam:"):
                        a, b = key[5:].split("-", 1)
                        ga.set_beam(g, a, b, False)
                    elif key.startswith("slab:"):
                        for bay in body.get("bays", []):
                            ga.slabs.pop(g.bay_name(*bay), None)
                elif op == "copy_below":
                    k = p.levels.index(lv)
                    if k == 0:
                        raise ValueError("There is no level below this one.")
                    for ref, meta in p.levels[k - 1].ga.columns.items():
                        ga.columns.setdefault(ref, {"reason": "Continues the column below.", "source": "engineer"})
                elif op == "clear":
                    ga.columns.clear(), ga.beams.clear(), ga.slabs.clear(), ga.sizes.clear()
                else:
                    raise ValueError(f"Unknown edit {op!r}.")
            except (ValueError, KeyError) as exc:
                p.undo()
                p.redo_stack.clear()
                raise HTTPException(400, str(exc).strip("'\""))
            return changed()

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

    # --- export --------------------------------------------------------------------------------------------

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
                            f"{s['thickness']} thick", "rule", s["source"], s["reason"]])
        name = f"{p.sheet.source.stem} - GA schedule.csv"
        return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # --- the page ------------------------------------------------------------------------------------------

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/web", StaticFiles(directory=WEB), name="web")
    return app
