"""Oracle — Structural Model Builder: approved intent to BuildingModel

Purpose:
    The ONLY transition from structural intent to the BuildingModel. It reads approved_structural_intent() (engineer-approved, active, level-established
    intent) and creates a structural element ONLY where the intent carries everything the model requires from the engineer: established levels, geometry
    that really locates the member, and engineer-supplied values (a section for a column or beam, a thickness for a slab or wall). Anything else is
    reported as not built, with the reason, and nothing is invented: no default section, no assumed thickness, no guessed level.

Role in Oracle:
    Phase 4's end. A PROPOSED, REJECTED, OVERRIDDEN or SUPERSEDED candidate can never reach this code (the projection excludes it); a DEMOLISHED item is
    inactive and not built; a candidate whose evidence is aggregated linework cannot locate a single member and is not built. Every element made keeps
    typed evidence: it is linked (EvidenceLink, under the engineer decision that accepted the intent) to the approved observations, and the candidate
    records `realised_as`, so trace(element) reaches intent, observation, provenance and source.

Dependencies:
    oracle.core only. No CAD code.

Consumers:
    oracle.application.session (build_structural_model), tests.

Status:
    Phase 4.

Migration/Notes:
    Element and node ids are made from the candidate id (C-SC0007, N-SC0007-a) so they are stable and traceable.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from oracle.core import (
    Beam, BuildingModel, Column, Node, OracleProject, Point2D, Polygon2D, Section, Slab, Stair, Opening, Target, ValidationError, ValueStatus, ValueStatusRecord,
)


@dataclass
class BuildReport:
    created: list = field(default_factory=list)       # (candidate id, element id)
    skipped: list = field(default_factory=list)       # (candidate id, why not)


def _tag(candidate_id: str) -> str:
    return candidate_id.replace("-", "")


def build_structural_model(project: OracleProject, source_id=None) -> BuildReport:
    intent = project.approved_structural_intent(source_id)
    report = BuildReport()
    building = project.building
    if building is None:
        for item in intent.items:
            report.skipped.append((item.id, "no building levels have been established by an engineer"))
        return report
    for item in intent.items:
        if item.realised_as:
            continue
        why = _why_not(item)
        if why:
            report.skipped.append((item.id, why))
            continue
        try:
            element = _make(project, building, item)
        except ValidationError as exc:
            report.skipped.append((item.id, str(exc)))
            continue
        project.realise_candidate(item.id, element.id)
        for name in ("section", "thickness_mm"):
            if name in item.attributes:
                project.set_value_status(ValueStatusRecord(Target.element(element.id), name, ValueStatus.ENGINEER_DEFINED, decision_id=item.decision_id))
        report.created.append((item.id, element.id))
    return report


def _why_not(item) -> str:
    if not item.active:
        return "the engineer marked it demolished: it is not part of the active model"
    if item.role in ("non_structural", "unknown"):
        return f"the engineer's decision leaves it with role {item.role.replace('_', ' ')}: nothing structural to build"
    if not item.level_resolved:
        return "its level has not been established by an engineer"
    if any(exactness == "aggregated" for _ref, exactness in item.evidence) and item.role in ("column", "beam", "wall"):
        return "its evidence is aggregated linework: it cannot locate a single member"
    if item.role == "column" and ("section" not in item.attributes or not item.level_to_key):
        return "a column needs an engineer-supplied section and a level above it"
    if item.role == "beam" and ("section" not in item.attributes or len(item.geometry_mm) < 2):
        return "a beam needs an engineer-supplied section and two end points"
    if item.role == "slab" and ("thickness_mm" not in item.attributes or len(item.geometry_mm) < 3):
        return "a slab needs an engineer-supplied thickness and a boundary"
    if item.role not in ("column", "beam", "slab", "opening", "stair"):
        return f"a {item.role} is not built in this phase"
    if item.role in ("opening", "stair") and len(item.geometry_mm) < 3:
        return "it has no boundary"
    return ""


def _level(building: BuildingModel, key: str):
    for level in building.levels:
        if level.key == key:
            return level
    raise ValidationError(f"level {key} is not established")


def _make(project, building: BuildingModel, item):
    tag = _tag(item.id)
    points = [Point2D(x, y) for x, y in item.geometry_mm]
    if item.role == "column":
        x = sum(p.x_mm for p in points) / len(points)
        y = sum(p.y_mm for p in points) / len(points)
        element = Column(f"C-{tag}", _level(building, item.level_key).id, _level(building, item.level_to_key).id, Point2D(x, y),
                         Section.from_dict(dict(item.attributes["section"])))
    elif item.role == "beam":
        level = _level(building, item.level_key)
        a, b = Node(f"N-{tag}-a", level.id, points[0]), Node(f"N-{tag}-b", level.id, points[-1])
        building.add_node(a)
        building.add_node(b)
        element = Beam(f"B-{tag}", level.id, a.id, b.id, Section.from_dict(dict(item.attributes["section"])))
    elif item.role == "slab":
        element = Slab(f"S-{tag}", _level(building, item.level_key).id, Polygon2D(points), float(item.attributes["thickness_mm"]))
    elif item.role == "stair":
        upper = item.level_to_key
        if not upper:
            raise ValidationError("a stair needs a level above it")
        element = Stair(f"ST-{tag}", _level(building, item.level_key).id, _level(building, upper).id, Polygon2D(points))
    else:
        element = Opening(f"O-{tag}", _level(building, item.level_key).id, Polygon2D(points))
    building.add_element(element)
    return element
