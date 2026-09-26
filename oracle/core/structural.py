"""Oracle — Structural Intent: candidates, relationships and their vocabulary

Purpose:
    The domain layer BETWEEN the approved architectural model and the BuildingModel. A StructuralCandidate is Oracle's PROPOSAL of what an approved
    architectural observation may mean structurally ("possible column", "possible structural wall", "possible slab panel"); a StructuralRelationship
    proposes how candidates relate (support, continuity, transfer). Neither is a fact and neither is a structural element: an observation is not a
    column, and an Oracle candidate is not an engineer decision. Only an ENGINEER decision moves a proposal from PROPOSED to ACCEPTED, REJECTED or
    OVERRIDDEN, and only accepted intent (see oracle.core.approved_intent) can ever reach the BuildingModel.

Role in Oracle:
    Phase 4. Every candidate carries: what was observed (typed evidence references, with the honest distinction between EXACT evidence, one entity, and
    AGGREGATED evidence, many entities in one record), where (levels, geometry, frame), what structural role is proposed and why, how confident Oracle
    is, what alternatives exist (candidates sharing a group), whether the engineer accepted, rejected or modified it, and the condition (existing,
    retained, new, demolished, unknown). Alternatives about ONE observation coexist until the engineer decides; accepting one supersedes the rest and
    nothing is deleted. Engineer-supplied values (a section, a thickness) live in `attributes` and only on engineer-origin candidates: Oracle never
    invents a size, a material or a load.

Dependencies:
    oracle.core.common, architecture (level keys), elements (the Section shape check); standard library.

Consumers:
    oracle.core.project (registries, lifecycle, validation, readiness), oracle.core.approved_intent, oracle.core.trace, oracle.structural_intent (the
    proposal engine and the BuildingModel builder), oracle.application, tests.

Status:
    Core (added in schema 0.6.0).

Migration/Notes:
    New in schema 0.6.0 as the top-level `structural_candidates` and `structural_relationships` registries (empty in every migrated project). Schema
    0.7.0 (Phase 4B) added two further OPTIONAL fields to each record: `proposed_attributes` (what Oracle SUGGESTS -- a default preliminary size, a
    proposed slab classification, a proposed support condition or load -- kept apart from `attributes`, which is the engineer's own confirmed value and
    nothing else) and `ga_group` (which preliminary GA framing option a proposal belongs to, when it was generated as part of one). Neither changes the
    engineer-authority rules: `attributes` is still the only thing the BuildingModel builder ever reads. The role vocabulary is module data (ROLES) and
    can be extended without changing the model. This module knows nothing about drawings or CAD.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Optional

from .architecture import check_level_key
from .common import (
    ValidationError, check_confidence, check_id, check_keys, check_optional_text, check_text, check_timestamp, parse_enum, utc_now_iso,
)
from .elements import Section

ROLES = {
    "column": "a vertical member", "beam": "a horizontal member", "slab": "a floor or roof plate", "wall": "a wall that may carry load",
    "foundation": "a member transferring load to the ground", "stair": "a stair or landing", "ramp": "a ramp",
    "opening": "an opening through a floor or wall", "support": "a place where load is supported", "transfer": "a place where load changes path",
    "brace": "a bracing member", "non_structural": "an architectural element with no structural role", "unknown": "not yet decided",
}


def check_role(value: Any) -> str:
    if value not in ROLES:
        raise ValidationError(f"Unknown structural role {value!r}; use one of {sorted(ROLES)}.")
    return value


class CandidateKind(str, Enum):
    COLUMN_CANDIDATE = "column_candidate"
    BEAM_CANDIDATE = "beam_candidate"
    WALL_CANDIDATE = "wall_candidate"
    SLAB_PANEL_CANDIDATE = "slab_panel_candidate"
    STAIR_CANDIDATE = "stair_candidate"
    OPENING = "opening"
    GRID_REFERENCE = "grid_reference"
    SUPPORT_CANDIDATE = "support_candidate"
    TRANSFER_CANDIDATE = "transfer_candidate"
    FOUNDATION_CANDIDATE = "foundation_candidate"


class ElementCondition(str, Enum):
    EXISTING = "existing"
    RETAINED = "retained"
    NEW = "new"
    DEMOLISHED = "demolished"
    UNKNOWN = "unknown"


class ProposalStatus(str, Enum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    OVERRIDDEN = "overridden"      # replaced by the engineer's own modified version (kept, never rewritten)
    SUPERSEDED = "superseded"      # set aside because the engineer accepted a competing alternative


class RelationKind(str, Enum):
    SUPPORT = "support"            # `subject` is supported by `other`
    CONTINUITY = "continuity"      # `subject` continues into `other` (a column between levels, a beam across a support)
    TRANSFER = "transfer"          # `subject` ends where `other` (or nothing yet identified) carries it


EXACT, MEASURED, AGGREGATED = "exact", "measured", "aggregated"
_EVIDENCE_KINDS = ("observation", "view", "clarification")
ATTRIBUTE_KEYS = ("section", "thickness_mm", "material", "load_bearing", "designation", "load_transfer_case", "load_direction_deg", "live_load_kpa",
                 "dead_load_kpa", "support_condition")

# The nine two-way slab panel cases (BS8110-style edge-condition table), plus one-way and cantilever, plus "not yet classified".
# A slab panel's FOUR edges are each continuous (a support continues past it: another panel, a beam, or a column line) or
# discontinuous (a free edge: the building's outer wall, or an opening). The case names the pattern, not a design choice.
LOAD_TRANSFER_CASES = {
    "interior_panel": "all four edges continuous",
    "one_short_edge_discontinuous": "one short edge discontinuous, the rest continuous",
    "one_long_edge_discontinuous": "one long edge discontinuous, the rest continuous",
    "two_adjacent_edges_discontinuous": "one short and one adjacent long edge discontinuous, the rest continuous",
    "two_short_edges_discontinuous": "both short edges discontinuous, both long edges continuous",
    "two_long_edges_discontinuous": "both long edges discontinuous, both short edges continuous",
    "one_long_edge_continuous": "only one long edge continuous, the other three discontinuous",
    "one_short_edge_continuous": "only one short edge continuous, the other three discontinuous",
    "four_edges_discontinuous": "all four edges discontinuous",
    "one_way": "spans predominantly one way (span ratio 2:1 or more)",
    "cantilever": "projects unsupported beyond its last support",
    "unclassified": "not yet classified: too little evidence to say",
}
SUPPORT_CONDITIONS = ("pinned", "fixed", "unknown")
# Oracle may SUGGEST any of these (never commit them: see `proposed_attributes`); the engineer may COMMIT any of the same keys (see `attributes`).
# The vocabulary is one and the same -- what differs is the field (proposed vs committed) and who may write `attributes` (the engineer only).
PROPOSED_ATTRIBUTE_KEYS = ATTRIBUTE_KEYS


def check_load_transfer_case(value: Any) -> str:
    if value not in LOAD_TRANSFER_CASES:
        raise ValidationError(f"Unknown load-transfer case {value!r}; use one of {sorted(LOAD_TRANSFER_CASES)}.")
    return value


def check_support_condition(value: Any) -> str:
    if value not in SUPPORT_CONDITIONS:
        raise ValidationError(f"Unknown support condition {value!r}; use one of {SUPPORT_CONDITIONS}.")
    return value


@dataclass(frozen=True)
class EvidenceRef:
    """A typed reference to what a proposal rests on. `exactness` says how directly: EXACT (one source entity), AGGREGATED (many entities in one
    observation, traced only to a sample), or "engineer" for the engineer's own words (a clarification)."""

    kind: str
    ref: str
    exactness: str = EXACT

    def __post_init__(self):
        if self.kind not in _EVIDENCE_KINDS:
            raise ValidationError(f"Evidence kind must be one of {_EVIDENCE_KINDS}, got {self.kind!r}.")
        check_id(self.ref, "evidence reference")
        if self.exactness not in (EXACT, MEASURED, AGGREGATED, "engineer"):
            raise ValidationError(f"Evidence exactness must be exact, measured, aggregated or engineer, got {self.exactness!r}.")

    def to_dict(self) -> dict:
        return {"kind": self.kind, "ref": self.ref, "exactness": self.exactness}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EvidenceRef":
        check_keys(data, required={"kind", "ref"}, optional={"exactness"}, where="evidence reference")
        return cls(data["kind"], data["ref"], data.get("exactness", EXACT))


