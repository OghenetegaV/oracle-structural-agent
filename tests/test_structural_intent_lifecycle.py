"""Tests for structural intent end to end: proposals, engineer authority, evidence, projection, BuildingModel (tests/test_structural_intent_lifecycle.py)

Protects:
    The whole Phase 4 chain on interpreted synthetic drawings: architectural drawing -> approved architecture -> structural CANDIDATES (proposals) ->
    engineer decisions -> approved structural intent -> BuildingModel. Oracle proposes and can never approve, an AI cannot either; every accepted
    proposal rests on an engineer decision and on typed evidence that reaches the original source (exact evidence to one entity, aggregated evidence to a
    sample, and never a false claim of exactness); competing readings coexist and accepting one sets the rest aside without deleting anything;
    free-form engineer input is kept verbatim and never turned into a classification; support, continuity and possible transfer are explicit
    proposals the engineer must decide; a forged file (an accepted candidate without a decision, evidence that does not exist, an Oracle-signed decision,
    another source's evidence, an unlinked acceptance) cannot be loaded; the approved projection is read-only, CAD-free and per source; and only
    approved, level-established intent with engineer-supplied values can become an element, with its evidence kept.

Test type:
    Integration (tier "integration"): synthetic DXFs through the real pipeline and the application layer; one fresh-process check.

Dependencies:
    oracle.application, oracle.core, oracle.structural_intent, tests.drawing_factory.
"""

import copy
import dataclasses
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from oracle.application import ActionRefused, ArchitecturalSession
from oracle.core import (
    BlockerKind, DecisionCategory, DecisionSource, DecisionStatus, EngineeringDecision, HeightEvidence, IssueStatus, OracleProject, ProposalStatus, ReviewStatus,
    Target, ValidationError, ValueStatus,
)
from oracle.structural_intent import build_structural_model, generate_structural_intent, source_disagreements
from tests.drawing_factory import three_storey_sheet
from tests.tiers import tier

REPO = Path(__file__).resolve().parent.parent
CAD_WORDS = ("layer", "handle", "dxf", "dwg", "ezdxf", "insunits", "unit_code", "layout", "paper", "a-wall", "entity_ids", "sha256", "format_version", "source_metadata")


