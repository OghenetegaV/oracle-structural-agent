"""Tests for the structural-intent domain records, the proposal engine and the closed Phase 3.5 bypasses (tests/test_structural_intent_unit.py)

Protects:
    The Phase 4 boundary in its purest form: a structural candidate is a PROPOSAL with typed evidence, a reason, a confidence and a status, whose
    vocabulary (kinds, roles, conditions) is controlled and whose consistency rules (a proposal has no decision; a decided one has an engineer's; an
    Oracle proposal carries no invented size) hold whatever built it. The engine that proposes candidates from an APPROVED architectural projection is
    deterministic, proposes only, keeps exact and aggregated evidence apart, leaves unresolved levels unresolved, and never invents a section, a
    thickness, a material or a load. The four readiness bypasses found by the Phase 3.5 audit stay closed, level keys are valid and unique, and a
    0.5.0 project file migrates to 0.6.0 without inventing structure.

Test type:
    Unit (tier "unit"): hand-built approved projections and small projects; no drawing, no window.

Dependencies:
    oracle.core, oracle.structural_intent.generate, tests.fixtures.
"""

import json
import unittest
from pathlib import Path

from oracle.core import (
    ApprovedArchitecture, BuildingModel, DecisionCategory, DecisionSource, DecisionStatus, EngineeringDecision, EngineeringIssue, IssueCategory,
    IssueSeverity, IssueStatus, Level, OracleProject, ProposalStatus, StructuralCandidate, StructuralRelationship, Target, ValidationError, ValueStatus,
    ValueStatusRecord,
)
from oracle.core.approved import ApprovedLevel, ApprovedObservation, ApprovedView
from oracle.core.structural import EvidenceRef, ROLES, check_role
from oracle.structural_intent.generate import MATCH_TOL_MM, propose
from tests.fixtures import make_project
from tests.tiers import tier

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def level(i, key, name):
    return ApprovedLevel(f"L{i}", name, None, key, i * 3000.0, "finished_floor", None, 3000.0, i, None)


def plan(view_id, key, frame="building", variant=None):
    return ApprovedView(view_id, "floor_plan", (key or "unnamed plan").title(), None, key, variant, 0.9, frame, (0, 0, 10000, 8000))


def square(x, y, size=300.0):
    return ((x - size / 2, y - size / 2), (x + size / 2, y - size / 2), (x + size / 2, y + size / 2), (x - size / 2, y + size / 2))


def obs(oid, view, kind, geometry, count=1, frame="building", confidence=0.8):
    return ApprovedObservation(oid, view, kind, None, count, True, geometry, frame, confidence, "inferred")


def approved(views, observations, levels=None):
    levels = levels if levels is not None else (level(0, "GROUND", "Ground"), level(1, "FLOOR:1", "First"))
    return ApprovedArchitecture("SRC-1", None, "mm", True, tuple(views), tuple(observations), (), tuple(levels), ())


TWO_LEVELS = [plan("VIEW-01", "GROUND"), plan("VIEW-02", "FLOOR:1")]