def _refs(items) -> tuple:
    return tuple(i if isinstance(i, EvidenceRef) else EvidenceRef.from_dict(i) for i in items)


def _points(points, what: str) -> tuple:
    out = []
    for p in points or ():
        if not isinstance(p, (list, tuple)) or len(p) != 2 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in p):
            raise ValidationError(f"{what} must be a list of (x, y) points, got {p!r}.")
        out.append((float(p[0]), float(p[1])))
    return tuple(out)


def check_attributes(attributes: Mapping) -> dict:
    """Engineer-supplied values only (a section, a thickness ...). Anything else is refused: intent carries no invented sizes."""
    clean = dict(attributes or {})
    for key, value in clean.items():
        if key not in ATTRIBUTE_KEYS:
            raise ValidationError(f"Unknown structural attribute {key!r}; use one of {ATTRIBUTE_KEYS}.")
        _check_attribute_value(key, value)
    return clean


def _check_attribute_value(key: str, value: Any) -> None:
    if key == "section":
        Section.from_dict(value)                                      # raises unless a real section
    elif key == "thickness_mm":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
            raise ValidationError("thickness_mm must be a positive number.")
    elif key == "load_bearing":
        if not isinstance(value, bool):
            raise ValidationError("load_bearing must be true or false.")
    elif key == "load_transfer_case":
        check_load_transfer_case(value)
    elif key == "support_condition":
        check_support_condition(value)
    elif key == "load_direction_deg":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not (0.0 <= value < 360.0):
            raise ValidationError("load_direction_deg must be a number from 0 (inclusive) to 360 (exclusive).")
    elif key in ("live_load_kpa", "dead_load_kpa"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise ValidationError(f"{key} must be a non-negative number.")
    else:
        check_text(value, key)


def check_proposed_attributes(attributes: Mapping) -> dict:
    """What ORACLE SUGGESTS as a preliminary value (a default section, a proposed slab classification, a proposed load): never
    a commitment. Allowed on any candidate, engineer or Oracle origin, but it never reaches the BuildingModel by itself --
    only `attributes`, which the engineer sets through Accept or Modify, does that (see oracle.structural_intent.builder)."""
    clean = dict(attributes or {})
    for key, value in clean.items():
        if key not in PROPOSED_ATTRIBUTE_KEYS:
            raise ValidationError(f"Unknown proposed structural attribute {key!r}; use one of {PROPOSED_ATTRIBUTE_KEYS}.")
        _check_attribute_value(key, value)
    return clean


@dataclass
class StructuralCandidate:
    id: str
    kind: CandidateKind
    source_id: str                                   # the drawing source this proposal is about: a candidate never floats between sources
    role: str = "unknown"
    condition: ElementCondition = ElementCondition.UNKNOWN
    reason: str = "No reason recorded."
    confidence: float = 0.5
    evidence: tuple = ()
    level_key: Optional[str] = None                  # the architectural level this was seen on (None: not established by the drawing)
    level_to_key: Optional[str] = None               # for a column, stair or wall: the level it reaches, when established
    level_id: Optional[str] = None                   # the BuildingModel level id, only once an engineer established the level
    geometry_mm: tuple = ()                          # points in millimetres in `frame`
    frame: str = "unavailable"                       # "building", "view" (not aligned yet) or "unavailable"
    grid: Optional[str] = None
    group_id: Optional[str] = None                   # candidates sharing a group are ALTERNATIVE readings of the same evidence
    ga_group: Optional[str] = None                    # candidates sharing a ga_group are ONE preliminary framing option ("GA-A", "GA-B", ...)
    required: bool = True                            # a required structural decision blocks structural readiness until decided
    origin: str = "oracle"                           # "oracle" (a proposal) or "engineer" (the engineer's own, from Modify or Ask Engineer)
    status: ProposalStatus = ProposalStatus.PROPOSED
    decision_id: Optional[str] = None
    modified_from: Optional[str] = None
    superseded_by: Optional[str] = None
    attributes: dict = field(default_factory=dict)   # engineer-supplied values only
    proposed_attributes: dict = field(default_factory=dict)  # ORACLE'S suggestion only (a default size, a preliminary slab/support reading); never authoritative
    clarification_ids: tuple = ()
    cross_source_decision_id: Optional[str] = None   # the engineer decision that allows evidence from another source
    realised_as: Optional[str] = None                # the BuildingModel element made from it (only ever from ACCEPTED intent)
    created_at: str = ""

    def __post_init__(self):
        check_id(self.id, "candidate id")
        self.kind = parse_enum(CandidateKind, self.kind, "candidate kind")
        check_id(self.source_id, "candidate source id")
        check_role(self.role)
        self.condition = parse_enum(ElementCondition, self.condition, "element condition")
        self.status = parse_enum(ProposalStatus, self.status, "proposal status")
        check_text(self.reason, "candidate reason")
        check_confidence(self.confidence, "candidate confidence")
        self.evidence = _refs(self.evidence)
        for key in (self.level_key, self.level_to_key):
            if key is not None:
                check_level_key(key)
        for value, what in ((self.level_id, "level id"), (self.group_id, "group id"), (self.decision_id, "decision id"), (self.modified_from, "modified_from"),
                            (self.superseded_by, "superseded_by"), (self.cross_source_decision_id, "cross_source_decision_id"), (self.realised_as, "realised_as")):
            if value is not None:
                check_id(value, what)
        self.geometry_mm = _points(self.geometry_mm, "candidate geometry")
        if self.frame not in ("building", "view", "unavailable"):
            raise ValidationError(f"Candidate {self.id}: frame must be building, view or unavailable.")
        check_optional_text(self.grid, "candidate grid")
        check_optional_text(self.ga_group, "candidate ga_group")
        if not isinstance(self.required, bool):
            raise ValidationError("required must be true or false.")
        if self.origin not in ("oracle", "engineer"):
            raise ValidationError(f"Candidate {self.id}: origin must be oracle or engineer.")
        self.attributes = check_attributes(self.attributes)
        if self.attributes and self.origin != "engineer":
            raise ValidationError(f"Candidate {self.id}: only the engineer supplies sizes and materials; an Oracle proposal carries none.")
        self.proposed_attributes = check_proposed_attributes(self.proposed_attributes)
        self.clarification_ids = tuple(check_id(c, "clarification id") for c in self.clarification_ids)
        if (self.status == ProposalStatus.PROPOSED) != (self.decision_id is None):
            raise ValidationError(f"Candidate {self.id}: a {self.status.value} proposal " + ("has no decision yet." if self.status == ProposalStatus.PROPOSED
                                                                                           else "needs the engineer decision that made it so."))
        if (self.status == ProposalStatus.SUPERSEDED) != (self.superseded_by is not None):
            raise ValidationError(f"Candidate {self.id}: superseded_by is set exactly when the status is superseded.")
        if self.realised_as is not None and self.status != ProposalStatus.ACCEPTED:
            raise ValidationError(f"Candidate {self.id}: only accepted intent can become a structural element.")
        self.created_at = check_timestamp(self.created_at or utc_now_iso(), "candidate created_at")

    @property
    def level_resolved(self) -> bool:
        return self.level_id is not None

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind.value, "source_id": self.source_id, "role": self.role, "condition": self.condition.value,
                "reason": self.reason, "confidence": self.confidence, "evidence": [e.to_dict() for e in self.evidence], "level_key": self.level_key,
                "level_to_key": self.level_to_key, "level_id": self.level_id, "geometry_mm": [list(p) for p in self.geometry_mm], "frame": self.frame,
                "grid": self.grid, "group_id": self.group_id, "ga_group": self.ga_group, "required": self.required, "origin": self.origin,
                "status": self.status.value, "decision_id": self.decision_id, "modified_from": self.modified_from, "superseded_by": self.superseded_by,
                "attributes": dict(self.attributes), "proposed_attributes": dict(self.proposed_attributes), "clarification_ids": list(self.clarification_ids),
                "cross_source_decision_id": self.cross_source_decision_id, "realised_as": self.realised_as, "created_at": self.created_at}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StructuralCandidate":
        optional = {"role", "condition", "reason", "confidence", "evidence", "level_key", "level_to_key", "level_id", "geometry_mm", "frame", "grid",
                    "group_id", "ga_group", "required", "origin", "status", "decision_id", "modified_from", "superseded_by", "attributes",
                    "proposed_attributes", "clarification_ids", "cross_source_decision_id", "realised_as", "created_at"}
        check_keys(data, required={"id", "kind", "source_id"}, optional=optional, where="structural candidate")
        args = {k: data[k] for k in optional if k in data}
        return cls(id=data["id"], kind=data["kind"], source_id=data["source_id"], **args)


