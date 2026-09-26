"""Oracle — Structural Intent Operations (engineer authority over proposals)

Purpose:
    Everything that changes the state of structural proposals, and the validation that makes forgery visible. add_proposals() registers what Oracle
    PROPOSES (always PROPOSED, always with typed evidence, always with a provenance record of the proposal). decide_candidate() and
    decide_relationship() are the ONLY ways a proposal leaves PROPOSED, and each needs an accepted ENGINEER decision about that very proposal:
    accepting requires that its evidence was itself approved by the engineer (an unapproved reading supports nothing), creates typed evidence links to the
    architectural observations, and SUPERSEDES the competing alternatives (kept, never deleted); rejecting sets it aside with everything it depended on;
    modifying keeps Oracle's proposal as OVERRIDDEN and records the engineer's own version beside it. check_all() re-verifies every structural record
    on load, so a forged acceptance, a fake reference, an Oracle-signed decision or cross-source evidence without a decision cannot be loaded.

Role in Oracle:
    Phase 4 lifecycle. Oracle never approves its own proposal; neither does an AI assistant. Free text from the engineer is kept verbatim as a
    clarification (oracle.core.clarifications) and never turned into a classification here.

Dependencies:
    oracle.core.structural, decisions, evidence, architecture, clarifications, provenance. It works on an OracleProject instance and does not import it.

Consumers:
    oracle.core.project (thin wrappers, validate, readiness), tests.

Status:
    Core (added in schema 0.6.0).

Migration/Notes:
    No structural record exists before 0.6.0, so nothing is migrated into a structural conclusion.
"""

from __future__ import annotations

from typing import Optional

from . import clarifications as _clarifications
from .architecture import ArchitecturalObservation, DrawingView, ReviewStatus
from .common import Target, TargetScope, ValidationError
from .decisions import DecisionSource, DecisionStatus, EngineeringDecision
from .evidence import EvidenceRelation
from .issues import IssueStatus
from .provenance import ProvenanceRecord, SourceReference
from .structural import (
    EXACT, MEASURED, EvidenceRef, ElementCondition, ProposalStatus, StructuralCandidate, StructuralRelationship, check_attributes, check_role,
)

_BACKING = (DecisionStatus.ACCEPTED, DecisionStatus.SUPERSEDED)


def next_candidate_id(project) -> str:
    highest = max((int(c.id[3:]) for c in project.structural_candidates if c.id.startswith("SC-") and c.id[3:].isdigit()), default=0)
    return f"SC-{highest + 1:04d}"


def next_relationship_id(project) -> str:
    highest = max((int(r.id[3:]) for r in project.structural_relationships if r.id.startswith("SR-") and r.id[3:].isdigit()), default=0)
    return f"SR-{highest + 1:04d}"


# ---------------------------------------------------------------- proposals

def add_proposals(project, candidates: list, relationships: list) -> None:
    """Register Oracle's proposals. Only PROPOSED, Oracle-origin records are accepted here: nothing arrives already decided."""
    seen = {c.id for c in project.structural_candidates}
    for c in candidates:
        if c.status != ProposalStatus.PROPOSED or c.origin != "oracle":
            raise ValidationError(f"{c.id}: Oracle can only PROPOSE; a decided or engineer-origin candidate is not added this way.")
        if c.id in seen:
            raise ValidationError(f"Duplicate candidate id {c.id!r}.")
        seen.add(c.id)
        _check_evidence(project, c.id, c.evidence, c.source_id, c.cross_source_decision_id)
        if not c.evidence:
            raise ValidationError(f"{c.id}: a proposal without evidence is not a proposal.")
    rel_ids = {r.id for r in project.structural_relationships}
    for r in relationships:
        if r.status != ProposalStatus.PROPOSED:
            raise ValidationError(f"{r.id}: Oracle can only PROPOSE a relationship.")
        if r.id in rel_ids:
            raise ValidationError(f"Duplicate relationship id {r.id!r}.")
        rel_ids.add(r.id)
        for cid in (r.subject, r.other):
            if cid is not None and cid not in seen:
                raise ValidationError(f"Relationship {r.id} names unknown candidate {cid!r}.")
    for c in candidates:
        project._structural_candidates[c.id] = c
        _proposal_provenance(project, Target.structural(c.id), c.confidence, c.reason)
    for r in relationships:
        project._structural_relationships[r.id] = r
        _proposal_provenance(project, Target.structural(r.id), r.confidence, r.reason)
    project.touch()


