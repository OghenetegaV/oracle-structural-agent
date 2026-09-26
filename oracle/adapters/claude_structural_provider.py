"""Oracle — Claude-Backed Structural Proposal Provider

Purpose:
    A real implementation of `oracle.structural_intent.proposal_provider.StructuralProposalProvider`,
    backed by the Claude API instead of the mechanical grid-crossing/wall-intersection heuristic in
    `oracle.structural_intent.ga`. It reads the SAME approved architecture the deterministic engine
    reads (walls, grid axes, footprint, exclusion zones, levels, and whatever the base engine already
    proposed), asks Claude to reason about a sensible preliminary framing the way an engineer skimming
    the drawing would, and comes back with plain-English reasoning for every column, beam and slab panel
    it suggests -- instead of a mechanical "at the intersection of grid B and grid 3".

Role in Oracle:
    Phase 4C. Nothing here is trusted blindly: every evidence reference Claude gives is checked against
    the real architectural observation ids Oracle sent it (an unknown id makes that one candidate
    unusable and it is dropped, not silently kept); every field goes through the same StructuralCandidate/
    StructuralRelationship validation as any other candidate; and the caller registers the result through
    the SAME add_structural_proposals()/decide_candidate() gate as the deterministic engine -- Claude's
    output is PROPOSED, Oracle-origin, and moves only under a recorded engineer decision, exactly like
    every other proposal in Oracle. It never proposes a live load or an extra dead load (Claude is told
    not to, and any it invents anyway are stripped before the candidate is built).

Dependencies:
    oracle.adapters.claude_client, oracle.core, oracle.structural_intent.ga (GAOption/GAResult, and the
    read-only geometry helpers it already has: _footprint, _exclusion_zones, _axis_lookup). No CAD library.

Consumers:
    oracle.application.session (generate_ai_structural_framing, called in turn by oracle.application.chat's "propose with Claude" action).

Status:
    Phase 4C.

Migration/Notes:
    One option only (ga_group "AI"), not two: asking a model for two genuinely different, well-reasoned
    layouts in one pass tends to produce a real one and a token one, which is worse than being honest
    that there is one AI-suggested reading. Support/continuity/transfer are not yet AI-authored (the
    deterministic engine still owns that reasoning if it is run separately); see docs/PHASE_4C_CHAT.md.
"""

from __future__ import annotations

import json
from typing import Optional

from oracle.core import CandidateKind, ElementCondition, EvidenceRef, StructuralCandidate

from ..structural_intent.ga import (
    DEFAULT_BEAM_SECTION, DEFAULT_COLUMN_SECTION, DEFAULT_ROOF_BEAM_SECTION, DEFAULT_SLAB_THICKNESS_MM, GAOption, GAResult, PLAN, _axis_lookup,
    _exclusion_zones, _footprint,
)
from ..structural_intent.generate import _axes_of, _walls_of, _where_point, _where_wall
from .claude_client import ClaudeUnavailable, call_claude_json

SYSTEM_PROMPT = """You are assisting a structural engineer who is reviewing a drawing inside Oracle, a structural-engineering decision-support tool.

You will be given the APPROVED architecture of one building level (or several): its footprint, its labelled structural grid, the walls Oracle
measured, any openings/stairs/shafts to avoid, and any columns Oracle already found drawn on the plan.

Your job is to propose a PRELIMINARY, sensible structural framing -- where columns and beams could reasonably go, and how the floor divides into
slab panels -- the way an experienced engineer would sketch one out from an architectural plan with no structural information on it yet. This is a
SUGGESTION for a human engineer to review, modify or reject. It is never a final design.

Rules, and they matter:
- Prefer aligning columns with wall intersections and the labelled grid. Avoid placing anything inside an opening, stair, shaft or lift zone.
- Keep spans reasonable for a preliminary scheme (roughly 4-9 m is typical; do not propose columns every metre, and do not leave 20 m spans unsupported).
- Every column, beam and panel you propose must cite the "evidence" ids (walls and/or grid axes) I gave you that justify it. Use ONLY ids I gave you.
  If nothing I gave you justifies a member, do not propose it.
- Write ONE clear, plain-English sentence of reasoning per item -- the kind of thing you'd say out loud pointing at the plan. No jargon, no "possible
  intersection of grid crossing coordinates". Say where it is in the drawing's own grid names when you can.
- Give each item a confidence from 0.05 to 0.85. Never claim certainty (never above 0.85): you have not walked the site and nothing here is confirmed.
- Do NOT propose a live load or an additional dead load for any panel. You have no way to know what a room is used for from geometry alone.
- If a level's information is too sparse to propose anything sensible, say so in that level's "notes" and propose nothing for it. Do not invent a
  framing just to have an answer.
- Respond with ONLY a JSON object, no other text, matching this shape exactly:

{
  "summary": "one short paragraph: your overall framing strategy across the levels you were given",
  "levels": [
    {
      "level_key": "<the level_key I gave you>",
      "notes": "why you could not propose anything here, or empty string",
      "columns": [{"x": 0.0, "y": 0.0, "evidence": ["<id>", "<id>"], "confidence": 0.5, "reason": "..."}],
      "beams": [{"from_xy": [0.0, 0.0], "to_xy": [0.0, 0.0], "evidence": ["<id>"], "confidence": 0.5, "reason": "..."}],
      "panels": [{"boundary": [[0.0,0.0],[0.0,0.0],[0.0,0.0],[0.0,0.0]], "evidence": ["<id>"],
                 "classification": "interior_panel|one_way|cantilever|one_short_edge_discontinuous|one_long_edge_discontinuous|"
                                   "two_adjacent_edges_discontinuous|two_short_edges_discontinuous|two_long_edges_discontinuous|"
                                   "one_long_edge_continuous|one_short_edge_continuous|four_edges_discontinuous|unclassified",
                 "direction_deg": null, "confidence": 0.5, "reason": "..."}]
    }
  ]
}
"""


