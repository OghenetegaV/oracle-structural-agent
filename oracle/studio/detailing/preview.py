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
from typing import Optional

from .sheet import A1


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


def render_sheets(dxf_path: Path, scale: int, n_sheets: int, out_dir: Path, dpi: int = 120, only: int = 0,
                  pick: Optional[list] = None) -> list:
    """One PNG per sheet (or the first `only` sheets, or the sheets numbered in `pick`, from 1). Returns the paths."""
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
    W, H = A1[0] * scale, A1[1] * scale
    step = (A1[0] + 40) * scale
    by_sheet: dict = {}
    for e in msp:
        x = _x(e)
        k = int(x // step) if x == x else -1
        by_sheet.setdefault(k, []).append(e)
    out = []
    count = n_sheets if not only else min(only, n_sheets)
    wanted = [k - 1 for k in pick if 1 <= k <= n_sheets] if pick else range(count)
    for k in wanted:
        fig = plt.figure(figsize=(A1[0] / 25.4 * 0.5, A1[1] / 25.4 * 0.5), dpi=dpi)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_axis_off()
        ents = by_sheet.get(k, []) + by_sheet.get(-1, [])
        Frontend(RenderContext(doc), MatplotlibBackend(ax, adjust_figure=False), config=cfg).draw_entities(ents)
        ox = k * step
        ax.set_aspect("auto")
        ax.set_xlim(ox, ox + W)
        ax.set_ylim(0, H)
        p = out_dir / f"{dxf_path.stem} - sheet {k + 1}.png"
        fig.savefig(p, dpi=dpi, facecolor="white")
        plt.close(fig)
        out.append(p)
    return out