def engineer(did, target, text="Decided.", **kw):
    return EngineeringDecision(did, "A. Engineer", DecisionSource.ENGINEER, target, DecisionCategory.ARCHITECTURAL_COORDINATION, text, status=DecisionStatus.ACCEPTED, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.path = self.dir / "plan.dxf"
        three_storey_sheet().save(self.path)
        self.s = ArchitecturalSession(engineer="Test Engineer")
        self.s.interpret(self.path)
        self.p = self.s.project

    def approve(self, observations=True):
        arch = self.p.architecture
        self.s.review_views([v.id for v in arch.views], accept=True, reason="checked")
        if observations:
            self.s.review_observations([o.id for o in arch.observations], accept=True, reason="checked")

    def establish(self):
        detected, _ = self.s.levels()
        self.s.establish_levels({l.key: i * 3000.0 for i, l in enumerate(detected)}, elevation_type="finished_floor", reason="from the sections")

    def generate(self, levels=True):
        self.approve()
        if levels:
            self.establish()
        return self.s.generate_structural_candidates()

    def first(self, kind, role=None):
        return next(c for c in self.p.structural_candidates if c.kind.value == kind and (role is None or c.role == role))

    def reopen(self) -> ArchitecturalSession:
        saved = self.s.save_project(self.dir / "p.oracle.json")
        fresh = ArchitecturalSession()
        fresh.open_project(saved)
        return fresh


@tier("integration")
class OracleProposesOnly(Base):
    def test_intent_is_proposed_only_from_approved_architecture(self):
        with self.assertRaises(ActionRefused):
            self.s.generate_structural_candidates()                                          # nothing approved yet
        self.assertEqual(self.p.structural_candidates, [])

    def test_everything_arrives_proposed_with_evidence_and_nothing_reaches_the_building_model(self):
        self.generate()
        cands = self.p.structural_candidates
        self.assertGreater(len(cands), 10)
        self.assertEqual({c.status for c in cands}, {ProposalStatus.PROPOSED})
        self.assertEqual({c.origin for c in cands}, {"oracle"})
        self.assertTrue(all(c.evidence and c.reason and 0.0 <= c.confidence <= 1.0 for c in cands))
        self.assertEqual(list(self.p.building.elements), [])                                  # observation != structural element; proposal != element
        self.assertEqual(self.p.approved_structural_intent().items, ())
        self.assertTrue(all(any(r.method == "structural_intent_proposal" for r in self.p.provenance_for(Target.structural(c.id))) for c in cands))

    def test_oracle_and_ai_cannot_approve_their_own_proposal(self):
        self.generate()
        c = self.first("column_candidate")
        for source, status in ((DecisionSource.ORACLE, DecisionStatus.PROPOSED), (DecisionSource.AI_ASSISTANT, DecisionStatus.PROPOSED), (DecisionSource.ORACLE, DecisionStatus.ACCEPTED)):
            with self.assertRaises(ValidationError):
                self.p.decide_candidate(c.id, EngineeringDecision("D-X", "Oracle", source, Target.structural(c.id), DecisionCategory.OTHER, "auto", status=status), "accept")
        with self.assertRaises(ValidationError):
            self.p.decide_candidate(c.id, engineer("D-Y", Target.project()), "accept")           # a decision about something else
        self.assertEqual(self.p.get_candidate(c.id).status, ProposalStatus.PROPOSED)

    def test_the_engineer_can_only_decide_a_proposal_that_is_still_proposed(self):
        self.generate()
        c = self.first("column_candidate")
        self.s.decide_structural(c.id, "accept")
        with self.assertRaises(ActionRefused):
            self.s.decide_structural(c.id, "reject")


@tier("integration")
class EngineerDecisions(Base):
    def setUp(self):
        super().setUp()
        self.generate()

    def test_accepting_records_an_engineer_decision_a_condition_and_typed_evidence_links(self):
        c = self.first("column_candidate")
        got = self.s.decide_structural(c.id, "accept", condition="existing", note="seen on site")
        self.assertEqual((got.status, got.condition.value, got.origin), (ProposalStatus.ACCEPTED, "existing", "oracle"))
        d = self.p.get_decision(got.decision_id)
        self.assertEqual((d.source, d.status, d.target, d.reason), (DecisionSource.ENGINEER, DecisionStatus.ACCEPTED, Target.structural(c.id), "seen on site"))
        links = self.p.links_for(Target.structural(c.id))
        self.assertEqual([l.evidence for l in links], [Target.architectural(e.ref) for e in c.evidence])
        self.assertEqual(self.p.get_candidate(c.id).evidence, c.evidence)                       # the evidence is unchanged
        self.assertEqual(self.p.architecture.get(c.evidence[0].ref).review, ReviewStatus.ACCEPTED)   # the observation was not touched

    def test_alternatives_coexist_and_accepting_one_sets_the_others_aside_without_deleting_anything(self):
        wall = next(c for c in self.p.structural_candidates if c.kind.value == "wall_candidate" and c.role == "wall")
        others = self.p.alternatives_of(wall.id)
        self.assertEqual([o.role for o in others], ["non_structural"])
        self.assertEqual({o.evidence[0].ref for o in others} | {wall.evidence[0].ref}, {wall.evidence[0].ref})     # same observation
        before = len(self.p.structural_candidates)
        self.s.decide_structural(wall.id, "accept", condition="retained")
        after = self.p.get_candidate(others[0].id)
        self.assertEqual((after.status, after.superseded_by, after.decision_id), (ProposalStatus.SUPERSEDED, wall.id, self.p.get_candidate(wall.id).decision_id))
        self.assertEqual(len(self.p.structural_candidates), before)                             # kept, not deleted
        with self.assertRaises(ActionRefused):
            self.s.decide_structural(others[0].id, "accept")                                     # a set-aside reading cannot also be accepted

    def test_rejecting_keeps_the_proposal_and_sets_aside_what_depended_on_it(self):
        column = self.first("column_candidate")
        rel = [r for r in self.p.structural_relationships if column.id in (r.subject, r.other)]
        self.assertTrue(rel)
        self.s.decide_structural(column.id, "reject")
        self.assertEqual(self.p.get_candidate(column.id).status, ProposalStatus.REJECTED)
        self.assertIn(column.id, [c.id for c in self.p.structural_candidates])
        self.assertTrue(all(self.p.get_relationship(r.id).status == ProposalStatus.SUPERSEDED for r in rel))
        self.assertNotIn(column.id, [i.id for i in self.p.approved_structural_intent().items])

    def test_modifying_keeps_oracles_proposal_and_records_the_engineers_version(self):
        wall = next(c for c in self.p.structural_candidates if c.kind.value == "wall_candidate" and c.role == "wall")
        original = wall.to_dict()
        mine = self.s.decide_structural(wall.id, "modify", role="non_structural", condition="existing", note="an old partition")
        self.assertEqual((mine.origin, mine.modified_from, mine.status, mine.role, mine.condition.value), ("engineer", wall.id, ProposalStatus.ACCEPTED, "non_structural", "existing"))
        old = self.p.get_candidate(wall.id)
        self.assertEqual(old.status, ProposalStatus.OVERRIDDEN)
        self.assertEqual({k: v for k, v in old.to_dict().items() if k not in ("status", "decision_id")}, {k: v for k, v in original.items() if k not in ("status", "decision_id")})
        self.assertEqual(mine.evidence, old.evidence)
        with self.assertRaises(ActionRefused):
            self.s.decide_structural(wall.id, "modify")                                          # nothing to change: refused

    def test_an_engineer_supplied_section_lives_on_the_engineers_version_only(self):
        c = self.first("column_candidate")
        mine = self.s.decide_structural(c.id, "modify", role="column", condition="new", attributes={"section": {"shape": "rectangular", "width_mm": 300, "depth_mm": 300}})
        self.assertEqual(mine.attributes["section"]["width_mm"], 300)
        self.assertEqual(self.p.get_candidate(c.id).attributes, {})                             # Oracle's proposal still carries no size
        with self.assertRaises(ActionRefused):
            self.s.decide_structural(c.id, "accept")                                             # the proposal was overridden: it cannot also be accepted

    def test_unapproved_evidence_cannot_support_a_decision(self):
        c = self.first("column_candidate")
        view = self.p.architecture.get(self.p.architecture.get(c.evidence[0].ref).view_id)
        self.s.reconsider_views([view.id])                                                       # the engineer takes the plan back to needs review
        with self.assertRaises(ActionRefused):
            self.s.decide_structural(c.id, "accept")
        self.assertEqual(self.p.get_candidate(c.id).status, ProposalStatus.PROPOSED)

    def test_decisions_survive_save_and_load(self):
        c = self.first("column_candidate")
        self.s.decide_structural(c.id, "accept", condition="retained")
        fresh = self.reopen()
        self.assertEqual(fresh.project.to_dict(), self.s.project.to_dict())
        self.assertEqual(fresh.project.get_candidate(c.id).condition.value, "retained")


@tier("integration")
class FreeFormEngineerInput(Base):
    def setUp(self):
        super().setUp()
        self.generate()

    def test_ask_engineer_keeps_the_words_verbatim_with_identity_time_and_target_and_changes_no_classification(self):
        wall = next(c for c in self.p.structural_candidates if c.kind.value == "wall_candidate" and c.role == "wall")
        words = "This wall is architectural only; do not model it as structural."
        c = self.s.ask_engineer_structural(wall.id, words, "from the architect's note")
        self.assertEqual((c.statement, c.notes, c.author, c.target), (words, "from the architect's note", "Test Engineer", Target.structural(wall.id)))
        self.assertTrue(c.created_at)
        held = self.p.get_candidate(wall.id)
        self.assertEqual((held.status, held.role, held.origin), (ProposalStatus.PROPOSED, "wall", "oracle"))       # words are not a classification
        self.assertEqual(held.clarification_ids, (c.id,))
        d = self.p.get_decision(c.decision_id)
        self.assertEqual((d.source, d.instruction, d.target), (DecisionSource.ENGINEER, words, Target.structural(wall.id)))
        self.assertIn("engineer_clarification", [r.method for r in self.p.provenance_for(Target.structural(wall.id))])
        card = self.s.structural_card(f"sc:{wall.id}")
        self.assertEqual([n[2] for n in card.engineer_notes], [words + "\nfrom the architect's note"])
        fresh = self.reopen()
        self.assertEqual(fresh.project.get_clarification(c.id).statement, words)

    def test_the_engineer_can_state_intent_oracle_never_proposed(self):
        d = engineer("D-T", Target.architectural("SRC-1"), "There is a transfer beam at grid C that is not explicitly shown.")
        mine = self.p.add_engineer_candidate(d, "beam_candidate", "beam", "There is a transfer beam at grid C that is not explicitly shown.", "SRC-1", level_key="FLOOR:1",
                                             condition="new", notes="from the architect's email")
        self.assertEqual((mine.origin, mine.status, mine.role, mine.confidence, mine.required), ("engineer", ProposalStatus.ACCEPTED, "beam", 1.0, False))
        self.assertEqual([e.kind for e in mine.evidence], ["clarification"])
        self.assertEqual(self.p.get_clarification(mine.clarification_ids[0]).notes, "from the architect's email")
        self.assertIn(mine.id, [i.id for i in self.p.approved_structural_intent().items])
        self.assertEqual(OracleProject.from_json(self.p.to_json()).get_candidate(mine.id).origin, "engineer")
        with self.assertRaises(ValidationError):                                                # Oracle cannot make one this way
            self.p.add_engineer_candidate(EngineeringDecision("D-O", "Oracle", DecisionSource.ORACLE, Target.architectural("SRC-1"), DecisionCategory.OTHER, "x"), "beam_candidate", "beam",
                                          "words", "SRC-1")

    def test_empty_words_are_refused(self):
        with self.assertRaises(ActionRefused):
            self.s.ask_engineer_structural(self.first("column_candidate").id, "   ")


@tier("integration")
class SupportContinuityAndTransfer(Base):
    def shift_upper_column(self):
        arch = self.p.architecture
        view = next(v for v in arch.views if v.title == "SECOND FLOOR PLAN")
        column = next(o for o in arch.observations if o.view_id == view.id and o.kind == "column_symbol")
        shifted = tuple((x + 4000.0, y) for x, y in column.geometry)
        arch.replace(dataclasses.replace(column, geometry=shifted))
        return column

    def test_columns_that_line_up_get_continuity_proposals_that_are_informational(self):
        self.generate()
        continuity = [r for r in self.p.structural_relationships if r.relation.value == "continuity"]
        self.assertEqual(len(continuity), 12)
        self.assertTrue(all(r.status == ProposalStatus.PROPOSED and not r.required for r in continuity))
        self.assertTrue(all(r.evidence for r in continuity))

    def test_an_offset_upper_column_becomes_a_possible_transfer_with_a_blocking_question(self):
        self.shift_upper_column()
        self.generate()
        transfers = [r for r in self.p.structural_relationships if r.subtype == "possible_transfer"]
        self.assertEqual(len(transfers), 1)
        t = transfers[0]
        self.assertEqual((t.status, t.required, t.relation.value), (ProposalStatus.PROPOSED, True, "transfer"))
        upper = self.p.get_candidate(t.subject)
        self.assertEqual(upper.level_key, "FLOOR:2")
        issue = next(i for i in self.p.issues if i.target == Target.structural(t.id))
        self.assertEqual((issue.severity.value, issue.category.value, issue.status), ("error", "discontinuous_column", IssueStatus.OPEN))
        self.assertIn(t.id, [b.reference for b in self.p.readiness().by_kind(BlockerKind.STRUCTURAL_DECISION)])
        self.assertEqual(self.s.structural_summary().transfers, 1)
        self.assertTrue(any(r.title == "Possible transfer" for r in self.s.structural_rows()))

    def test_oracle_never_repairs_or_declares_it_the_engineer_decides_and_the_question_closes(self):
        self.shift_upper_column()
        self.generate()
        t = next(r for r in self.p.structural_relationships if r.subtype == "possible_transfer")
        nodes_before = len(self.p.building.nodes)
        with self.assertRaises(ActionRefused):
            self.s.decide_structural_relationship(t.id, "accept")                                # its column has not been accepted yet
        self.s.decide_structural(t.subject, "accept", condition="existing")
        self.s.decide_structural_relationship(t.id, "accept", "a real offset column")
        self.assertEqual(self.p.get_relationship(t.id).status, ProposalStatus.ACCEPTED)
        self.assertEqual(len(self.p.building.nodes), nodes_before)                               # nothing was added or repaired
        issue = next(i for i in self.p.issues if i.target == Target.structural(t.id))
        self.assertEqual((issue.status, issue.decision_id), (IssueStatus.ACCEPTED, self.p.get_relationship(t.id).decision_id))
        self.assertIn(t.id, [r.id for r in self.p.approved_structural_intent().relations])

    def test_an_unresolved_relationship_can_be_rejected_and_stays_on_record(self):
        self.shift_upper_column()
        self.generate()
        t = next(r for r in self.p.structural_relationships if r.subtype == "possible_transfer")
        self.assertIsNone(t.other)
        self.s.decide_structural_relationship(t.id, "reject")
        self.assertEqual(self.p.get_relationship(t.id).status, ProposalStatus.REJECTED)
        self.assertEqual(self.p.approved_structural_intent().relations, ())


@tier("integration")
class EvidenceAndTrace(Base):
    def setUp(self):
        super().setUp()
        self.generate()

    def test_a_candidate_traces_back_to_the_source_drawing_and_the_original_entity(self):
        c = self.first("column_candidate")
        self.s.decide_structural(c.id, "accept")
        trace = self.p.trace(Target.structural(c.id))
        self.assertTrue(trace.complete, trace.gaps)
        kinds = [s.kind for s in trace.steps]
        for needed in ("target", "decision", "evidence_link", "evidence", "provenance", "source"):
            self.assertIn(needed, kinds)
        self.assertEqual(trace.sources[0]["sha256"], self.p.architecture.drawing.sha256)
        self.assertTrue(trace.entities)                                                         # the original entity
        self.assertFalse(any(e["sampled"] for e in trace.entities))                             # exact evidence: no sampling

    def test_aggregated_evidence_says_it_is_only_a_sample_and_is_never_called_exact(self):
        wall = next(c for c in self.p.structural_candidates if any(e.exactness == "aggregated" for e in c.evidence))
        self.assertEqual({e.exactness for e in wall.evidence}, {"aggregated"})
        self.s.decide_structural(wall.id, "accept")
        trace = self.p.trace(Target.structural(wall.id))
        self.assertGreaterEqual(len({e["entity_id"] for e in trace.entities}), 2)               # it traces to the several entities it aggregates (a sample when there are many)
        self.assertIn("aggregated", self.s.structural_card(f"sc:{wall.id}").sections[2][1][0])

    def test_every_evidence_reference_is_a_typed_reference_to_something_that_exists(self):
        for c in self.p.structural_candidates:
            for e in c.evidence:
                self.assertEqual(e.kind, "observation")
                self.assertTrue(self.p.architecture.has(e.ref))


@tier("integration")
class ForgedFilesCannotBeLoaded(Base):
    def setUp(self):
        super().setUp()
        self.generate()
        self.column = self.first("column_candidate")
        self.s.decide_structural(self.column.id, "accept")
        self.data = self.p.to_dict()

    def candidate(self, data=None, cid=None):
        return next(c for c in (data or self.data)["structural_candidates"] if c["id"] == (cid or self.column.id))

    def refused(self, mutate, msg=""):
        data = copy.deepcopy(self.data)
        mutate(data)
        with self.assertRaises(ValidationError, msg=msg):
            OracleProject.from_dict(data)

    def test_the_untouched_file_loads(self):
        self.assertEqual(OracleProject.from_dict(copy.deepcopy(self.data)).to_json(), self.p.to_json())

    def test_an_accepted_candidate_without_a_decision(self):
        self.refused(lambda d: self.candidate(d).update(decision_id=None))

    def test_a_decision_without_evidence(self):
        self.refused(lambda d: self.candidate(d).update(evidence=[]))

    def test_a_reference_to_an_observation_that_does_not_exist(self):
        self.refused(lambda d: self.candidate(d).update(evidence=[{"kind": "observation", "ref": "OBS-99999", "exactness": "exact"}]))

    def test_a_candidate_accepted_by_oracle(self):
        def forge(d):
            dec = next(x for x in d["decisions"] if x["id"] == self.candidate(d)["decision_id"])
            dec["source"] = "oracle"
        self.refused(forge)

    def test_a_decision_about_some_other_proposal(self):
        def forge(d):
            other = next(c for c in d["structural_candidates"] if c["id"] != self.column.id and c["status"] == "proposed")
            dec = next(x for x in d["decisions"] if x["id"] == self.candidate(d)["decision_id"])
            dec["target"] = {"scope": "structural", "id": other["id"]}
        self.refused(forge)

    def test_an_accepted_candidate_that_lost_its_evidence_links(self):
        self.refused(lambda d: d.update(evidence_links=[l for l in d["evidence_links"] if l["subject"] != {"scope": "structural", "id": self.column.id}]))

    def test_exact_evidence_claimed_for_aggregated_linework(self):
        wall = next(c for c in self.p.structural_candidates if c.kind.value == "wall_candidate")
        def forge(d):
            self.candidate(d, wall.id)["evidence"] = [{"kind": "observation", "ref": wall.evidence[0].ref, "exactness": "exact"}]
        self.refused(forge)

    def test_a_proposal_with_a_size_an_oracle_could_not_know(self):
        self.refused(lambda d: self.candidate(d).update(attributes={"thickness_mm": 200}))

    def test_two_competing_alternatives_both_accepted(self):
        wall = next(c for c in self.p.structural_candidates if c.kind.value == "wall_candidate" and c.role == "wall")
        other = self.p.alternatives_of(wall.id)[0]
        def forge(d):
            for cid in (wall.id, other.id):
                c = self.candidate(d, cid)
                c.update(status="accepted", decision_id=self.candidate(d)["decision_id"], superseded_by=None)
        self.refused(forge)

    def test_a_candidate_that_says_it_became_an_element_that_does_not_exist(self):
        self.refused(lambda d: self.candidate(d).update(realised_as="C-NOPE"))

    def test_a_candidate_using_evidence_from_another_source_needs_an_engineer_decision(self):
        self.s.interpret(self.path, add_source=True)
        self.p = self.s.project                                                                  # adding a source returns a new project object
        other = self.p.architectures[1]
        foreign = next(o for o in other.observations if o.kind == "column_symbol")
        data = self.p.to_dict()
        proposed = next(c for c in data["structural_candidates"] if c["status"] == "proposed" and c["source_id"] == "SRC-1")
        proposed["evidence"] = [{"kind": "observation", "ref": foreign.id, "exactness": "exact"}]
        with self.assertRaises(ValidationError):
            OracleProject.from_dict(data)

    def test_a_relationship_between_candidates_of_different_sources(self):
        self.s.interpret(self.path, add_source=True)
        self.p = self.s.project
        data = self.p.to_dict()
        rel = data["structural_relationships"][0]
        rel["source_id"] = "SRC-2"
        with self.assertRaises(ValidationError):
            OracleProject.from_dict(data)

    def test_an_unapproved_evidence_cannot_be_smuggled_in_by_a_direct_call(self):
        c = next(x for x in self.p.structural_candidates if x.status == ProposalStatus.PROPOSED)
        self.s.reconsider_views([self.p.architecture.get(c.evidence[0].ref).view_id])
        with self.assertRaises(ValidationError):
            self.p.decide_candidate(c.id, engineer("D-SNEAK", Target.structural(c.id)), "accept")


@tier("integration")
class TheApprovedProjection(Base):
    def setUp(self):
        super().setUp()
        self.generate()

    def test_it_contains_only_engineer_approved_records(self):
        cols = [c for c in self.p.structural_candidates if c.kind.value == "column_candidate"]
        self.s.decide_structural(cols[0].id, "accept", condition="existing")
        self.s.decide_structural(cols[1].id, "reject")
        wall = next(c for c in self.p.structural_candidates if c.kind.value == "wall_candidate" and c.role == "wall")
        self.s.decide_structural(wall.id, "modify", role="non_structural")
        intent = self.p.approved_structural_intent()
        self.assertEqual(len(intent.items), 2)
        ids = {i.id for i in intent.items}
        self.assertIn(cols[0].id, ids)
        self.assertNotIn(cols[1].id, ids)                                                        # rejected
        self.assertNotIn(wall.id, ids)                                                           # overridden: only the engineer's version stands
        self.assertNotIn(cols[2].id, ids)                                                        # still proposed
        self.assertEqual({i.origin for i in intent.items}, {"oracle", "engineer"})
        self.assertGreater(len(intent.open_decisions), 0)
        self.assertFalse(intent.ready)

    def test_it_is_read_only(self):
        column = self.first("column_candidate")
        self.s.decide_structural(column.id, "modify", role="column", attributes={"section": {"shape": "rectangular", "width_mm": 300, "depth_mm": 300}})
        intent = self.p.approved_structural_intent()
        item = intent.items[0]
        with self.assertRaises(dataclasses.FrozenInstanceError):
            item.role = "beam"
        with self.assertRaises(dataclasses.FrozenInstanceError):
            intent.items = ()
        with self.assertRaises(TypeError):
            item.attributes["section"] = {}
        self.assertIsInstance(intent.items, tuple)
        self.assertIsInstance(item.evidence, tuple)
        self.assertIsInstance(item.geometry_mm, tuple)

    def test_it_speaks_no_cad_and_names_no_handles(self):
        self.s.decide_structural(self.first("column_candidate").id, "accept")
        text = json.dumps(self.p.approved_structural_intent().to_dict()).lower()
        for word in CAD_WORDS:
            self.assertNotIn(word, text, word)

    def test_a_demolished_item_is_the_engineers_decision_but_inactive(self):
        column = self.first("column_candidate")
        self.s.decide_structural(column.id, "accept", condition="demolished")
        item = next(i for i in self.p.approved_structural_intent().items if i.id == column.id)
        self.assertEqual((item.condition, item.active), ("demolished", False))

    def test_the_projection_needs_a_named_source_when_there_are_several_and_never_mixes_them(self):
        self.s.decide_structural(self.first("column_candidate").id, "accept")
        self.s.interpret(self.path, add_source=True)
        self.p = self.s.project
        with self.assertRaises(ValidationError):
            self.p.approved_structural_intent()
        self.assertEqual(len(self.p.approved_structural_intent("SRC-1").items), 1)
        self.assertEqual(self.p.approved_structural_intent("SRC-2").items, ())


@tier("integration")
class MultipleSourcesAreNeverPickedSilently(Base):
    def test_generation_needs_a_named_source_and_carries_nothing_between_revisions(self):
        self.approve()
        self.s.interpret(self.path, add_source=True, revision="B")
        self.p = self.s.project
        with self.assertRaises(ValidationError):
            generate_structural_intent(self.p)
        with self.assertRaises(ValidationError):
            self.p.architecture                                                                  # no silent "first source"
        with self.assertRaises(ValidationError):
            self.p.approved_structural_intent()
        self.assertEqual(self.p.structural_candidates, [])
        proposal = generate_structural_intent(self.p, "SRC-1")
        self.assertTrue(proposal.candidates)
        self.assertEqual({c.source_id for c in self.p.structural_candidates}, {"SRC-1"})        # SRC-2 has nothing: no decision or proposal is carried over

    def test_sources_that_disagree_about_a_storey_height_are_exposed_and_never_chosen_between(self):
        self.approve()
        self.s.interpret(self.path, add_source=True, revision="B")
        self.p = self.s.project
        self.p.architectures[0].add(HeightEvidence("HGT-9001", "GROUND", "FLOOR:1", 3300.0, "section_dimension", ValueStatus.SOURCE, 0.9, None))
        self.p.architectures[1].add(HeightEvidence("HGT-9002", "GROUND", "FLOOR:1", 3500.0, "section_dimension", ValueStatus.SOURCE, 0.9, None))
        rows = source_disagreements(self.p)
        self.assertEqual(len(rows), 1)
        self.assertIn("3300", rows[0])
        self.assertIn("3500", rows[0])
        generate_structural_intent(self.p, "SRC-1")
        issue = next(i for i in self.p.issues if "disagree about a storey height" in i.message)
        self.assertEqual((issue.severity.value, issue.status), ("error", IssueStatus.OPEN))
        self.assertIn("chooses neither", issue.message)

    def test_the_report_shows_every_source(self):
        from oracle.interpretation import render_report
        self.s.interpret(self.path, add_source=True, revision="B")
        text = render_report(self.s.project)
        self.assertIn("source SRC-1", text)
        self.assertIn("source SRC-2", text)


@tier("integration")
class ReadinessDistinguishesRequiredFromInformational(Base):
    def test_required_proposals_block_structural_readiness_and_informational_ones_do_not(self):
        self.generate()
        blockers = self.p.readiness().by_kind(BlockerKind.STRUCTURAL_DECISION)
        self.assertGreater(len(blockers), 0)
        slab = self.first("slab_panel_candidate")
        self.assertFalse(slab.required)
        self.assertNotIn(slab.id, [b.reference for b in blockers])
        self.assertTrue(any("informational" in line for line in self.s.structural_summary().lines))

    def test_competing_readings_of_one_thing_are_one_required_decision_not_two(self):
        self.generate()
        walls = [c for c in self.p.structural_candidates if c.kind.value == "wall_candidate"]
        groups = {c.group_id for c in walls if c.required}
        blockers = [b for b in self.p.readiness().by_kind(BlockerKind.STRUCTURAL_DECISION) if b.reference in {w.id for w in walls}]
        self.assertEqual(len(blockers), len(groups))

    def test_deciding_every_required_proposal_clears_the_structural_blockers(self):
        self.generate()
        for ref, _message in __import__("oracle.core.structural_ops", fromlist=["open_required"]).open_required(self.p):
            if ref.startswith("SC-"):
                self.s.decide_structural(ref, "accept")
            else:
                self.s.decide_structural_relationship(ref, "accept")
        self.assertEqual(self.p.readiness().by_kind(BlockerKind.STRUCTURAL_DECISION), [])
        self.assertTrue(self.p.approved_structural_intent().open_decisions == ())

    def test_a_project_without_structural_proposals_is_unaffected(self):
        self.approve()
        self.assertEqual(self.p.readiness().by_kind(BlockerKind.STRUCTURAL_DECISION), [])


@tier("integration")
class LevelsAreNeverInvented(Base):
    def test_candidates_made_before_the_levels_are_established_stay_unresolved(self):
        self.generate(levels=False)
        cands = self.p.structural_candidates
        self.assertTrue(all(c.level_id is None and not c.level_resolved for c in cands))
        self.assertTrue(all(c.level_key for c in cands))                                        # the drawing's own level names are kept as read
        self.assertIsNone(self.p.building)
        self.assertNotIn("elevation_mm", cands[0].to_dict())                                     # a candidate carries no elevation at all

    def test_candidates_made_after_establishing_levels_point_at_the_engineers_levels(self):
        self.generate()
        column = self.first("column_candidate")
        level = next(l for l in self.p.building.levels if l.key == column.level_key)
        self.assertEqual(column.level_id, level.id)
        self.assertEqual(level.elevation_type, "finished_floor")
        self.assertIsNone(level.structural_elevation)                                           # a finished level is never turned into a structural one

    def test_an_unresolved_level_candidate_is_not_built(self):
        self.generate(levels=False)
        column = self.first("column_candidate")
        self.s.decide_structural(column.id, "modify", role="column", attributes={"section": {"shape": "rectangular", "width_mm": 300, "depth_mm": 300}})
        self.establish()                                                                         # the levels arrive afterwards; the candidate's level does not change by itself
        report = build_structural_model(self.p)
        self.assertEqual(report.created, [])
        self.assertTrue(any("level has not been established" in why for _cid, why in report.skipped))


@tier("integration")
class OnlyApprovedIntentReachesTheBuildingModel(Base):
    def setUp(self):
        super().setUp()
        self.generate()

    def section(self):
        return {"section": {"shape": "rectangular", "width_mm": 300, "depth_mm": 300}}

    def test_unapproved_candidates_never_reach_the_building_model(self):
        report = self.s.create_structural_model()
        self.assertEqual((report.created, report.skipped), ([], []))
        self.assertEqual(list(self.p.building.elements), [])
        rejected = self.first("column_candidate")
        self.s.decide_structural(rejected.id, "reject")
        self.assertEqual(self.s.create_structural_model().created, [])

    def test_an_accepted_candidate_without_the_engineers_section_is_not_built_and_nothing_is_defaulted(self):
        column = self.first("column_candidate")
        self.s.decide_structural(column.id, "accept", condition="new")
        report = self.s.create_structural_model()
        self.assertEqual(report.created, [])
        self.assertIn((column.id, "a column needs an engineer-supplied section and a level above it"), report.skipped)
        self.assertEqual(list(self.p.building.elements), [])

    def test_an_approved_column_with_an_engineer_supplied_section_becomes_an_element_with_its_evidence(self):
        column = self.first("column_candidate")
        mine = self.s.decide_structural(column.id, "modify", role="column", condition="new", attributes=self.section())
        report = self.s.create_structural_model()
        self.assertEqual(len(report.created), 1)
        candidate_id, element_id = report.created[0]
        self.assertEqual(candidate_id, mine.id)
        element = self.p.building.get_element(element_id)
        self.assertEqual((element.section.width_mm, element.section.depth_mm), (300, 300))
        self.assertEqual(self.p.get_candidate(mine.id).realised_as, element_id)
        self.assertEqual(self.p.value_status_of(Target.element(element_id), "section").status, ValueStatus.ENGINEER_DEFINED)
        trace = self.p.trace(Target.element(element_id))
        self.assertTrue(trace.complete, trace.gaps)
        self.assertTrue(trace.entities)
        self.assertEqual(trace.sources[0]["sha256"], self.p.architecture.drawing.sha256)
        self.assertEqual(self.s.create_structural_model().created, [])                          # building twice makes nothing twice
        self.assertEqual(len(list(self.p.building.elements)), 1)
        self.assertEqual(OracleProject.from_json(self.p.to_json()).to_json(), self.p.to_json())

    def test_a_demolished_or_aggregated_or_architectural_only_decision_builds_nothing(self):
        columns = [c for c in self.p.structural_candidates if c.kind.value == "column_candidate"]
        self.s.decide_structural(columns[0].id, "modify", role="column", condition="demolished", attributes=self.section())
        wall = next(c for c in self.p.structural_candidates if any(e.exactness == "aggregated" for e in c.evidence) and c.status == ProposalStatus.PROPOSED)
        self.s.decide_structural(wall.id, "modify", role="column", condition="existing", attributes=self.section())
        other = next(c for c in self.p.structural_candidates if c.kind.value == "wall_candidate" and c.role == "wall" and c.status == ProposalStatus.PROPOSED)
        self.s.decide_structural(other.id, "modify", role="non_structural")
        report = self.s.create_structural_model()
        reasons = " | ".join(why for _c, why in report.skipped)
        self.assertEqual(report.created, [])
        self.assertIn("demolished", reasons)
        self.assertIn("aggregated linework", reasons)
        self.assertIn("nothing structural to build", reasons)

    def test_the_only_way_to_realise_a_candidate_is_through_approved_intent(self):
        column = self.first("column_candidate")
        with self.assertRaises(ValidationError):
            self.p.realise_candidate(column.id, "C1")                                            # a proposal cannot become an element

    def test_the_builder_reads_nothing_but_the_approved_projection(self):
        source = (REPO / "oracle" / "structural_intent" / "builder.py").read_text(encoding="utf-8")
        self.assertIn("approved_structural_intent", source)
        self.assertNotIn("structural_candidates", source.split("def build_structural_model")[1])   # it never walks the raw registry


@tier("integration")
class TheCoreStaysIndependentOfCad(unittest.TestCase):
    def test_structural_intent_runs_on_a_saved_project_in_a_fresh_process_with_no_cad_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.dxf"
            three_storey_sheet().save(path)
            session = ArchitecturalSession(engineer="Test Engineer")
            session.interpret(path)
            arch = session.project.architecture
            session.review_views([v.id for v in arch.views], accept=True)
            session.review_observations([o.id for o in arch.observations], accept=True)
            session.generate_structural_candidates()
            column = next(c for c in session.project.structural_candidates if c.kind.value == "column_candidate")
            session.decide_structural(column.id, "accept", condition="existing")
            saved = session.save_project(Path(tmp) / "p.oracle.json")
            code = (
                "import sys, json\n"
                "from oracle.core import OracleProject\n"
                "from oracle.structural_intent import build_structural_model\n"
                f"p = OracleProject.load({str(saved)!r})\n"
                "intent = p.approved_structural_intent()\n"
                "build_structural_model(p)\n"
                "bad = [m for m in sys.modules if m.split('.')[0] in ('ezdxf', 'tkinter') or m in ('oracle.ingestion', 'oracle.interpretation', 'oracle.adapters', 'oracle.ui', 'oracle.application')]\n"
                "print(json.dumps({'items': len(intent.items), 'bad': bad}))\n")
            out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=120)
            self.assertEqual(out.returncode, 0, out.stderr)
            result = json.loads(out.stdout.strip().splitlines()[-1])
            self.assertEqual(result, {"items": 1, "bad": []})

    def test_the_new_core_and_engine_modules_import_no_cad_or_toolkit(self):
        import ast
        for path in [*(REPO / "oracle" / "structural_intent").glob("*.py"), REPO / "oracle" / "core" / "structural.py", REPO / "oracle" / "core" / "structural_ops.py",
                     REPO / "oracle" / "core" / "approved_intent.py"]:
            imported = set()
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    imported |= {a.name.split(".")[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0] if node.level == 0 else "oracle")
            self.assertFalse({"ezdxf", "tkinter", "matplotlib", "shapely", "numpy"} & imported, path.name)
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("import oracle.ingestion", text, path.name)
            self.assertNotIn("from oracle.ingestion", text, path.name)
            self.assertNotIn("from oracle.interpretation", text, path.name)


@tier("integration")
class Phase35BypassesStayClosedOnRealProjects(Base):
    def test_a_saved_project_that_was_edited_in_memory_is_never_written(self):
        self.approve()
        self.p.architecture.get(self.p.architecture.views[0].id)
        d = self.p.decisions[0]
        d.source = DecisionSource.ORACLE
        with self.assertRaises(ActionRefused):
            self.s.save_project(self.dir / "forged.oracle.json")
        self.assertFalse((self.dir / "forged.oracle.json").exists())