def _proposal_provenance(project, target: Target, confidence: float, reason: str) -> None:
    project.add_provenance(ProvenanceRecord(project.next_provenance_id(), target, SourceReference(context="structural intent proposal"),
                                            "structural_intent_proposal", "oracle.structural_intent", None, confidence, "", reason))


# ---------------------------------------------------------------- evidence rules

def _check_evidence(project, what: str, evidence: tuple, source_id: str, cross_decision_id: Optional[str]) -> None:
    project.architecture_of(source_id)
    for ref in evidence:
        if ref.kind == "clarification":
            if ref.ref not in project._clarifications:
                raise ValidationError(f"{what} cites unknown clarification {ref.ref!r}.")
            continue
        arch = project._arch_holding(ref.ref)
        if arch is None:
            raise ValidationError(f"{what} cites unknown architectural evidence {ref.ref!r}.")
        obj = arch.get(ref.ref)
        if ref.kind == "observation" and not isinstance(obj, ArchitecturalObservation):
            raise ValidationError(f"{what}: {ref.ref} is not an observation.")
        if ref.kind == "view" and not isinstance(obj, DrawingView):
            raise ValidationError(f"{what}: {ref.ref} is not a view.")
        if arch.drawing.id != source_id:
            if cross_decision_id is None:
                raise ValidationError(f"{what} is about source {source_id} but cites {ref.ref} from source {arch.drawing.id}: evidence never crosses "
                                      "sources without an engineer decision.")
            project._require_engineer_decision(cross_decision_id, f"{what}'s use of evidence from another source")
        if ref.exactness == EXACT and isinstance(obj, ArchitecturalObservation) and not (obj.count == 1 and len(obj.entity_ids) == 1):
            raise ValidationError(f"{what} claims EXACT evidence from {ref.ref}, which aggregates {obj.count} entities: it can only be traced to a sample.")
        if ref.exactness == MEASURED and isinstance(obj, ArchitecturalObservation) and not (obj.count == len(obj.entity_ids) and obj.count >= 1):
            raise ValidationError(f"{what} claims MEASURED evidence from {ref.ref}, whose source entities are not all listed: it is aggregated.")


def _require_approved_evidence(project, c) -> None:
    for ref in c.evidence:
        if ref.kind == "clarification":
            continue
        arch = project._arch_holding(ref.ref)
        obj = arch.get(ref.ref)
        if obj.review != ReviewStatus.ACCEPTED:
            raise ValidationError(f"{ref.ref} has not been approved by an engineer (it is {obj.review.value}); an unapproved reading cannot support structural intent.")
        if isinstance(obj, ArchitecturalObservation) and arch.get(obj.view_id).review != ReviewStatus.ACCEPTED:
            raise ValidationError(f"{ref.ref} belongs to {obj.view_id}, which has not been approved.")


def _link_evidence(project, subject: Target, evidence: tuple, decision_id: str) -> None:
    for ref in evidence:
        if ref.kind == "clarification":
            continue
        target = Target.architectural(ref.ref)
        if any(l.evidence == target and l.relation == EvidenceRelation.DERIVED_FROM for l in project.links_for(subject)):
            continue
        project.link_evidence(subject, target, EvidenceRelation.DERIVED_FROM, decision_id, note="structural intent rests on this approved observation")


def _decision_for(project, decision: EngineeringDecision, target: Target) -> None:
    project._engineer_review_decision(decision)          # accepted, from the engineer (never Oracle or an AI), not a field change, new id
    if decision.target != target:
        raise ValidationError(f"The decision must be about {target.id}, not {decision.target.id}.")


# ---------------------------------------------------------------- candidates