@tier("unit")
class TheVocabularyAndRecords(unittest.TestCase):
    def candidate(self, **kw):
        base = dict(id="SC-0001", kind="column_candidate", source_id="SRC-1", role="column", reason="A closed symbol.", confidence=0.7,
                    evidence=(EvidenceRef("observation", "OBS-00001"),))
        base.update(kw)
        return StructuralCandidate(**base)

    def test_roles_are_a_controlled_vocabulary_that_can_grow(self):
        for role in ("column", "beam", "slab", "wall", "foundation", "stair", "ramp", "opening", "support", "transfer", "brace", "unknown"):
            self.assertIn(role, ROLES)
        with self.assertRaises(ValidationError):
            check_role("spaceship")
        with self.assertRaises(ValidationError):
            self.candidate(role="spaceship")
        ROLES["shear_core"] = "a core wall"
        try:
            self.assertEqual(check_role("shear_core"), "shear_core")                        # extended without touching the model
        finally:
            del ROLES["shear_core"]

    def test_a_proposal_has_a_status_and_no_decision_and_a_decided_one_needs_a_decision(self):
        c = self.candidate()
        self.assertEqual((c.status, c.decision_id, c.origin, c.condition.value), (ProposalStatus.PROPOSED, None, "oracle", "unknown"))
        with self.assertRaises(ValidationError):
            self.candidate(decision_id="D-1")                                                # a proposal cannot already carry a decision
        with self.assertRaises(ValidationError):
            self.candidate(status="accepted")                                               # an accepted one needs the engineer's decision
        for status in ("accepted", "rejected", "overridden"):
            self.assertEqual(self.candidate(status=status, decision_id="D-1").status.value, status)
        with self.assertRaises(ValidationError):
            self.candidate(status="superseded", decision_id="D-1")                          # superseded names what superseded it
        self.assertEqual(self.candidate(status="superseded", decision_id="D-1", superseded_by="SC-0002").superseded_by, "SC-0002")

    def test_conditions_kinds_and_values_are_validated(self):
        for condition in ("existing", "retained", "new", "demolished", "unknown"):
            self.assertEqual(self.candidate(condition=condition).condition.value, condition)
        for bad in ("planned", "", None):
            with self.assertRaises(ValidationError):
                self.candidate(condition=bad)
        with self.assertRaises(ValidationError):
            self.candidate(kind="stairway_to_heaven")
        for confidence in (-0.1, 1.5, "high"):
            with self.assertRaises(ValidationError):
                self.candidate(confidence=confidence)
        with self.assertRaises(ValidationError):
            self.candidate(level_key="not a key")
        with self.assertRaises(ValidationError):
            self.candidate(geometry_mm=((1, 2, 3),))

    def test_oracle_never_invents_a_size_only_the_engineer_supplies_one(self):
        with self.assertRaises(ValidationError):
            self.candidate(attributes={"section": {"shape": "rectangular", "width_mm": 300, "depth_mm": 300}})     # an Oracle proposal carries none
        mine = self.candidate(origin="engineer", status="accepted", decision_id="D-1", modified_from="SC-0009",
                              attributes={"section": {"shape": "rectangular", "width_mm": 300, "depth_mm": 450}, "thickness_mm": 200})
        self.assertEqual(mine.attributes["thickness_mm"], 200)
        for bad in ({"concrete_grade": "C30"}, {"section": {"shape": "rectangular", "width_mm": -5, "depth_mm": 300}}, {"thickness_mm": 0},
                    {"load_bearing": "yes"}):
            with self.assertRaises(ValidationError, msg=bad):
                self.candidate(origin="engineer", status="accepted", decision_id="D-1", attributes=bad)

    def test_only_accepted_intent_can_become_an_element(self):
        with self.assertRaises(ValidationError):
            self.candidate(realised_as="C1")
        self.assertEqual(self.candidate(status="accepted", decision_id="D-1", realised_as="C1").realised_as, "C1")

    def test_evidence_references_are_typed(self):
        with self.assertRaises(ValidationError):
            EvidenceRef("hunch", "OBS-1")
        with self.assertRaises(ValidationError):
            EvidenceRef("observation", "OBS-1", "psychic")
        self.assertEqual(EvidenceRef.from_dict({"kind": "observation", "ref": "OBS-00001"}).exactness, "exact")
        with self.assertRaises(ValidationError):
            EvidenceRef.from_dict({"kind": "observation", "ref": "OBS-1", "surprise": 1})

    def test_records_round_trip_and_refuse_unknown_fields(self):
        c = self.candidate(level_key="GROUND", level_to_key="FLOOR:1", geometry_mm=square(0, 0), frame="building", group_id="G-1")
        self.assertEqual(StructuralCandidate.from_dict(c.to_dict()).to_dict(), c.to_dict())
        with self.assertRaises(ValidationError):
            StructuralCandidate.from_dict({**c.to_dict(), "surprise": 1})
        r = StructuralRelationship("SR-0001", "transfer", "SC-0001", "SRC-1", None, "possible_transfer", "Why.", 0.4, (EvidenceRef("observation", "OBS-1"),), True)
        self.assertEqual(StructuralRelationship.from_dict(r.to_dict()).to_dict(), r.to_dict())
        with self.assertRaises(ValidationError):
            StructuralRelationship("SR-0002", "support", "SC-0001", "SRC-1", "SC-0001")      # a candidate cannot support itself
        with self.assertRaises(ValidationError):
            StructuralRelationship("SR-0002", "hovering", "SC-0001", "SRC-1")


