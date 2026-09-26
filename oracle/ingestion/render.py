"""Oracle — Drawing Linework (for display)

Purpose:
    Opens a DXF or DWG once and returns both the neutral DrawingDocument (for interpretation) and the
    drawing's visible linework: every line, arc, circle, polyline, spline and text in model space, with
    block references expanded into what they actually draw (doors, windows, furniture, grid heads). This
    is what a person sees when they open the file, flattened to polylines so any UI or image renderer can
    draw it without a CAD library.

Role in Oracle:
    Ingestion. The DrawingDocument keeps blocks as single INSERT records (right for reasoning); the
    linework expands them (right for looking at). Both come from one ezdxf read.

Dependencies:
    ezdxf; oracle.ingestion.dxf_reader.

Consumers:
    oracle.studio.

Status:
    Oracle Studio.

Migration/Notes:
    Solid hatch fills and paper space are skipped: fills hide the linework underneath and the sample
    drawings put everything in model space. Coordinates stay in file units.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .dxf_reader import IngestionError, _from_ezdxf, convert_dwg_to_dxf
from .drawing import DrawingDocument, file_sha256

_CURVES = {"LINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE", "LWPOLYLINE", "POLYLINE"}
_TEXTS = {"TEXT", "MTEXT", "ATTRIB"}
_MAX_DEPTH = 4


@dataclass
class Linework:
    """Polylines and texts in file units. A path is (layer, ((x, y), ...)); a text is
    (layer, x, y, text, height, rotation_deg)."""

    paths: list = field(default_factory=list)
    texts: list = field(default_factory=list)
    skipped: int = 0


def load_sheet(path, *, oda_converter: Optional[str] = None) -> tuple:
    """(DrawingDocument, Linework) for a .dxf or .dwg."""
    path = Path(path)
    if not path.exists():
        raise IngestionError(f"No such file: {path}")
    suffix = path.suffix.lower()
    if suffix not in (".dxf", ".dwg"):
        raise IngestionError(f"Unsupported file type {path.suffix!r}; expected .dxf or .dwg.")
    digest = file_sha256(path)
    if suffix == ".dwg":
        with tempfile.TemporaryDirectory(prefix="oracle_sheet_") as tmp:
            dxf = convert_dwg_to_dxf(path, Path(tmp), oda_converter)
            return _load(dxf, path.name, digest)
    return _load(path, path.name, digest)


def _load(dxf_path: Path, display_name: str, digest: str) -> tuple:
    import ezdxf
    try:
        doc = ezdxf.readfile(str(dxf_path))
    except Exception:
        try:
            from ezdxf import recover
            doc, _auditor = recover.readfile(str(dxf_path))
        except Exception as exc:
            raise IngestionError(f"Could not read {display_name} as a drawing: {exc}") from exc
    document: DrawingDocument = _from_ezdxf(doc, display_name, digest)
    return document, linework_of(doc, document.extents)


def linework_of(doc, extents: Optional[tuple] = None) -> Linework:
    """The visible linework of an ezdxf document's model space."""
    from ezdxf import path as ezpath
    if extents:
        size = max(extents[2] - extents[0], extents[3] - extents[1])
    else:
        size = 1000.0
    tolerance = max(size * 2e-5, 1e-6)
    out = Linework()

    def visit(entity, layer: Optional[str], depth: int) -> None:
        kind = entity.dxftype()
        own = entity.dxf.get("layer", "0")
        # entities inside a block on layer "0" take the layer of the block reference (AutoCAD's rule)
        eff = layer if (layer is not None and own == "0") else own
        try:
            if kind in _CURVES:
                p = ezpath.make_path(entity)
                pts = tuple((round(v.x, 3), round(v.y, 3)) for v in p.flattening(tolerance))
                if len(pts) >= 2:
                    out.paths.append((eff, pts))
            elif kind in _TEXTS:
                text = entity.plain_text() if kind == "MTEXT" else entity.dxf.get("text", "")
                text = (text or "").strip()
                if text:
                    ins = entity.dxf.insert
                    height = entity.dxf.get("char_height" if kind == "MTEXT" else "height", 1.0)
                    out.texts.append((eff, round(ins.x, 3), round(ins.y, 3), text, float(height or 1.0),
                                      float(entity.dxf.get("rotation", 0.0) or 0.0)))
            elif kind == "INSERT" and depth < _MAX_DEPTH:
                for child in entity.virtual_entities():
                    visit(child, eff, depth + 1)
                for attrib in getattr(entity, "attribs", []):
                    visit(attrib, eff, depth + 1)
            elif kind == "DIMENSION" and depth < _MAX_DEPTH:
                for child in entity.virtual_entities():
                    visit(child, eff, depth + 1)
            elif kind == "HATCH":
                pass
            else:
                out.skipped += 1
        except Exception:                                   # noqa: BLE001 - one bad entity must not sink the sheet
            out.skipped += 1

    for e in doc.modelspace():
        visit(e, None, 0)
    return out