def decide_candidate(project, candidate_id: str, decision: EngineeringDecision, outcome: str, *, role: Optional[str] = None,
                     condition=None, attributes: Optional[dict] = None, reason: Optional[str] = None) -> StructuralCandidate:
    """The engineer accepts, rejects or modifies one proposal. Returns the candidate that now stands (the new engineer version for a modification)."""
    c = project.get_candidate(candidate_id)
    if outcome not in ("accept", "reject", "modify"):
        raise ValidationError("outcome must be accept, reject or modify.")
    if c.origin != "oracle" or c.status != ProposalStatus.PROPOSED:
        raise ValidationError(f"{candidate_id} is {c.status.value}; only an Oracle proposal that is still PROPOSED can be decided.")
    _decision_for(project, decision, Target.structural(candidate_id))
    condition = ElementCondition(condition) if condition else None
    if role is not None:
        check_role(role)
    if attributes:
        check_attributes(attributes)
    if outcome != "reject":
        _require_approved_evidence(project, c)
    if outcome == "accept" and (role is not None or attributes):
        raise ValidationError("Accepting takes the proposal as it is (the condition may be stated); to change its role or add values use Modify.")
    if outcome == "modify" and role is None and condition is None and not attributes:
        raise ValidationError("A modification must change something: the role, the condition or a value.")
    project._store_decision(decision)
    if outcome == "reject":
        c.status, c.decision_id = ProposalStatus.REJECTED, decision.id
        result = c
        _cascade(project, candidate_id, decision.id)
    elif outcome == "accept":
        c.status, c.decision_id = ProposalStatus.ACCEPTED, decision.id
        if condition is not None:
            c.condition = condition
        result = c
        _link_evidence(project, Target.structural(c.id), c.evidence, decision.id)
        _supersede_alternatives(project, c, c.id, decision.id)
    else:
        new = StructuralCandidate(
            id=next_candidate_id(project), kind=c.kind, source_id=c.source_id, role=role or c.role, condition=condition or c.condition,
            reason=f"The engineer's modification of {c.id}" + (f": {reason}" if reason else "."), confidence=1.0, evidence=c.evidence,
            level_key=c.level_key, level_to_key=c.level_to_key, level_id=c.level_id, geometry_mm=c.geometry_mm, frame=c.frame, grid=c.grid,
            group_id=c.group_id, ga_group=c.ga_group, required=c.required, origin="engineer", status=ProposalStatus.ACCEPTED, decision_id=decision.id,
            modified_from=c.id, superseded_by=None, attributes=attributes or {}, clarification_ids=(), cross_source_decision_id=c.cross_source_decision_id)
        c.status, c.decision_id = ProposalStatus.OVERRIDDEN, decision.id        # Oracle's proposal is kept exactly as it was
        project._structural_candidates[new.id] = new
        _link_evidence(project, Target.structural(new.id), new.evidence, decision.id)
        _supersede_alternatives(project, new, new.id, decision.id, exclude=c.id)
        _cascade(project, c.id, decision.id, moved_to=new.id)
        result = new
    project.touch()
    return result


def _supersede_alternatives(project, chosen, chosen_id: str, decision_id: str, exclude: Optional[str] = None) -> None:
    if chosen.group_id is None:
        return
    for other in project.structural_candidates:
        if other.id not in (chosen_id, exclude) and other.group_id == chosen.group_id and other.status == ProposalStatus.PROPOSED:
            other.status, other.decision_id, other.superseded_by = ProposalStatus.SUPERSEDED, decision_id, chosen_id
            _cascade(project, other.id, decision_id)


def _cascade(project, candidate_id: str, decision_id: str, moved_to: Optional[str] = None) -> None:
    """Proposed relationships that depend on a candidate that will not stand are set aside with it (kept, marked superseded)."""
    for r in project.structural_relationships:
        if r.status == ProposalStatus.PROPOSED and candidate_id in (r.subject, r.other):
            r.status, r.decision_id, r.superseded_by = ProposalStatus.SUPERSEDED, decision_id, moved_to


def add_engineer_candidate(project, decision: EngineeringDecision, kind, role: str, statement: str, source_id: str, *, level_key: Optional[str] = None,
                           condition=ElementCondition.UNKNOWN, geometry_mm: tuple = (), attributes: Optional[dict] = None,
                           notes: Optional[str] = None) -> StructuralCandidate:
    """The engineer states something Oracle did not propose ("a transfer beam here that is not drawn"). It rests on the engineer's own words, kept
    verbatim as a clarification, and is accepted under the engineer's decision (about the source drawing it concerns)."""
    project.architecture_of(source_id)
    check_role(role)
    _decision_for(project, decision, Target.architectural(source_id))
    clarification = _clarifications.record(project, decision, Target.architectural(source_id), statement, notes)
    c = StructuralCandidate(
        id=next_candidate_id(project), kind=kind, source_id=source_id, role=role, condition=ElementCondition(condition), reason=statement.strip(),
        confidence=1.0, evidence=(EvidenceRef("clarification", clarification.id, "engineer"),), level_key=level_key, geometry_mm=geometry_mm,
        frame="unavailable", required=False, origin="engineer", status=ProposalStatus.ACCEPTED, decision_id=decision.id, attributes=attributes or {},
        clarification_ids=(clarification.id,))
    project._structural_candidates[c.id] = c
    project.touch()
    return c


