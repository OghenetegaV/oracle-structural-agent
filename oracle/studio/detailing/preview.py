"""Oracle Studio — Detail Sheet Previews

Purpose:
    A PNG picture of each sheet of a detail drawing, for Studio's Details step and for checking a drawing
    without opening AutoCAD. Drawn from the DXF itself with ezdxf's renderer, on white paper, sheet by sheet
    (only the entities on that sheet are drawn, so a 40-sheet drawing previews quickly).

Role in Oracle:
    Presentation of the detail drawings.

Dependencies:
    ezdxf (drawing add-on), matplotlib.

Consumers:
    oracle.studio.detailing.run.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from .sheet import A3


def _x(e) -> float:
    """A representative x coordinate of an entity, to tell which sheet it is on."""
    t = e.dxftype()
    try:
        if t == "LINE":
            return e.dxf.start.x
        if t == "LWPOLYLINE":
            return next(iter(e.get_points("xy")))[0]
        if t in ("TEXT", "MTEXT", "INSERT"):
            return e.dxf.insert.x
        if t == "CIRCLE" or t == "ARC":
            return e.dxf.center.x
        if t == "HATCH":
            path = e.paths.paths[0]
            if hasattr(path, "vertices") and path.vertices:
                return path.vertices[0][0]
            edge = path.edges[0]
            return edge.center[0] if hasattr(edge, "center") else edge.start[0]
        if t == "DIMENSION":
            return e.dxf.defpoint.x
    except Exception:                                    # noqa: BLE001 - an odd entity is simply drawn everywhere
        return float("nan")
    return float("nan")


def sheet_layouts(doc) -> list:
    """The drawing's sheets: its paper-space layouts in tab order."""
    return [doc.layouts.get(n) for n in doc.layouts.names_in_taborder()
            if n.lower() != "model" and len(doc.layouts.get(n))]


def _viewport(lay):
    """The sheet's viewport onto the model: the largest one on it."""
    vps = [v for v in lay.query("VIEWPORT") if v.dxf.width > 0 and v.dxf.height > 0 and v.dxf.get("status", 1) != 1]
    return max(vps, key=lambda v: v.dxf.width * v.dxf.height, default=None)


def render_sheets(dxf_path: Path, scale: int, n_sheets: int, out_dir: Path, dpi: int = 120, only: int = 0,
                  pick: Optional[list] = None) -> list:
    """One PNG per sheet (or the first `only` sheets, or the sheets numbered in `pick`, from 1). Each sheet is its
    paper-space layout on the office's A3 template, with the part of the model its viewport shows drawn inside it
    (only that part, so a many-sheet drawing previews quickly). Returns the paths."""
    import ezdxf
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration, HatchPolicy, LineweightPolicy
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    cfg = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK,
                        lineweight_policy=LineweightPolicy.ABSOLUTE, lineweight_scaling=0.6,
                        hatch_policy=HatchPolicy.SHOW_APPROXIMATE_PATTERN)
    try:
        cfg = cfg.with_changes(hatching_timeout=3.0)     # a pattern too fine to draw quickly is left out of the preview
    except (TypeError, AttributeError):
        pass
    sheets = sheet_layouts(doc)
    model = [(e, _x(e)) for e in msp]
    out = []
    count = len(sheets) if not only else min(only, len(sheets))
    wanted = [k - 1 for k in pick if 1 <= k <= len(sheets)] if pick else range(count)
    for k in wanted:
        lay = sheets[k]
        fig = plt.figure(figsize=(A3[0] / 25.4, A3[1] / 25.4), dpi=dpi)
        paper = fig.add_axes([0, 0, 1, 1])
        paper.set_axis_off()
        # the sheet template: its legend swatches drawn solid in the preview (their fine patterns are slow to draw)
        Frontend(RenderContext(doc), MatplotlibBackend(paper, adjust_figure=False),
                 config=cfg.with_changes(hatch_policy=HatchPolicy.SHOW_SOLID)).draw_entities(
            [e for e in lay if e.dxftype() != "VIEWPORT"])
        paper.set_aspect("auto")
        paper.set_xlim(0, A3[0])
        paper.set_ylim(0, A3[1])
        vp = _viewport(lay)
        if vp is not None:
            cx, cy, w, h = vp.dxf.center.x, vp.dxf.center.y, vp.dxf.width, vp.dxf.height
            mh = vp.dxf.view_height
            mw = mh * w / h
            mx, my = vp.dxf.view_center_point.x, vp.dxf.view_center_point.y
            box = fig.add_axes([(cx - w / 2) / A3[0], (cy - h / 2) / A3[1], w / A3[0], h / A3[1]])
            box.set_axis_off()
            box.patch.set_alpha(0)
            ents = [e for e, x in model if x != x or mx - mw / 2 - 1 <= x <= mx + mw / 2 + 1]
            Frontend(RenderContext(doc), MatplotlibBackend(box, adjust_figure=False), config=cfg).draw_entities(ents)
            box.set_aspect("auto")
            box.set_xlim(mx - mw / 2, mx + mw / 2)
            box.set_ylim(my - mh / 2, my + mh / 2)
        p = out_dir / f"{dxf_path.stem} - sheet {k + 1}.png"
        fig.savefig(p, dpi=dpi, facecolor="white")
        plt.close(fig)
        out.append(p)
    return out