def _level_payload(view, observations, axes, walls, footprint, existing_columns):
    if footprint is None:
        return None
    lookup = _axis_lookup(observations)
    evidence_ids = set()
    walls_json = []
    for w in walls:
        evidence_ids.add(w.obs.id)
        walls_json.append({"id": w.obs.id, "axis": w.axis, "thickness_mm": round(w.thickness), "length_mm": round(w.length),
                           "box": [round(v) for v in w.box], "where": _where_wall(axes, w) or ""})
    axes_json = []
    for direction, position, label in axes:
        obs = lookup.get((direction, round(position, -2)))
        if obs is None:
            continue
        evidence_ids.add(obs.id)
        axes_json.append({"id": obs.id, "direction": direction, "position": round(position), "label": label})
    zones = _exclusion_zones(observations)
    existing_json = [{"x": round(x), "y": round(y), "note": "Oracle already proposed a column here from a drawn symbol"}
                     for x, y in existing_columns]
    return {
        "level_key": view.level_key, "title": view.title or view.level_key, "footprint_mm": [round(v) for v in footprint],
        "walls": walls_json, "grid_axes": axes_json, "avoid_zones_mm": [[round(v) for v in z] for z in zones],
        "existing_columns_mm": existing_json,
    }, evidence_ids


class ClaudeGAProvider:
    """A StructuralProposalProvider backed by a real Claude call. See the module docstring for the contract."""

    def propose(self, approved, source_id: str, level_key: Optional[str] = None) -> GAResult:
        plan_views = [v for v in approved.views if v.kind == PLAN and v.variant is None and (level_key is None or v.level_key == level_key)]
        by_view: dict = {}
        for o in approved.observations:
            by_view.setdefault(o.view_id, []).append(o)
        levels_payload, evidence_by_level, view_by_level = [], {}, {}
        for view in plan_views:
            observations = by_view.get(view.id, [])
            axes = _axes_of(observations)
            walls = _walls_of(observations)
            footprint = _footprint(observations)
            existing = [tuple(_centroid(o.geometry_mm)) for o in observations if o.kind == "column_symbol" and o.geometry_mm]
            payload = _level_payload(view, observations, axes, walls, footprint, [e for e in existing if e])
            if payload is None:
                continue
            data, evidence_ids = payload
            levels_payload.append(data)
            evidence_by_level[view.level_key] = evidence_ids
            view_by_level[view.level_key] = view
        if not levels_payload:
            return GAResult(notes=["No plan level had a wall footprint Oracle could describe to Claude: nothing was sent."])

        try:
            reply = call_claude_json(SYSTEM_PROMPT, json.dumps({"levels": levels_payload}))
        except ClaudeUnavailable:
            raise
        except RuntimeError as exc:
            return GAResult(notes=[f"Claude could not produce a usable framing: {exc}"])

        option = GAOption("AI", f"{source_id}: Claude's suggestion", str(reply.get("summary") or "A preliminary framing suggested by Claude."))
        counter = [1]

        def new_id(prefix: str) -> str:
            i = f"{prefix}-AI-{counter[0]:04d}"
            counter[0] += 1
            return i

        result = GAResult(options=[option])
        for level in reply.get("levels") or []:
            key = level.get("level_key")
            view = view_by_level.get(key)
            if view is None:
                continue
            allowed = evidence_by_level.get(key, set())
            if level.get("notes"):
                result.notes.append(f"Claude, on {view.title or key}: {level['notes']}")
            level_id = next((l.id for l in approved.levels if l.key == key), None)
            keys = [l.key for l in sorted((l for l in approved.levels if l.key), key=lambda l: l.index)]
            idx = keys.index(key) if key in keys else -1
            level_to_key = keys[idx + 1] if 0 <= idx < len(keys) - 1 else None
            roof = bool(view.title and "roof" in view.title.lower())
            for col in level.get("columns") or []:
                refs = _evidence(col.get("evidence"), allowed)
                if refs is None or "x" not in col or "y" not in col:
                    continue
                cid = new_id("SC")
                xy = (float(col["x"]), float(col["y"]))
                place = _where_point(_axes_of(by_view.get(view.id, [])), xy)
                c = StructuralCandidate(
                    id=cid, kind=CandidateKind.COLUMN_CANDIDATE, source_id=source_id, role="column", condition=ElementCondition.NEW,
                    reason=f"Claude suggests: {col.get('reason') or 'a preliminary column here.'} (a Claude-suggested framing, not read from a "
                           "drawn symbol; no section is confirmed)",
                    confidence=_clip(col.get("confidence")), evidence=refs, level_key=key, level_to_key=level_to_key, level_id=level_id,
                    geometry_mm=(xy,), frame=view.frame, grid=place, ga_group="AI", required=True,
                    proposed_attributes={"section": dict(DEFAULT_COLUMN_SECTION)})
                option.candidates.append(c)
            for beam in level.get("beams") or []:
                refs = _evidence(beam.get("evidence"), allowed)
                if refs is None or "from_xy" not in beam or "to_xy" not in beam:
                    continue
                section = DEFAULT_ROOF_BEAM_SECTION if roof else DEFAULT_BEAM_SECTION
                a, b = tuple(float(v) for v in beam["from_xy"]), tuple(float(v) for v in beam["to_xy"])
                c = StructuralCandidate(
                    id=new_id("SC"), kind=CandidateKind.BEAM_CANDIDATE, source_id=source_id, role="beam", condition=ElementCondition.NEW,
                    reason=f"Claude suggests: {beam.get('reason') or 'a preliminary beam here.'} No size is confirmed.",
                    confidence=_clip(beam.get("confidence")), evidence=refs, level_key=key, level_id=level_id, geometry_mm=(a, b), frame=view.frame,
                    ga_group="AI", required=True, proposed_attributes={"section": dict(section)})
                option.candidates.append(c)
            for panel in level.get("panels") or []:
                refs = _evidence(panel.get("evidence"), allowed)
                boundary = panel.get("boundary")
                if refs is None or not boundary or len(boundary) < 3:
                    continue
                attrs = {"thickness_mm": DEFAULT_SLAB_THICKNESS_MM}
                case = panel.get("classification")
                if case:
                    attrs["load_transfer_case"] = case
                if panel.get("direction_deg") is not None:
                    try:
                        attrs["load_direction_deg"] = float(panel["direction_deg"]) % 360.0
                    except (TypeError, ValueError):
                        pass
                c = StructuralCandidate(
                    id=new_id("SC"), kind=CandidateKind.SLAB_PANEL_CANDIDATE, source_id=source_id, role="slab", condition=ElementCondition.NEW,
                    reason=f"Claude suggests: {panel.get('reason') or 'a preliminary slab panel.'} No live load or additional dead load is "
                           "proposed: Oracle and Claude both have no way to know this room's use from the drawing.",
                    confidence=_clip(panel.get("confidence")), evidence=refs, level_key=key, level_id=level_id,
                    geometry_mm=tuple((float(p[0]), float(p[1])) for p in boundary), frame=view.frame, required=True, proposed_attributes=attrs)
                result.panels.append(c)
        if not option.candidates:
            result.options = []
            result.notes.append("Claude did not propose anything usable (every item either cited unknown evidence or was missing required fields).")
        return result


def _centroid(points):
    pts = list(points or ())
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)) if pts else None


def _evidence(ids, allowed: set):
    """Only evidence ids Oracle actually gave Claude are trusted; anything else means the whole item is dropped."""
    if not ids:
        return None
    ids = [i for i in ids if isinstance(i, str)]
    if not ids or not set(ids) <= allowed:
        return None
    return tuple(EvidenceRef("observation", i, "measured") for i in ids)


def _clip(value) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 0.4
    return round(min(0.85, max(0.05, v)), 2)
