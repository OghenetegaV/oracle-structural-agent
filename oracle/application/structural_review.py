"""Oracle — Structural Review Models (application layer)

Purpose:
    Reads the structural-intent registries into what the Structural Intent screen shows: a short summary ("12 candidates: Columns 7, Beams 3 ..."), one row
    per thing to decide (competing readings of the same evidence are ONE row), and one card per row with progressive disclosure: WHAT ORACLE SEES, WHY
    (reason, confidence in words, the competing readings), the evidence in a line, and the engineer actions. It also produces the overlay for the
    reserved structural layer of the canvas, converting a candidate's millimetre geometry back into drawing coordinates so it sits on the linework, and
    keeps the three visual voices apart: architectural geometry, Oracle proposal (dashed amber) and engineer-approved intent (solid green).

Role in Oracle:
    Derived, read-only data. It decides nothing: whether something needs the engineer is read from the project's own statuses. Words never present a
    proposal as fact ("Possible column", "Oracle proposes"); an accepted item reads "Engineer approved".

Dependencies:
    oracle.core; oracle.application.guide (names, confidence words, cards); oracle.application.preview (Overlay).

Consumers:
    oracle.application.session, oracle.ui, tests.

Status:
    Application layer (Phase 4).

Migration/Notes:
    Internal ids appear only in the keys of rows and in Evidence & Details; the visible wording uses names, levels and plain descriptions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from oracle.core import CandidateKind, ElementCondition, OracleProject, ProposalStatus, ReviewStatus, Target
from oracle.core.structural import ROLES
from oracle.interpretation.naming import level_display_name

from . import guide
from .guide import ActionCard, Suggestion
from .preview import Overlay

WALLS_STRUCTURAL, WALLS_PARTITION = "Walls likely structural", "Walls likely partitions"     # walls are grouped by the reading Oracle finds more likely
GROUPS = (("Columns", (CandidateKind.COLUMN_CANDIDATE,)), ("Beams", (CandidateKind.BEAM_CANDIDATE,)), (WALLS_STRUCTURAL, ()), (WALLS_PARTITION, ()),
          ("Slab panels", (CandidateKind.SLAB_PANEL_CANDIDATE,)), ("Stairs", (CandidateKind.STAIR_CANDIDATE,)), ("Openings", (CandidateKind.OPENING,)),
          ("Other", (CandidateKind.GRID_REFERENCE, CandidateKind.SUPPORT_CANDIDATE, CandidateKind.TRANSFER_CANDIDATE, CandidateKind.FOUNDATION_CANDIDATE)))
_KIND_WORDS = {CandidateKind.COLUMN_CANDIDATE: "column", CandidateKind.BEAM_CANDIDATE: "beam", CandidateKind.WALL_CANDIDATE: "wall",
               CandidateKind.SLAB_PANEL_CANDIDATE: "slab panel", CandidateKind.STAIR_CANDIDATE: "stair", CandidateKind.OPENING: "opening",
               CandidateKind.GRID_REFERENCE: "grid reference", CandidateKind.SUPPORT_CANDIDATE: "support", CandidateKind.TRANSFER_CANDIDATE: "transfer",
               CandidateKind.FOUNDATION_CANDIDATE: "foundation"}
ROLE_LABEL = {**{k: k.replace("_", " ").capitalize() for k in ROLES}, "non_structural": "Architectural only (no structural role)"}
CONDITION_LABEL = {c.value: c.value.capitalize() for c in ElementCondition}
_STATUS_WORDS = {"proposed": "Needs review", "accepted": "Engineer approved", "rejected": "Rejected", "overridden": "Replaced by your version", "superseded": "Set aside"}
_RELATION_WORDS = {"support": "Support", "continuity": "Continuity", "transfer": "Transfer"}


@dataclass
class StructuralSummary:
    total: int                      # things to decide or decided (one per group of alternatives, plus relationships)
    open_required: int
    accepted: int
    counts: list                    # [(label, open count)] for the groups that have something
    transfers: int
    has_proposals: bool
    approved_views: int
    levels_established: bool
    buildable: int                  # accepted, active items that could become elements right now
    lines: list = field(default_factory=list)
    approved_observations: int = 0  # approved readings of the drawing's content: the only thing proposals can rest on


@dataclass
class StructuralRow:
    key: str                        # "sc:<id>" or "sr:<id>"
    group: str
    title: str
    detail: str
    state: str                      # needs_review | accepted | rejected
    required: bool

    @property
    def label(self) -> str:
        icon = {"needs_review": "⚠", "accepted": "✓", "rejected": "✕"}[self.state]
        return f"{icon}  {self.title}" + (f"  —  {self.detail}" if self.detail else "")


# ---------------------------------------------------------------- grouping of alternatives

def _primary(project: OracleProject, c):
    """The candidate a group is shown as: the accepted one, else the most likely one that is still open, else the first."""
    members = [c] + project.alternatives_of(c.id) if c.group_id else [c]
    for status in (ProposalStatus.ACCEPTED, ProposalStatus.PROPOSED, ProposalStatus.REJECTED):
        pool = [m for m in members if m.status == status]
        if pool:
            return max(pool, key=lambda m: (m.confidence, m.id))
    return members[0]


def _shown_candidates(project: OracleProject, source_id: str) -> list:
    seen, rows = set(), []
    for c in project.structural_candidates:
        if c.source_id != source_id or c.status in (ProposalStatus.OVERRIDDEN, ProposalStatus.SUPERSEDED) and c.group_id is None:
            continue
        head = _primary(project, c)
        if head.id in seen or head.status == ProposalStatus.OVERRIDDEN:
            continue
        seen.add(head.id)
        for m in ([head] + project.alternatives_of(head.id) if head.group_id else [head]):
            seen.add(m.id)
        rows.append(head)
    engineer_versions = [c for c in project.structural_candidates if c.source_id == source_id and c.origin == "engineer" and c.status == ProposalStatus.ACCEPTED
                         and c.id not in seen]
    return sorted(rows + engineer_versions, key=lambda c: c.id)


def _level_words(c) -> str:
    if not c.level_key:
        return "level not established"
    text = level_display_name(c.level_key)
    if c.level_to_key:
        text += f" to {level_display_name(c.level_to_key)}"
    return text + ("" if c.level_id else " (level not yet established)")


def _level_short(c) -> str:
    return "level not established" if not c.level_key else _level_words(c).replace(" (level not yet established)", "")


def _group_of(c) -> str:
    if c.kind == CandidateKind.WALL_CANDIDATE:
        return WALLS_PARTITION if c.role == "non_structural" else WALLS_STRUCTURAL
    return next((label for label, kinds in GROUPS if c.kind in kinds), "Other")


def _place(c) -> str:
    return f" {c.grid}" if c.grid else ""


def _title(project: OracleProject, c) -> str:
    kind = _KIND_WORDS[c.kind]
    if c.status == ProposalStatus.ACCEPTED:
        text = kind + (": architectural only" if c.role == "non_structural" else "")
        text = f"{c.condition.value.capitalize()} {text}" if c.condition != ElementCondition.UNKNOWN else text.capitalize()
        return text + _place(c)
    if c.group_id and project.alternatives_of(c.id):
        kinds = {a.kind for a in project.alternatives_of(c.id)} | {c.kind}
        if CandidateKind.COLUMN_CANDIDATE in kinds and CandidateKind.WALL_CANDIDATE in kinds:
            return "Column or wall" + (_place(c) or "?")
        if c.kind == CandidateKind.WALL_CANDIDATE:
            return "Wall" + (_place(c) or ": structural or architectural?")
        return f"Possible {kind}{_place(c) or ': which reading?'}"
    return f"Possible {kind}{_place(c)}"


def _size_line(c) -> str:
    """The drawn size of a wall or block, measured from the drawing (a drawn size, not a design size)."""
    if c.kind not in (CandidateKind.WALL_CANDIDATE, CandidateKind.COLUMN_CANDIDATE) or len(c.geometry_mm) != 4:
        return ""
    xs, ys = [p[0] for p in c.geometry_mm], [p[1] for p in c.geometry_mm]
    w, d = max(xs) - min(xs), max(ys) - min(ys)
    return f"Drawn as {min(w, d):.0f} mm by {max(w, d) / 1000.0:.1f} m" if max(w, d) >= 1000.0 else f"Drawn as {min(w, d):.0f} by {max(w, d):.0f} mm"


def _state(c) -> str:
    return {"accepted": "accepted", "proposed": "needs_review"}.get(c.status.value, "rejected")


def build_rows(project: OracleProject, source_id: str) -> list:
    rows = []
    for c in _shown_candidates(project, source_id):
        group = _group_of(c)
        rows.append(StructuralRow(f"sc:{c.id}", group, _title(project, c), _level_short(c), _state(c), c.required))
    for r in project.structural_relationships:
        if r.source_id != source_id or r.status == ProposalStatus.SUPERSEDED:
            continue
        if not r.required and r.status == ProposalStatus.PROPOSED:
            continue                                   # informational suggestions (continuity, support) live in Evidence & Details, not in the queue
        word = "Possible transfer" if r.subtype == "possible_transfer" else f"Possible {r.relation.value}"
        subject = project.get_candidate(r.subject)
        rows.append(StructuralRow(f"sr:{r.id}", "Transfers" if r.relation.value == "transfer" else "Relationships", word, _level_short(subject),
                                  _state(r), r.required))
    order = {label: i for i, (label, _k) in enumerate(GROUPS)}
    rows.sort(key=lambda r: (r.group == "Relationships", r.group != "Transfers", order.get(r.group, 50), r.key))
    return rows


def build_summary(project: OracleProject, source_id: str) -> StructuralSummary:
    rows = build_rows(project, source_id)
    arch = project.architecture_of(source_id)
    open_rows = [r for r in rows if r.state == "needs_review"]
    counts = []
    for label in [g[0] for g in GROUPS] + ["Transfers", "Relationships"]:
        n = sum(1 for r in open_rows if r.group == label)
        if n:
            counts.append((label, n))
    intent = project.approved_structural_intent(source_id)
    buildable = sum(1 for i in intent.items if i.active and i.level_resolved and i.role not in ("non_structural", "unknown") and not i.realised_as
                    and (i.role in ("opening", "stair") or i.attributes))
    decided = len(rows) - len(open_rows)
    lines = [f"{len(open_rows)} to decide" + (f": {', '.join(f'{l} {n}' for l, n in counts)}" if counts else "") + (f"  ({decided} decided)" if decided else "")]
    informational = sum(1 for r in project.structural_relationships if r.source_id == source_id and not r.required and r.status == ProposalStatus.PROPOSED)
    if informational:
        lines.append(f"{informational} informational suggestion{'s' if informational != 1 else ''} (continuity, support) in Evidence & Details")
    return StructuralSummary(len(rows), len(intent.open_decisions), sum(1 for r in rows if r.state == "accepted"), counts,
                             sum(1 for r in rows if r.group == "Transfers" and r.state == "needs_review"), bool(rows),
                             sum(1 for v in arch.views if v.review == ReviewStatus.ACCEPTED), intent.levels_established, buildable, lines,
                             len(project.approved_architecture(source_id).observations))


# ---------------------------------------------------------------- cards

def _evidence_line(c) -> str:
    exact = sum(1 for e in c.evidence if e.exactness == "exact")
    agg = sum(1 for e in c.evidence if e.exactness == "aggregated")
    measured = sum(1 for e in c.evidence if e.exactness == "measured")
    parts = []
    if measured:
        parts.append(f"{measured} approved measurement{'s' if measured != 1 else ''} taken from the drawing's own lines (each line can be traced)")
    if exact:
        parts.append(f"{exact} approved observation{'s' if exact != 1 else ''} traced to one drawing entity each")
    if agg:
        parts.append(f"{agg} approved observation{'s' if agg != 1 else ''} of aggregated linework (traced to a sample only)")
    if any(e.kind == "clarification" for e in c.evidence):
        parts.append("your own recorded words")
    return "; ".join(parts) or "no evidence recorded"


def _notes(project: OracleProject, holder) -> list:
    out = []
    for cid in holder.clarification_ids:
        c = project.get_clarification(cid)
        out.append((c.author, guide.when(c.created_at), c.statement + (f"\n{c.notes}" if c.notes else ""), "Kept as guidance; it does not change the proposal."))
    return out


def build_card(project: OracleProject, source_id: str, key: str) -> ActionCard:
    if key == "structural:summary" or not key:
        return summary_card(project, source_id)
    if key.startswith("grp:s:"):
        return group_card(project, source_id, key[6:])
    if key.startswith("sr:"):
        return _relationship_card(project, key[3:])
    return _candidate_card(project, key[3:])


def summary_card(project: OracleProject, source_id: str) -> ActionCard:
    s = build_summary(project, source_id)
    if not s.has_proposals:
        body = ("Oracle can propose what the approved drawing may mean structurally: possible columns, beams, walls, slab panels, stairs and where load may "
                "change path. These are proposals; nothing becomes structure until you accept it.")
        if not s.approved_views:
            body += " Approve at least one view first: structural intent is proposed only from approved architecture."
        if s.approved_views and not s.approved_observations:
            body += (" None of the drawing's observations (walls, openings, stairs, grid...) have been approved yet, so Oracle has nothing to propose from. "
                     "Approve them first: Evidence & Details, Observations tab, Approve all shown. Then come back here.")
        return ActionCard("structural:summary", "structural_start", "Structural intent", body,
                          actions=["generate_structural"] if s.approved_views and s.approved_observations else [])
    facts = list(s.lines)
    facts.append(f"{s.accepted} approved by you" + (f"; {s.open_required} required decision{'s' if s.open_required != 1 else ''} still open" if s.open_required else "; no required decision is open"))
    if not s.levels_established:
        facts.append("Building levels have not been established yet, so nothing can become a model element.")
    actions = ["build_model"] if s.buildable else []
    body = "Review each proposal: accept it, reject it, modify it, or tell Oracle in your own words."
    if s.buildable:
        body += f" {s.buildable} approved item{'s' if s.buildable != 1 else ''} can be created in the building model."
    return ActionCard("structural:summary", "structural_summary", "Structural intent", body, facts, actions=actions)


def group_rows(project: OracleProject, source_id: str, label: str) -> list:
    """The rows of one group still waiting for the engineer (their leading reading is what a bulk decision would accept)."""
    return [r for r in build_rows(project, source_id) if r.group == label and r.state == "needs_review" and r.key.startswith("sc:")]


_GROUP_WORDS = {
    WALLS_STRUCTURAL: "Oracle finds a structural reading more likely for these walls: they are thick, on a grid line, on the outer edge, stacked with a wall above or "
                      "below, or around a stair, lift or shaft. None of that is proof.",
    WALLS_PARTITION: "Nothing points to these walls carrying load, so Oracle reads them as architectural partitions. They do not block readiness.",
}


def group_card(project: OracleProject, source_id: str, label: str) -> ActionCard:
    rows = group_rows(project, source_id, label)
    body = _GROUP_WORDS.get(label, f"{label}.")
    if rows:
        body += (f" {len(rows)} still need a decision. You can accept Oracle's leading reading for all of them at once (each is recorded as your decision, "
                 "and you can still change any of them), or open the group and decide one by one.")
    else:
        body += " Every one has been decided."
    return ActionCard(f"grp:s:{label}", "structural_group", label, body, [f"{len(rows)} waiting"] if rows else [], actions=["group_accept"] if rows else [],
                      candidate_id=label)


def _candidate_card(project: OracleProject, candidate_id: str) -> ActionCard:
    c = project.get_candidate(candidate_id)
    alternatives = project.alternatives_of(candidate_id) if c.group_id else []
    seen = [c] + alternatives
    what = f"Possible {_KIND_WORDS[c.kind]}" if c.status == ProposalStatus.PROPOSED else _title(project, c)
    sections = [("What Oracle sees", [what + (f" {c.grid}" if c.grid else "") + ".", _size_line(c), f"Level: {_level_words(c)}", f"Condition: {c.condition.value.capitalize()}",
                                      "Section and size: unknown" if c.kind in (CandidateKind.COLUMN_CANDIDATE, CandidateKind.BEAM_CANDIDATE) else ""]),
                ("Why", [c.reason, f"Confidence: {guide.confidence_words(c.confidence)}"]),
                ("Evidence", [_evidence_line(c)])]
    sections = [(h, [l for l in lines if l]) for h, lines in sections]
    suggestions = []
    if c.status == ProposalStatus.PROPOSED:
        suggestions = [Suggestion(a.id, ROLE_LABEL.get(a.role, a.role), guide.confidence_words(a.confidence), "", False)
                       for a in sorted(alternatives, key=lambda a: -a.confidence) if a.status == ProposalStatus.PROPOSED]
    card = ActionCard(f"sc:{c.id}", "candidate", _title(project, c), "", suggestions=suggestions,
                      engineer_notes=_notes(project, c), candidate_id=c.id, ask_target=c.id, sections=sections)
    if c.status == ProposalStatus.PROPOSED:
        card.actions = ["accept_candidate", "modify_candidate", "reject_candidate", "ask_engineer", "review_evidence"] + (["choose_alternative"] if suggestions else [])
    else:
        others = [a for a in seen if a.id != c.id and a.status == ProposalStatus.SUPERSEDED]
        card.engineer_status = f"{_STATUS_WORDS[c.status.value]}" + (f" (you decided: {ROLE_LABEL.get(c.role, c.role).lower()})" if c.status == ProposalStatus.ACCEPTED else "")
        if c.origin == "engineer" and c.modified_from:
            card.facts.append("This is your own version; Oracle's original proposal is kept in the history.")
        for a in others:
            card.facts.append(f"Set aside: {ROLE_LABEL.get(a.role, a.role).lower()}.")
        if c.realised_as:
            card.facts.append("Created in the building model.")
        card.actions = ["ask_engineer", "review_evidence"]
    return card


def _relationship_card(project: OracleProject, relationship_id: str) -> ActionCard:
    r = project.get_relationship(relationship_id)
    subject = project.get_candidate(r.subject)
    other = project.get_candidate(r.other) if r.other else None
    what = "Possible transfer" if r.subtype == "possible_transfer" else f"Possible {r.relation.value}"
    lines = [f"A {_KIND_WORDS[subject.kind]} on {_level_words(subject)}" + (f" and a {_KIND_WORDS[other.kind]}" if other else "") + "."]
    if r.subtype == "possible_transfer":
        lines.append("Oracle does not call this a transfer: it might be a transfer, a modelling error, a drawing ambiguity or an intentional offset. You decide.")
    sections = [("What Oracle sees", lines), ("Why", [r.reason, f"Confidence: {guide.confidence_words(r.confidence)}"]), ("Evidence", [_evidence_line(subject)])]
    card = ActionCard(f"sr:{r.id}", "relationship", what, "", sections=sections, engineer_notes=_notes(project, r), candidate_id=r.id, ask_target=r.id)
    if r.status == ProposalStatus.PROPOSED:
        card.actions = ["accept_relationship", "reject_relationship", "ask_engineer", "review_evidence"]
    else:
        card.engineer_status = _STATUS_WORDS[r.status.value]
        card.actions = ["ask_engineer", "review_evidence"]
    return card


# ---------------------------------------------------------------- overlay on the reserved structural layer

def _to_source(arch, view, points_mm, frame: str) -> list:
    factor = arch.drawing.units.factor_to_mm
    frame_id = (view.alignment_frame_id if frame == "building" else None) or view.frame_id
    if frame_id is None:
        return []
    return [arch.to_source(frame_id, (x / factor, y / factor)) for x, y in points_mm]


def build_overlay(project: OracleProject, source_id: str, selected: Optional[str] = None) -> Overlay:
    arch = project.architecture_of(source_id)
    overlay = Overlay()
    boxes = []
    for c in project.structural_candidates:
        if c.source_id != source_id or c.status in (ProposalStatus.REJECTED, ProposalStatus.OVERRIDDEN, ProposalStatus.SUPERSEDED) or not c.geometry_mm:
            continue
        ref = next((e for e in c.evidence if e.kind == "observation"), None)
        if ref is None or not arch.has(ref.ref):
            continue
        view = arch.get(arch.get(ref.ref).view_id)
        pts = _to_source(arch, view, c.geometry_mm, c.frame)
        if not pts:
            continue
        if c.kind == CandidateKind.WALL_CANDIDATE and c.role == "non_structural" and not (selected and f"sc:{c.id}" == selected):
            continue                                       # the "architectural only" reading is not drawn as if it were structure, unless it is the one selected
        style = "intent_accepted" if c.status == ProposalStatus.ACCEPTED else "proposal"
        if selected and f"sc:{c.id}" == selected:
            style = "selected"
        if c.condition == ElementCondition.DEMOLISHED:
            style = "view_rejected"
        line = pts + ([pts[0]] if len(pts) > 2 else [])
        overlay.polylines.append((line, style))
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        boxes.append((min(xs), min(ys), max(xs), max(ys)))
        if selected and f"sc:{c.id}" == selected:
            overlay.focus = boxes[-1]
    return overlay