def plot_pdfs(jobs: list, set_pdf: Optional[Path] = None, progress: Optional[Callable] = None) -> list:
    """Plots drawings to PDF, as they would come off the plotter: every sheet an A3 page in black at its
    lineweights, the sheet's template and its viewport's part of the model. `jobs`: [(dxf, pdf)], each written to
    its own PDF; with `set_pdf`, every page also goes into one PDF of the whole set, in order."""
    import ezdxf
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration, HatchPolicy, LineweightPolicy
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

    cfg = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK,
                        lineweight_policy=LineweightPolicy.ABSOLUTE, lineweight_scaling=1.0,
                        hatch_policy=HatchPolicy.SHOW_APPROXIMATE_PATTERN).with_changes(hatching_timeout=3.0)
    whole = PdfPages(set_pdf) if set_pdf else None
    total = 0
    docs = []
    for dxf, pdf in jobs:
        doc = ezdxf.readfile(dxf)
        docs.append((doc, pdf))
        total += len(sheet_layouts(doc))
    done = 0
    try:
        for doc, pdf in docs:
            model = [(e, _x(e)) for e in doc.modelspace()]
            with PdfPages(pdf) as one:
                for lay in sheet_layouts(doc):
                    fig = plt.figure(figsize=(A3[0] / 25.4, A3[1] / 25.4))
                    _draw_sheet(fig, doc, lay, model, cfg, Frontend, RenderContext, MatplotlibBackend, HatchPolicy)
                    one.savefig(fig)
                    if whole is not None:
                        whole.savefig(fig)
                    plt.close(fig)
                    done += 1
                    if progress:
                        progress(done, total)
    finally:
        if whole is not None:
            whole.close()
    return [pdf for _doc, pdf in docs]


def _draw_sheet(fig, doc, lay, model, cfg, Frontend, RenderContext, MatplotlibBackend, HatchPolicy) -> None:
    """One sheet onto a figure the size of the paper: the layout's own entities, then its viewport's part of the
    model drawn inside the viewport."""
    paper = fig.add_axes([0, 0, 1, 1])
    paper.set_axis_off()
    Frontend(RenderContext(doc), MatplotlibBackend(paper, adjust_figure=False),
             config=cfg.with_changes(hatch_policy=HatchPolicy.SHOW_SOLID)).draw_entities(
        [e for e in lay if e.dxftype() != "VIEWPORT"])
    paper.set_aspect("auto")
    paper.set_xlim(0, A3[0])
    paper.set_ylim(0, A3[1])
    vp = _viewport(lay)
    if vp is None:
        return
    cx, cy, w, h = vp.dxf.center.x, vp.dxf.center.y, vp.dxf.width, vp.dxf.height
    mh = vp.dxf.view_height
    mw = mh * w / h
    mx, my = vp.dxf.view_center_point.x, vp.dxf.view_center_point.y
    box = fig.add_axes([(cx - w / 2) / A3[0], (cy - h / 2) / A3[1], w / A3[0], h / A3[1]])
    box.set_axis_off()
    box.patch.set_alpha(0)
    ents = [e for e, x in model if x != x or mx - mw / 2 - 1 <= x <= mx + mw / 2 + 1]
    Frontend(RenderContext(doc), MatplotlibBackend(box, adjust_figure=False), config=cfg).draw_entities(ents)
    box.set_aspect("auto")
    box.set_xlim(mx - mw / 2, mx + mw / 2)
    box.set_ylim(my - mh / 2, my + mh / 2)
