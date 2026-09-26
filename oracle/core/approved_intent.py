"""Oracle — Approved Structural Intent (read-only projection)

Purpose:
    The read-only view of structural intent that an ENGINEER has approved, for a future structural engine to consume without knowing how the drawing was
    read: what the engineer accepted (a possible column that stands as an existing retained column, a wall confirmed as an architectural partition, ...),
    the relationships the engineer accepted (support, continuity, transfer), the engineer's free-form guidance, and what is still undecided. Oracle's own
    proposals appear only as a count of open decisions: a PROPOSED, REJECTED, OVERRIDDEN or SUPERSEDED record is never in the projection.

Role in Oracle:
    The Phase 4 counterpart of approved_architecture(): domain terms only (roles, conditions, levels, millimetres), no CAD vocabulary, no drawing or
    handle identifiers, immutable (frozen dataclasses, tuples and read-only mappings). It is built from the project's structural registries and refuses
    to guess a source when the project has several. The BuildingModel transition (oracle.structural_intent.builder) reads THIS and nothing else.

Dependencies:
    oracle.core.structural, common; standard library.

Consumers:
    OracleProject.approved_structural_intent(), oracle.structural_intent.builder, tests.

Status:
    Core (added in schema 0.6.0).

Migration/Notes:
    An item whose condition is DEMOLISHED is included (the engineer's decision) but marked inactive: it is not part of the active model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Optional

from .common import Target, ValidationError
from .structural import ElementCondition, ProposalStatus


@dataclass(frozen=True)
class IntentItem:
    id: str
    kind: str
    role: str
    condition: str
    active: bool                                   # False for a DEMOLISHED item
    level_key: Optional[str]
    level_to_key: Optional[str]
    level_id: Optional[str]                        # None until an engineer establishes the level: never guessed
    geometry_mm: tuple
    frame: str
    grid: Optional[str]
    reason: str
    confidence: float
    evidence: tuple                                # ((observation id, exactness), ...)
    decision_id: str
    origin: str                                    # "oracle" (an accepted proposal) or "engineer" (the engineer's own version)
    modified_from: Optional[str]
    attributes: object                             # engineer-supplied values only (read-only mapping) -- the ONLY thing the builder ever reads
    proposed_attributes: object                     # what Oracle SUGGESTED (read-only mapping); informational, never authoritative, never built from
    guidance: tuple                                # the engineer's own words about it, verbatim
    realised_as: Optional[str]
    ga_group: Optional[str]                        # which preliminary GA framing option this came from, if any

    @property
    def level_resolved(self) -> bool:
        return self.level_id is not None


@dataclass(frozen=True)
class IntentRelation:
    id: str
    relation: str
    subtype: Optional[str]
    subject: str
    other: Optional[str]
    reason: str
    confidence: float
    decision_id: str
    ga_group: Optional[str]                        # which preliminary GA framing option this came from, if any


@dataclass(frozen=True)
class ApprovedStructuralIntent:
    source_id: str
    revision: Optional[str]
    items: tuple
    relations: tuple
    open_decisions: tuple                          # (id, message): required proposals still waiting for the engineer
    levels_established: bool

    @property
    def ready(self) -> bool:
        return not self.open_decisions and self.levels_established

    def to_dict(self) -> dict:
        def row(o):
            return {k: (dict(v) if isinstance(v, MappingProxyType) else list(v) if isinstance(v, tuple) else v) for k, v in o.__dict__.items()}
        return {"source_id": self.source_id, "revision": self.revision, "ready": self.ready, "levels_established": self.levels_established,
                "open_decisions": [list(d) for d in self.open_decisions], "items": [row(i) for i in self.items], "relations": [row(r) for r in self.relations]}


def approved_structural_intent(project, source_id: Optional[str] = None) -> ApprovedStructuralIntent:
    from . import structural_ops as ops
    archs = project.architectures
    if source_id is None:
        if not archs:
            raise ValidationError("This project has no architectural interpretation.")
        if len(archs) > 1:
            raise ValidationError(f"This project has several sources; name one: {[a.drawing.id for a in archs]}.")
        source_id = archs[0].drawing.id
    arch = project.architecture_of(source_id)
    items = []
    for c in project.structural_candidates:
        if c.source_id != source_id or c.status != ProposalStatus.ACCEPTED:
            continue
        guidance = tuple(project.get_clarification(i).statement for i in c.clarification_ids)
        items.append(IntentItem(c.id, c.kind.value, c.role, c.condition.value, c.condition != ElementCondition.DEMOLISHED, c.level_key, c.level_to_key,
                                c.level_id, tuple(c.geometry_mm), c.frame, c.grid, c.reason, c.confidence,
                                tuple((e.ref, e.exactness) for e in c.evidence if e.kind != "clarification"), c.decision_id, c.origin, c.modified_from,
                                MappingProxyType(dict(c.attributes)), MappingProxyType(dict(c.proposed_attributes)), guidance, c.realised_as, c.ga_group))
    relations = tuple(IntentRelation(r.id, r.relation.value, r.subtype, r.subject, r.other, r.reason, r.confidence, r.decision_id, r.ga_group)
                      for r in project.structural_relationships if r.source_id == source_id and r.status == ProposalStatus.ACCEPTED)
    open_decisions = tuple((i, m) for i, m in ops.open_required(project)
                           if (project._structural_candidates.get(i) or project._structural_relationships[i]).source_id == source_id)
    levels = bool(project.building and project.building.levels)
    return ApprovedStructuralIntent(source_id, arch.drawing.revision, tuple(items), relations, open_decisions, levels)
