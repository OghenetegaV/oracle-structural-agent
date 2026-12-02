"""Oracle Studio — Design Codes

Purpose:
    The design codes a project can be designed to, chosen by the engineer when the project starts: BS 8110-1:1997,
    Eurocode 2 (EN 1992-1-1 with the UK National Annex) and ACI 318-19 (SI). For each: its name, its ultimate load
    combination and pattern loading (for the STAAD model), its default steel, the engine that designs beams and
    columns, and which parts of Studio are ready for it yet.

Role in Oracle:
    The one place the rest of Studio asks "which code, and what does it say". BS 8110 is served by the engine
    Studio always had (oracle.studio.bs8110), untouched; a project with no code recorded is a BS 8110 project, so
    every project made before the choice existed carries on exactly as before.

Dependencies:
    oracle.studio.bs8110, ec2, aci318.

Consumers:
    oracle.studio.staad (combinations), design, server, web (the choice), calcsheets, detailing.run.

Status:
    Oracle Studio (design codes: BS 8110, Eurocode 2 and ACI 318-19, every element, the detailing and the
    calculation sheets).

Migration/Notes:
    `ready` says what each code can do, so a part not yet available to a code would be said so plainly instead of
    designed to the wrong code. Choosing a code sets its steel, and for ACI 318 its minimum covers, in the design
    basis.
"""

from __future__ import annotations

DEFAULT = "bs8110"

CODES = {
    "bs8110": {
        "name": "BS 8110-1:1997", "short": "BS 8110",
        "about": "British Standard, with BS 6399 loading. Your office's standard so far.",
        "gamma_g": 1.4, "gamma_q": 1.6, "pattern_off": 1.0,
        "uls": "1.4Gk + 1.6Qk", "uls_ref": "BS 8110 cl 2.4.3", "pattern_ref": "BS 8110 cl 3.2.1.2.2",
        "pattern_text": "alternate bays at 1.4Gk + 1.6Qk with the others at 1.0Gk",
        "steel": {}, "ready": {"frame": True, "slabs": True, "foundations": True, "stairs": True, "details": True,
                               "calcs": True},
    },
    "ec2": {
        "name": "Eurocode 2 (EN 1992-1-1, UK National Annex)", "short": "Eurocode 2",
        "about": "UK National Annex values, EN 1990 combinations, EN 1991 loading, B500 steel.",
        "gamma_g": 1.35, "gamma_q": 1.5, "pattern_off": 1.35,
        "uls": "1.35Gk + 1.5Qk", "uls_ref": "EN 1990 expression 6.10, UK NA", "pattern_ref": "EN 1992-1-1 cl 5.1.3, UK NA",
        "pattern_text": "alternate bays at 1.35Gk + 1.5Qk with the others at 1.35Gk",
        "steel": {"fyk": 500.0, "fywk": 500.0},
        "ready": {"frame": True, "slabs": True, "foundations": True, "stairs": True, "details": True, "calcs": True},
    },
    "aci318": {
        "name": "ACI 318-19 (SI units)", "short": "ACI 318",
        "about": "American Concrete Institute, in SI units (MPa, mm, kN), metric bars, Grade 420 steel.",
        "gamma_g": 1.2, "gamma_q": 1.6, "pattern_off": 1.2,
        "uls": "1.2D + 1.6L", "uls_ref": "ACI 318-19 Table 5.3.1", "pattern_ref": "ACI 318-19 cl 6.4",
        "pattern_text": "alternate bays at 1.2D + 1.6L with the others at 1.2D",
        "steel": {"fyk": 420.0, "fywk": 420.0},
        # the minimum covers of ACI 318-19 Table 20.5.1.3.1 (not exposed to weather or the ground: slabs 20, beams and
        # columns 40 to the stirrups; cast against and permanently in contact with the ground 75), set when the code
        # is chosen; the engineer can change them in the design basis
        "covers": {"cover_slab": 20.0, "cover_beam": 40.0, "cover_column": 40.0, "cover_foundation": 75.0},
        "ready": {"frame": True, "slabs": True, "foundations": True, "stairs": True, "details": True, "calcs": True},
    },
}

WHAT = {"frame": "beams and columns", "slabs": "slabs", "foundations": "foundations", "stairs": "staircases",
        "details": "detail drawings", "calcs": "calculation sheets"}


def code_of(basis) -> str:
    """The project's code: the one recorded in its design basis, else BS 8110 (projects from before the choice)."""
    c = getattr(basis, "design_code", None) if not isinstance(basis, dict) else basis.get("design_code")
    return c if c in CODES else DEFAULT


def info(code: str) -> dict:
    return CODES.get(code, CODES[DEFAULT])


def ready(code: str, part: str) -> bool:
    return bool(info(code)["ready"].get(part))


def not_ready(code: str, part: str) -> str:
    """What Studio says where a part is not yet available for a code."""
    return (f"{WHAT.get(part, part).capitalize()} to {info(code)['short']} are not in Studio yet: they come in the next phase "
            f"of the {info(code)['short']} work. Nothing has been designed to another code in their place.")


def engine(code: str):
    """The module that designs beams and columns to `code` (design_beam, design_column, the same interface)."""
    if code == "ec2":
        from . import ec2
        return ec2
    if code == "aci318":
        from . import aci318
        return aci318
    from . import bs8110
    return bs8110


def materials(basis):
    """The design materials for the project's code, from its design basis."""
    code = code_of(basis)
    if code == "ec2":
        from .ec2 import Materials
        return Materials(basis.fck, basis.fyk, basis.fywk, basis.cover_beam, basis.cover_column, basis.cover_slab)
    if code == "aci318":
        from .aci318 import Materials
        return Materials(basis.fck, basis.fyk, basis.fywk, basis.cover_beam, basis.cover_column, basis.cover_slab)
    from .bs8110 import Materials
    return Materials(basis.fcu, basis.fy, basis.fyv, basis.cover_beam, basis.cover_column, basis.cover_slab)


def listing() -> list:
    """The codes for the engineer to choose from, with what each can do yet."""
    return [{"key": k, "name": v["name"], "short": v["short"], "about": v["about"], "uls": v["uls"],
             "ready": v["ready"]} for k, v in CODES.items()]