@tier("unit")
class TheEngineProposesOnly(unittest.TestCase):
    def columns(self, positions, view):
        return [obs(f"OBS-{view}{i}", view, "column_symbol", square(x, y)) for i, (x, y) in enumerate(positions)]

    def test_a_column_symbol_becomes_a_possible_column_with_exact_evidence_and_unknown_section(self):
        out = propose(approved(TWO_LEVELS, self.columns([(1000, 1000)], "VIEW-01")), "SRC-1")
        c = out.candidates[0]
        self.assertEqual((c.kind.value, c.role, c.status.value, c.origin, c.condition.value), ("column_candidate", "column", "proposed", "oracle", "unknown"))
        self.assertEqual([(e.kind, e.exactness) for e in c.evidence], [("observation", "exact")])
        self.assertEqual(c.attributes, {})                                                    # no section, no material: unknown, not defaulted
        self.assertIn("no section is known", c.reason)
        self.assertEqual((c.level_key, c.level_to_key, c.level_id), ("GROUND", "FLOOR:1", "L0"))

    def test_nothing_the_engine_makes_is_decided_and_nothing_carries_a_size(self):
        beam = obs("OBS-B", "VIEW-01", "beam_symbol", ((0, 0), (5000, 0)), count=1)
        walls = [obs("OBS-W", "VIEW-01", "wall_external", ((0, 0), (12000, 0), (12000, 8000), (0, 8000)), count=4)]
        out = propose(approved(TWO_LEVELS, self.columns([(1000, 1000), (6000, 1000)], "VIEW-01") + [beam] + walls), "SRC-1")
        self.assertGreater(len(out.candidates), 4)
        self.assertEqual({c.status for c in out.candidates}, {ProposalStatus.PROPOSED})
        self.assertEqual({c.decision_id for c in out.candidates}, {None})
        self.assertEqual({c.origin for c in out.candidates}, {"oracle"})
        self.assertEqual([c for c in out.candidates if c.attributes], [])
        self.assertEqual([r for r in out.relationships if r.status != ProposalStatus.PROPOSED], [])

    def test_a_wall_yields_competing_readings_of_the_same_evidence(self):
        wall = obs("OBS-W", "VIEW-01", "wall_external", ((0, 0), (12000, 0), (12000, 8000), (0, 8000)), count=4)
        out = propose(approved(TWO_LEVELS, [wall]), "SRC-1")
        walls = [c for c in out.candidates if c.kind.value == "wall_candidate"]
        self.assertEqual(sorted(c.role for c in walls), ["non_structural", "wall"])
        self.assertEqual(len({c.group_id for c in walls}), 1)
        self.assertTrue(all(c.evidence[0].ref == "OBS-W" and c.evidence[0].exactness == "aggregated" for c in walls))
        structural = next(c for c in walls if c.role == "wall")
        self.assertLess(structural.confidence, 0.6)                                           # a wall is architectural until an engineer says otherwise
        self.assertIn("thickness alone is not proof", structural.reason)

    def test_a_slab_panel_is_a_low_confidence_optional_proposal_without_a_thickness(self):
        walls = obs("OBS-W", "VIEW-02", "wall_external", ((0, 0), (12000, 0), (12000, 8000), (0, 8000)), count=4)
        out = propose(approved(TWO_LEVELS, [walls]), "SRC-1")
        slab = next(c for c in out.candidates if c.kind.value == "slab_panel_candidate")
        self.assertEqual((slab.role, slab.required, slab.level_key), ("slab", False, "FLOOR:1"))
        self.assertLess(slab.confidence, 0.5)
        self.assertEqual(len(slab.geometry_mm), 4)
        self.assertIn("12.0 m by 8.0 m", slab.reason)
        self.assertEqual(slab.attributes, {})

    def test_columns_that_line_up_across_levels_get_a_continuity_proposal_not_a_fact(self):
        arch = approved(TWO_LEVELS, self.columns([(1000, 1000), (6000, 1000)], "VIEW-01") + self.columns([(1050, 980), (6000, 1000)], "VIEW-02"))
        out = propose(arch, "SRC-1")
        continuity = [r for r in out.relationships if r.relation.value == "continuity"]
        self.assertEqual(len(continuity), 2)
        self.assertTrue(all(r.status == ProposalStatus.PROPOSED and not r.required for r in continuity))
        self.assertIn("does not prove the same column", continuity[0].reason)
        self.assertEqual([r for r in out.relationships if r.relation.value == "transfer"], [])

    def test_an_upper_column_with_nothing_below_is_a_possible_transfer_the_engineer_must_decide(self):
        below = self.columns([(1000, 1000)], "VIEW-01")
        above = self.columns([(1000, 1000), (6000, 3000)], "VIEW-02")
        beam = obs("OBS-BEAM", "VIEW-02", "beam_symbol", ((5000, 3000), (7000, 3000)), count=1)
        out = propose(approved(TWO_LEVELS, below + above + [beam]), "SRC-1")
        transfers = [r for r in out.relationships if r.relation.value == "transfer"]
        self.assertEqual(len(transfers), 1)
        t = transfers[0]
        self.assertEqual((t.subtype, t.status, t.required), ("possible_transfer", ProposalStatus.PROPOSED, True))
        self.assertIsNotNone(t.other)                                                         # the beam beneath the column
        by_id = {c.id: c for c in out.candidates}
        self.assertEqual((by_id[t.subject].kind.value, by_id[t.other].kind.value), ("column_candidate", "beam_candidate"))
        self.assertIn("an engineer decides", t.reason)
        self.assertIn("a possible transfer", t.reason)
        self.assertIn("does not repair it or call it a transfer", t.reason)                  # it never declares one

    def test_a_transfer_without_a_beam_beneath_is_still_only_a_question(self):
        out = propose(approved(TWO_LEVELS, self.columns([(1000, 1000)], "VIEW-01") + self.columns([(1000, 1000), (6000, 3000)], "VIEW-02")), "SRC-1")
        t = next(r for r in out.relationships if r.relation.value == "transfer")
        self.assertIsNone(t.other)
        self.assertIn("no beam was found", t.reason)

    def test_beam_ends_near_a_column_propose_a_support_between_them(self):
        cols = self.columns([(1000, 1000), (6000, 1000)], "VIEW-01")
        beam = obs("OBS-BEAM", "VIEW-01", "beam_symbol", ((1000, 1000), (6000, 1100)), count=1)
        out = propose(approved(TWO_LEVELS, cols + [beam]), "SRC-1")
        supports = [r for r in out.relationships if r.relation.value == "support"]
        self.assertEqual(len(supports), 2)
        by_id = {c.id: c for c in out.candidates}
        self.assertTrue(all(by_id[r.subject].kind.value == "beam_candidate" and by_id[r.other].kind.value == "column_candidate" for r in supports))

    def test_aggregated_beam_linework_cannot_be_split_into_members_and_the_engine_says_so(self):
        beam = obs("OBS-BEAM", "VIEW-01", "beam_symbol", ((0, 0), (12000, 0), (12000, 8000), (0, 8000)), count=14)
        out = propose(approved(TWO_LEVELS, [beam]), "SRC-1")
        c = next(c for c in out.candidates if c.kind.value == "beam_candidate")
        self.assertEqual(c.evidence[0].exactness, "aggregated")
        self.assertIn("aggregates 14 entities", c.reason)
        self.assertTrue(any("aggregated beam linework" in n for n in out.notes))
        self.assertEqual([r for r in out.relationships if r.relation.value == "support"], [])

    def test_plans_not_aligned_to_the_building_cannot_be_compared_and_no_continuity_is_claimed(self):
        views = [plan("VIEW-01", "GROUND", "view"), plan("VIEW-02", "FLOOR:1", "view")]
        arch = approved(views, [obs("A", "VIEW-01", "column_symbol", square(1000, 1000), frame="view"), obs("B", "VIEW-02", "column_symbol", square(1000, 1000), frame="view")])
        out = propose(arch, "SRC-1")
        self.assertEqual(out.relationships, [])
        self.assertTrue(any("not aligned" in n for n in out.notes))

    def test_a_level_nobody_established_stays_unresolved_and_receives_no_elevation(self):
        views = [plan("VIEW-01", "GROUND"), plan("VIEW-09", None)]
        out = propose(approved(views, [obs("A", "VIEW-01", "column_symbol", square(0, 0)), obs("B", "VIEW-09", "column_symbol", square(0, 0))], levels=()), "SRC-1")
        self.assertTrue(all(c.level_id is None and not c.level_resolved for c in out.candidates))
        self.assertIsNone(out.candidates[1].level_key)

    def test_only_primary_plans_are_read_and_the_engine_is_deterministic_and_idempotent(self):
        views = TWO_LEVELS + [plan("VIEW-03", "GROUND", variant="furniture")]
        observations = self.columns([(1000, 1000)], "VIEW-01") + self.columns([(9000, 9000)], "VIEW-03")
        first = propose(approved(views, observations), "SRC-1")
        again = propose(approved(views, observations), "SRC-1")
        self.assertEqual([c.to_dict() | {"created_at": ""} for c in first.candidates], [c.to_dict() | {"created_at": ""} for c in again.candidates])
        self.assertEqual([(c.id, c.evidence[0].ref) for c in first.candidates], [(c.id, c.evidence[0].ref) for c in again.candidates])
        self.assertEqual(len(first.candidates), 1)                                            # the furniture variant plan adds nothing
        taken = frozenset((c.kind.value, c.role, tuple(e.ref for e in c.evidence)) for c in first.candidates)
        self.assertEqual(propose(approved(views, observations), "SRC-1", taken=taken).candidates, [])

    def test_the_tolerances_are_pinned_so_a_change_is_visible(self):
        self.assertEqual(MATCH_TOL_MM, 250.0)