@dataclass
class StructuralRelationship:
    """How two candidates relate, as INTENT: never assumed. `other` may be None (support or transfer not yet identified)."""

    id: str
    relation: RelationKind
    subject: str
    source_id: str
    other: Optional[str] = None
    subtype: Optional[str] = None                    # e.g. "possible_transfer"
    reason: str = "No reason recorded."
    confidence: float = 0.5
    evidence: tuple = ()
    required: bool = False
    status: ProposalStatus = ProposalStatus.PROPOSED
    decision_id: Optional[str] = None
    superseded_by: Optional[str] = None
    clarification_ids: tuple = ()
    created_at: str = ""
    ga_group: Optional[str] = None                    # relationships sharing a ga_group belong to ONE preliminary framing option

    def __post_init__(self):
        check_id(self.id, "relationship id")
        self.relation = parse_enum(RelationKind, self.relation, "relationship kind")
        check_id(self.subject, "relationship subject")
        check_id(self.source_id, "relationship source id")
        if self.other is not None:
            check_id(self.other, "relationship other")
            if self.other == self.subject:
                raise ValidationError(f"Relationship {self.id} relates a candidate to itself.")
        if self.subtype is not None:
            check_text(self.subtype, "relationship subtype")
        check_text(self.reason, "relationship reason")
        check_confidence(self.confidence, "relationship confidence")
        self.evidence = _refs(self.evidence)
        self.status = parse_enum(ProposalStatus, self.status, "proposal status")
        for value, what in ((self.decision_id, "decision id"), (self.superseded_by, "superseded_by")):
            if value is not None:
                check_id(value, what)
        self.clarification_ids = tuple(check_id(c, "clarification id") for c in self.clarification_ids)
        if (self.status == ProposalStatus.PROPOSED) != (self.decision_id is None):
            raise ValidationError(f"Relationship {self.id}: a {self.status.value} proposal " + ("has no decision yet." if self.status == ProposalStatus.PROPOSED
                                                                                              else "needs the engineer decision that made it so."))
        if not isinstance(self.required, bool):
            raise ValidationError("required must be true or false.")
        self.created_at = check_timestamp(self.created_at or utc_now_iso(), "relationship created_at")
        check_optional_text(self.ga_group, "relationship ga_group")

    def to_dict(self) -> dict:
        return {"id": self.id, "relation": self.relation.value, "subject": self.subject, "source_id": self.source_id, "other": self.other,
                "subtype": self.subtype, "reason": self.reason, "confidence": self.confidence, "evidence": [e.to_dict() for e in self.evidence],
                "required": self.required, "status": self.status.value, "decision_id": self.decision_id, "superseded_by": self.superseded_by,
                "clarification_ids": list(self.clarification_ids), "created_at": self.created_at, "ga_group": self.ga_group}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StructuralRelationship":
        optional = {"other", "subtype", "reason", "confidence", "evidence", "required", "status", "decision_id", "superseded_by", "clarification_ids",
                    "created_at", "ga_group"}
        check_keys(data, required={"id", "relation", "subject", "source_id"}, optional=optional, where="structural relationship")
        args = {k: data[k] for k in optional if k in data}
        return cls(id=data["id"], relation=data["relation"], subject=data["subject"], source_id=data["source_id"], **args)