# ---------------------------------------------------------------- relationships

def decide_relationship(project, relationship_id: str, decision: EngineeringDecision, outcome: str) -> StructuralRelationship:
    r = project.get_relationship(relationship_id)
    if outcome not in ("accept", "reject"):
        raise ValidationError("outcome must be accept or reject.")
    if r.status != ProposalStatus.PROPOSED:
        raise ValidationError(f"{relationship_id} is {r.status.value}; only a PROPOSED relationship can be decided.")
    _decision_for(project, decision, Target.structural(relationship_id))
    if outcome == "accept":
        for cid in (r.subject, r.other):
            if cid is not None and project.get_candidate(cid).status != ProposalStatus.ACCEPTED:
                raise ValidationError(f"{relationship_id} cannot be accepted while {cid} has not been accepted by an engineer.")
    project._store_decision(decision)
    r.status, r.decision_id = (ProposalStatus.ACCEPTED if outcome == "accept" else ProposalStatus.REJECTED), decision.id
    for issue in list(project.issues):                                    # the question this raised is answered by the engineer's decision
        if issue.target == Target.structural(relationship_id) and issue.status == IssueStatus.OPEN:
            project.accept_issue(issue.id, f"The engineer {outcome}ed {relationship_id}.", decision.id)
    project.touch()
    return r


# ---------------------------------------------------------------- engineer's own words about a proposal

def record_input(project, target_id: str, decision: EngineeringDecision, statement: str, notes: Optional[str] = None):
    """Ask Engineer on a proposal: the words are kept verbatim (author, time, target, decision) and attached to it. The proposal stays as it is."""
    holder = project._structural_candidates.get(target_id) or project._structural_relationships.get(target_id)
    if holder is None:
        raise ValidationError(f"Unknown structural proposal {target_id!r}.")
    clarification = _clarifications.record(project, decision, Target.structural(target_id), statement, notes)
    holder.clarification_ids = tuple(holder.clarification_ids) + (clarification.id,)
    return clarification


def realise(project, candidate_id: str, element_id: str) -> None:
    """Note that an ACCEPTED candidate became a BuildingModel element, and give the element the same typed evidence as the intent it came from."""
    c = project.get_candidate(candidate_id)
    if c.status != ProposalStatus.ACCEPTED:
        raise ValidationError(f"{candidate_id} is {c.status.value}: only accepted structural intent can become a structural element.")
    if project.building is None:
        raise ValidationError("There is no building model.")
    project.building.get_element(element_id)                              # raises if there is no such element
    c.realised_as = element_id
    _link_evidence(project, Target.element(element_id), c.evidence, c.decision_id)
    project.touch()


# ---------------------------------------------------------------- verification (also run on load)

def _decision_ok(project, holder_id: str, decision_id: str, allowed_targets: set, what: str) -> None:
    d = project._decisions.get(decision_id)
    if d is None or d.source != DecisionSource.ENGINEER or d.status not in _BACKING:
        raise ValidationError(f"{what}: {decision_id!r} is not a recorded engineer decision: only an engineer approves structural intent.")
    if d.target not in allowed_targets:
        raise ValidationError(f"{what}: decision {decision_id} is about {d.target.id}, not about this proposal.")