@tier("unit")
class ClosedBypasses(unittest.TestCase):
    """The four readiness bypasses the Phase 3.5 audit reproduced must stay closed."""

    def project(self):
        p = make_project()
        p.add_issue(EngineeringIssue("I1", IssueSeverity.BLOCKING, IssueCategory.OTHER, "Blocked.", Target.project(), "test"))
        return p

    def engineer(self, did):
        return EngineeringDecision(did, "A. Engineer", DecisionSource.ENGINEER, Target.project(), DecisionCategory.OTHER, "Fixed.", status=DecisionStatus.ACCEPTED)

    def test_c1_a_blocking_issue_cannot_be_resolved_without_an_engineer_decision(self):
        p = self.project()
        with self.assertRaises(ValidationError):
            p.resolve_issue("I1", "just closing it")
        oracle = EngineeringDecision("D-O", "Oracle", DecisionSource.ORACLE, Target.project(), DecisionCategory.OTHER, "auto", status=DecisionStatus.PROPOSED)
        p.add_decision(oracle)
        with self.assertRaises(ValidationError):
            p.resolve_issue("I1", "closed by Oracle", "D-O")
        self.assertEqual(p.get_issue("I1").status, IssueStatus.OPEN)
        p.add_decision(self.engineer("D-E"))
        p.resolve_issue("I1", "fixed", "D-E")
        self.assertEqual(p.get_issue("I1").status, IssueStatus.RESOLVED)

    def test_c1_the_rule_also_holds_when_a_file_is_loaded(self):
        p = self.project()
        p.add_decision(self.engineer("D-E"))
        p.resolve_issue("I1", "fixed", "D-E")
        data = p.to_dict()
        data["issues"][0]["decision_id"] = None
        with self.assertRaises(ValidationError):
            OracleProject.from_dict(data)

    def test_c2_an_assumed_value_cannot_be_relabelled_as_source_without_evidence_or_a_decision(self):
        p = make_project()
        target = Target.level("GF")
        p.set_value_status(ValueStatusRecord(target, "name", ValueStatus.ASSUMED))
        with self.assertRaises(ValidationError):
            p.set_value_status(ValueStatusRecord(target, "name", ValueStatus.SOURCE))
        with self.assertRaises(ValidationError):
            p.set_value_status(ValueStatusRecord(target, "name", ValueStatus.DERIVED))
        self.assertEqual(p.value_status_of(target, "name").status, ValueStatus.ASSUMED)

    def test_c3_saving_validates_so_a_state_load_would_refuse_is_never_written(self):
        import tempfile
        p = self.project()
        p.add_decision(self.engineer("D-E"))
        p.get_decision("D-E").source = DecisionSource.ORACLE                                   # an in-memory forgery
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "p.oracle.json"
            with self.assertRaises(ValidationError):
                p.save(target)
            self.assertFalse(target.exists())

    def test_level_keys_must_be_valid_and_name_exactly_one_level(self):
        b = BuildingModel("B", "B")
        b.add_level(Level("GF", "Ground", 0.0, key="GROUND"))
        with self.assertRaises(ValidationError):
            b.add_level(Level("L1", "First", 3000.0, key="GROUND"))                           # two levels for one key
        with self.assertRaises(ValidationError):
            b.add_level(Level("L2", "Second", 6000.0, key="not a key!"))
        b.add_level(Level("L1", "First", 3000.0, key="FLOOR:1"))
        self.assertEqual([l.key for l in b.levels], ["GROUND", "FLOOR:1"])


