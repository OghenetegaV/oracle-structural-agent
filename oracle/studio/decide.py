"""Oracle Studio — the engineer's answers to the design's questions

Purpose:
    One place that records an answer to a question the design raised, so the Design step's buttons and the
    agent's answer_design_question tool take exactly the same path:
      - "stair:<id>": the stair's structural scheme (the stairs are designed again at once, no analysis);
      - "foundation", "foundation_boundary", "no_wall": the foundation system, the site boundary's grid lines and
        the first-floor beams with no wall under them (the foundation is designed again at once);
      - "beam:<key>": links at 150 mm with a section ("allow150"), "ga" (enlarge in the GA), "leave", "reset".

Role in Oracle:
    Moved out of oracle.studio.server unchanged so the agent (oracle.studio.agent) can use it.

Consumers:
    oracle.studio.server (/api/design/decide), oracle.studio.agent.tools.
"""

from __future__ import annotations

from typing import Optional

from . import design as design_mod


def decide(p, key: str, choice, section: Optional[list] = None) -> dict:
    """Record the answer. Returns {"decisions", "results"?}. Raises ValueError for an answer it cannot take."""
    basis = design_mod.DesignBasis.from_dict(p.basis)
    if key.startswith("stair:"):
        from .detailing.stair import SCHEMES
        if choice not in SCHEMES:
            raise ValueError(f"Unknown scheme {choice!r}.")
        p.decisions.setdefault("stair_schemes", {})[key[6:]] = choice
        results = design_mod.load_results(p)
        if results is not None and results.get("elements") is not None:
            results["elements"]["stairs"] = design_mod.stair_elements(p, results, basis)
            design_mod.results_path(p).write_text(design_mod.to_json(results), encoding="utf-8")
        return {"decisions": p.decisions, "results": results}
    if key in ("foundation", "foundation_boundary", "no_wall"):
        from .detailing.foundation_design import SYSTEMS
        if key == "foundation" and choice not in SYSTEMS:
            raise ValueError(f"Unknown foundation system {choice!r}.")
        if key != "foundation" and not (isinstance(choice, list) and all(isinstance(c, str) for c in choice)):
            raise ValueError(f"{key} takes a list of names.")
        p.decisions["foundation_system" if key == "foundation" else key] = choice
        results = design_mod.load_results(p)
        if results is not None and results.get("elements") is not None:
            results["elements"]["foundation"], results["elements"]["footings"] = \
                design_mod.foundation_elements(p, results, basis)
            design_mod.results_path(p).write_text(design_mod.to_json(results), encoding="utf-8")
        return {"decisions": p.decisions, "results": results}
    if not key.startswith("beam:"):
        raise ValueError("Decisions are about beams, stairs and the foundation.")
    dec = p.decisions
    for name in ("links_150", "dismissed"):
        dec[name] = [k for k in dec.get(name, []) if k != key]
    if choice == "allow150":
        dec["links_150"].append(key)
        if section:
            lv = next((l for l in p.levels if key in {b["key"] for b in p.analysis()[p.levels.index(l)]["beams"]}), None)
            if lv is not None:
                p.checkpoint()
                lv.ga.set_size(key, [int(section[0]), int(section[1])], "design")
    elif choice == "leave":
        dec["dismissed"].append(key)
    elif choice not in ("ga", "reset"):
        raise ValueError(f"Unknown choice {choice!r}.")
    return {"decisions": dec}