def check_all(project) -> None:
    cands = project._structural_candidates
    for c in cands.values():
        what = f"Structural candidate {c.id}"
        project.architecture_of(c.source_id)
        _check_evidence(project, what, c.evidence, c.source_id, c.cross_source_decision_id)
        if c.status != ProposalStatus.PROPOSED and not c.evidence:
            raise ValidationError(f"{what} was decided without evidence.")
        if c.status == ProposalStatus.PROPOSED and c.origin == "oracle" and not c.evidence:
            raise ValidationError(f"{what} has no evidence.")
        if c.level_id is not None and (project.building is None or c.level_id not in {l.id for l in project.building.levels}):
            raise ValidationError(f"{what} names level {c.level_id!r}, which no engineer established.")
        for cid in c.clarification_ids:
            if cid not in project._clarifications:
                raise ValidationError(f"{what} cites unknown clarification {cid!r}.")
        if c.status != ProposalStatus.PROPOSED:
            allowed = {Target.structural(c.id)}
            if c.modified_from:
                allowed.add(Target.structural(c.modified_from))
            if c.superseded_by:
                allowed.add(Target.structural(c.superseded_by))
                winner = cands.get(c.superseded_by)
                if winner is not None and winner.modified_from:              # the engineer decided about the proposal that this version replaced
                    allowed.add(Target.structural(winner.modified_from))
            if c.origin == "engineer" and not c.modified_from:
                allowed.add(Target.architectural(c.source_id))
            _decision_ok(project, c.id, c.decision_id, allowed, what)
        if c.origin == "engineer" and not c.modified_from and not any(e.kind == "clarification" for e in c.evidence):
            raise ValidationError(f"{what} is the engineer's own but rests on no recorded engineer input.")
        if c.status == ProposalStatus.ACCEPTED:
            for ref in c.evidence:
                if ref.kind != "clarification" and not any(l.evidence == Target.architectural(ref.ref) for l in project.links_for(Target.structural(c.id))):
                    raise ValidationError(f"{what} is accepted but has no evidence link to {ref.ref}.")
        if c.modified_from is not None and (c.modified_from not in cands or cands[c.modified_from].status != ProposalStatus.OVERRIDDEN):
            raise ValidationError(f"{what} modifies {c.modified_from!r}, which is not an overridden proposal.")
        if c.status == ProposalStatus.OVERRIDDEN and not any(o.modified_from == c.id and o.status == ProposalStatus.ACCEPTED for o in cands.values()):
            raise ValidationError(f"{what} is overridden but no engineer version replaces it.")
        if c.status == ProposalStatus.SUPERSEDED:
            winner = cands.get(c.superseded_by)
            if winner is None or winner.status != ProposalStatus.ACCEPTED or winner.group_id != c.group_id or c.group_id is None:
                raise ValidationError(f"{what} is superseded by {c.superseded_by!r}, which is not an accepted alternative of the same evidence.")
        if c.realised_as is not None and (project.building is None or c.realised_as not in {e.id for e in project.building.elements}):
            raise ValidationError(f"{what} says it became element {c.realised_as!r}, which does not exist.")
    accepted_per_group: dict = {}
    for c in cands.values():
        if c.group_id and c.status == ProposalStatus.ACCEPTED and c.origin == "oracle":
            accepted_per_group[c.group_id] = accepted_per_group.get(c.group_id, 0) + 1
    if any(n > 1 for n in accepted_per_group.values()):
        raise ValidationError("Two competing alternatives of the same evidence are both accepted.")
    for r in project._structural_relationships.values():
        what = f"Structural relationship {r.id}"
        project.architecture_of(r.source_id)
        for cid in (r.subject, r.other):
            if cid is not None:
                if cid not in cands:
                    raise ValidationError(f"{what} names unknown candidate {cid!r}.")
                if cands[cid].source_id != r.source_id:
                    raise ValidationError(f"{what} joins candidates of different sources.")
        _check_evidence(project, what, r.evidence, r.source_id, None)
        if r.status != ProposalStatus.PROPOSED:
            allowed = {Target.structural(r.id), Target.structural(r.subject)} | ({Target.structural(r.other)} if r.other else set())
            if r.status == ProposalStatus.SUPERSEDED:
                allowed |= {Target.structural(c.id) for c in cands.values()}
            _decision_ok(project, r.id, r.decision_id, allowed, what)
        if r.status == ProposalStatus.ACCEPTED:
            for cid in (r.subject, r.other):
                if cid is not None and cands[cid].status != ProposalStatus.ACCEPTED:
                    raise ValidationError(f"{what} is accepted but {cid} is not.")
        for cid in r.clarification_ids:
            if cid not in project._clarifications:
                raise ValidationError(f"{what} cites unknown clarification {cid!r}.")


def open_required(project) -> list:
    """(id, message) for every REQUIRED proposal nobody has decided: what stands between the project and structural readiness."""
    out, groups = [], set()
    for c in project.structural_candidates:
        if c.required and c.origin == "oracle" and c.status == ProposalStatus.PROPOSED:
            if c.group_id is not None:                       # competing readings of one thing are ONE decision, not one each
                if c.group_id in groups:
                    continue
                groups.add(c.group_id)
            out.append((c.id, f"{c.id} ({c.kind.value.replace('_', ' ')}) has not been reviewed by an engineer."))
    for r in project.structural_relationships:
        if r.required and r.status == ProposalStatus.PROPOSED:
            out.append((r.id, f"{r.id} ({r.relation.value}{' - ' + r.subtype.replace('_', ' ') if r.subtype else ''}) has not been decided by an engineer."))
    return out