@tier("unit")
class MigrationFrom050(unittest.TestCase):
    def test_a_genuine_0_5_0_project_loads_and_gains_empty_structural_registries(self):
        old = json.loads((FIXTURES / "schema_0_5_0_project.json").read_text(encoding="utf-8"))
        self.assertEqual(old["schema_version"], "0.5.0")
        self.assertNotIn("structural_candidates", old)
        p = OracleProject.from_dict(old)
        self.assertEqual((p.schema_version, p.structural_candidates, p.structural_relationships), ("0.7.0", [], []))
        self.assertEqual(len(p.clarifications), 1)                                            # what was there is kept; nothing structural is invented
        self.assertEqual(OracleProject.from_json(p.to_json()).to_json(), p.to_json())

    def test_migration_refuses_a_field_the_old_version_cannot_have_and_does_not_touch_its_input(self):
        old = json.loads((FIXTURES / "schema_0_5_0_project.json").read_text(encoding="utf-8"))
        snapshot = json.dumps(old, sort_keys=True)
        OracleProject.from_dict(old)
        self.assertEqual(json.dumps(old, sort_keys=True), snapshot)
        bad = json.loads(snapshot)
        bad["structural_candidates"] = []
        with self.assertRaises(ValidationError):
            OracleProject.from_dict(bad)

    def test_future_versions_and_unknown_fields_are_refused(self):
        p = make_project()
        data = p.to_dict()
        data["schema_version"] = "0.8.0"
        with self.assertRaises(Exception):
            OracleProject.from_dict(data)


@tier("unit")
class MigrationFrom060(unittest.TestCase):
    def test_a_genuine_0_6_0_project_loads_and_its_structural_candidates_gain_no_invented_values(self):
        old = json.loads((FIXTURES / "schema_0_6_0_project.json").read_text(encoding="utf-8"))
        self.assertEqual(old["schema_version"], "0.6.0")
        self.assertTrue(old["structural_candidates"])
        self.assertTrue(all("proposed_attributes" not in c and "ga_group" not in c for c in old["structural_candidates"]))
        p = OracleProject.from_dict(old)
        self.assertEqual(p.schema_version, "0.7.0")
        self.assertEqual(len(p.structural_candidates), len(old["structural_candidates"]))
        self.assertTrue(all(c.proposed_attributes == {} and c.ga_group is None for c in p.structural_candidates))
        accepted = next(c for c in p.structural_candidates if c.status.value == "accepted")
        self.assertEqual(accepted.condition.value, "existing")                                # what was decided in 0.6.0 survives untouched
        self.assertEqual(OracleProject.from_json(p.to_json()).to_json(), p.to_json())
        data = p.to_dict()
        data["structural_surprise"] = []
        with self.assertRaises(ValidationError):
            OracleProject.from_dict(data)
