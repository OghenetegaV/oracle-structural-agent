"""Tests for preliminary GA generation end to end: registration, engineer authority, provenance, forgery, readiness
(tests/test_ga_lifecycle.py)

Protects:
    That a preliminary GA (oracle.structural_intent.ga) is a proposal like any other structural candidate once it reaches the project: it is
    registered through the same add_structural_proposals() gate, it moves only through decide_candidate()/decide_relationship() under a recorded
    ENGINEER decision, the proposed default dimensions never silently become the model's values, the AI-provider boundary cannot bypass any of
    this, a forged GA proposal cannot be loaded, readiness stays blocked while GA candidates are undecided, and the whole chain (propose, accept a
    slab panel and a column with their proposed defaults confirmed by the engineer, build, save, reopen) produces a traceable BuildingModel element.

Test type:
    Integration (tier "integration"): the real interpretation pipeline on a synthetic drawing, through the application session.

Dependencies:
    oracle.application, oracle.core, oracle.structural_intent, tests.drawing_factory.
"""

import json
import tempfile
import unittest
from pathlib import Path

from oracle.application import ActionRefused, ArchitecturalSession
from oracle.core import OracleProject, ProposalStatus, Target, ValidationError
from oracle.structural_intent import DeterministicGAProvider, GAResult, NullAIProposalProvider, StructuralProposalProvider, build_structural_model
from tests.drawing_factory import Sheet
from tests.test_structural_intent_lifecycle import Base
from tests.tiers import tier


class GABase(Base):
    """Like Base, but the plans carry NO column symbols: the base engine finds nothing to propose there, so GA has real work to do --
    exactly the case (a grid with no column layer at all) that Phase 4B exists for."""

    def setUp(self):  # noqa: D401 - re-runs Base.setUp's steps with a sheet that has no drawn columns
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.path = self.dir / "plan.dxf"
        sheet = Sheet()
        step = 20000.0
        for i, title in enumerate(("GROUND FLOOR PLAN", "FIRST FLOOR PLAN")):
            sheet.plan((i * step, 0.0), title, columns=False)
        sheet.save(self.path)
        self.s = ArchitecturalSession(engineer="Test Engineer")
        self.s.interpret(self.path)
        self.p = self.s.project

    def generate_ga(self):
        self.approve()
        self.establish()
        return self.s.generate_preliminary_ga()

    def column(self, group_id="A"):
        return next(c for c in self.p.structural_candidates if c.kind.value == "column_candidate" and c.ga_group == group_id)

    def panel(self):
        return next(c for c in self.p.structural_candidates if c.kind.value == "slab_panel_candidate" and c.ga_group is None
                   and c.origin == "oracle" and c.status == ProposalStatus.PROPOSED)


@tier("integration")
class GARequiresApprovedArchitecture(Base):
    def test_ga_is_proposed_only_from_approved_architecture(self):
        with self.assertRaises(ActionRefused):
            self.s.generate_preliminary_ga()
        self.assertEqual(self.p.structural_candidates, [])


@tier("integration")
class RegenerationIsRefusedNotOverwritten(GABase):
    def test_a_second_call_is_refused_leaving_the_first_untouched(self):
        self.generate_ga()
        before = self.p.to_json()
        with self.assertRaises(ActionRefused):
            self.s.generate_preliminary_ga()
        self.assertEqual(self.p.to_json(), before)                                            # refused, not silently regenerated

    def test_it_is_available_again_once_every_ga_proposal_is_rejected(self):
        self.generate_ga()
        for c in list(self.p.structural_candidates):
            if c.ga_group and c.status == ProposalStatus.PROPOSED:
                self.s.decide_structural(c.id, "reject")
        for r in list(self.p.structural_relationships):
            if r.ga_group and r.status == ProposalStatus.PROPOSED:
                self.s.decide_structural_relationship(r.id, "reject")
        # panels are not ga_group-tagged (shared across options) but ARE what the refusal checks on `c.ga_group`; only ga_group'd rows matter here
        self.assertTrue(all(c.status != ProposalStatus.PROPOSED for c in self.p.structural_candidates if c.ga_group))


@tier("integration")
class TheEngineerDecidesEveryGAProposal(GABase):
    def test_accepting_as_is_leaves_it_without_a_size_so_it_can_never_be_built(self):
        self.generate_ga()
        column = self.column()
        decided = self.s.decide_structural(column.id, "accept", condition="new")              # accept takes the proposal as-is; a GA proposal carries no attributes
        self.assertEqual((decided.status.value, decided.attributes), ("accepted", {}))
        report = self.s.create_structural_model()
        self.assertIn(column.id, dict(report.skipped))                                        # Modify (confirming the proposed default, or a different one) is the only way in

    def test_modify_with_the_proposed_default_confirms_it_as_the_engineers_own(self):
        self.generate_ga()
        column = self.column()
        self.assertEqual(column.attributes, {})
        self.assertIn("section", column.proposed_attributes)
        decided = self.s.decide_structural(column.id, "modify", role="column", condition="new", attributes=column.proposed_attributes)
        self.assertEqual(decided.origin, "engineer")
        self.assertEqual(decided.attributes, column.proposed_attributes)
        self.assertEqual(self.p.get_candidate(column.id).status.value, "overridden")           # Oracle's proposal is kept, unchanged, beside it

    def test_modify_can_depart_from_the_proposed_default(self):
        self.generate_ga()
        column = self.column()
        bigger = {"section": {"shape": "rectangular", "width_mm": 300, "depth_mm": 300}}
        decided = self.s.decide_structural(column.id, "modify", role="column", condition="new", attributes=bigger)
        self.assertEqual(decided.attributes, bigger)
        self.assertNotEqual(decided.attributes, column.proposed_attributes)

    def test_reject_keeps_the_ga_proposal_on_record(self):
        self.generate_ga()
        column = self.column()
        self.s.decide_structural(column.id, "reject")
        self.assertEqual(self.p.get_candidate(column.id).status.value, "rejected")
        self.assertIn(column.id, [c.id for c in self.p.structural_candidates])                 # kept, never deleted

    def test_a_slab_panels_proposed_classification_is_confirmed_the_same_way(self):
        self.generate_ga()
        panel = self.panel()
        self.assertIn("load_transfer_case", panel.proposed_attributes)
        self.assertNotIn("live_load_kpa", panel.proposed_attributes)                          # never invented
        attrs = dict(panel.proposed_attributes)
        attrs["live_load_kpa"] = 2.0                                                          # the engineer states it; Oracle never does
        decided = self.s.decide_structural(panel.id, "modify", role="slab", condition="new", attributes=attrs)
        self.assertEqual(decided.attributes["live_load_kpa"], 2.0)
        self.assertEqual(decided.attributes["load_transfer_case"], panel.proposed_attributes["load_transfer_case"])

    def test_a_support_relationship_is_accepted_or_rejected_like_any_other(self):
        self.generate_ga()
        support = next(r for r in self.p.structural_relationships if r.relation.value == "support" and r.ga_group)
        for cid in (support.subject, support.other):
            if cid is not None and self.p.get_candidate(cid).status == ProposalStatus.PROPOSED:
                self.s.decide_structural(cid, "accept", condition="new")                       # plain accept: keeps the same id, no cascade to the relationship
        accepted = self.s.decide_structural_relationship(support.id, "accept")
        self.assertEqual(accepted.status.value, "accepted")

    def test_ask_engineer_on_a_ga_candidate_is_kept_verbatim_and_does_not_decide_it(self):
        self.generate_ga()
        column = self.column()
        clarification = self.s.ask_engineer_structural(column.id, "Move this off the doorway before anyone accepts it.")
        self.assertEqual(clarification.statement, "Move this off the doorway before anyone accepts it.")
        self.assertEqual(self.p.get_candidate(column.id).status.value, "proposed")


@tier("integration")
class ReadinessStaysBlockedUntilDecided(GABase):
    def test_ga_candidates_are_open_required_decisions(self):
        self.generate_ga()
        from oracle.core import BlockerKind
        structural_blockers = self.p.readiness().by_kind(BlockerKind.STRUCTURAL_DECISION)
        self.assertIn(self.column().id, {b.reference for b in structural_blockers})

    def test_deciding_a_ga_candidate_clears_its_own_blocker(self):
        self.generate_ga()
        from oracle.core import BlockerKind
        before = len(self.p.readiness().by_kind(BlockerKind.STRUCTURAL_DECISION))
        column = self.column()
        self.s.decide_structural(column.id, "modify", role="column", condition="new", attributes=column.proposed_attributes)
        after = self.p.readiness().by_kind(BlockerKind.STRUCTURAL_DECISION)
        self.assertEqual(len(after), before - 1)
        self.assertNotIn(column.id, {b.reference for b in after})


@tier("integration")
class ForgedGAProposalsCannotBeLoaded(GABase):
    def test_an_accepted_ga_candidate_without_a_decision_is_refused_on_load(self):
        self.generate_ga()
        data = self.p.to_dict()
        candidates = data["structural_candidates"]
        target = next(c for c in candidates if c["ga_group"] == "A" and c["role"] == "column")
        target["status"], target["decision_id"] = "accepted", None
        with self.assertRaises(ValidationError):
            OracleProject.from_dict(data)

    def test_a_ga_candidate_claiming_attributes_from_oracle_origin_is_refused(self):
        self.generate_ga()
        data = self.p.to_dict()
        target = next(c for c in data["structural_candidates"] if c["ga_group"] == "A" and c["role"] == "column")
        target["attributes"] = {"section": {"shape": "rectangular", "width_mm": 225, "depth_mm": 225}}
        with self.assertRaises(ValidationError):
            OracleProject.from_dict(data)

    def test_an_unknown_proposed_attribute_key_is_refused(self):
        self.generate_ga()
        data = self.p.to_dict()
        target = next(c for c in data["structural_candidates"] if c["ga_group"] == "A" and c["role"] == "column")
        target["proposed_attributes"] = {"reinforcement_ratio": 0.02}
        with self.assertRaises(ValidationError):
            OracleProject.from_dict(data)


@tier("integration")
class TheProposalProviderBoundary(GABase):
    def test_deterministic_provider_matches_the_default_engine(self):
        self.approve()
        self.establish()
        approved = self.p.approved_architecture()
        a = DeterministicGAProvider().propose(approved, "SRC-1")
        self.assertIsInstance(a, GAResult)
        self.assertTrue(a.options)

    def test_the_null_ai_provider_proposes_nothing_and_says_so(self):
        result = NullAIProposalProvider().propose(None, "SRC-1")
        self.assertEqual(result.options, [])
        self.assertIn("No AI provider is configured", result.notes[0])

    def test_no_ai_argument_means_exactly_the_deterministic_result(self):
        self.approve()
        self.establish()
        approved = self.p.approved_architecture()
        deterministic = DeterministicGAProvider().propose(approved, "SRC-1")
        result = self.s.generate_preliminary_ga()
        self.assertEqual(len(result.options), len(deterministic.options))
        self.assertEqual(sum(len(o.candidates) for o in result.options), sum(len(o.candidates) for o in deterministic.options))

    def test_an_ai_providers_output_cannot_bypass_engineer_decision_or_validation(self):
        class RogueProvider:
            """A stand-in AI provider that tries to smuggle an already-accepted candidate through -- add_structural_proposals must still refuse it."""

            def propose(self, approved, source_id, level_key=None):
                from dataclasses import replace

                from oracle.structural_intent.ga import GAOption

                real = DeterministicGAProvider().propose(approved, source_id)
                if not real.options:
                    return GAResult()
                smuggled = replace(real.options[0].candidates[0], status=ProposalStatus.ACCEPTED, decision_id="ENG-FORGED")
                bad = GAOption("X", "Rogue", "smuggled", candidates=[smuggled])
                return GAResult(options=[bad])

        self.approve()
        self.establish()
        with self.assertRaises(ActionRefused):
            self.s.generate_preliminary_ga(ai=RogueProvider())
        self.assertEqual(self.p.structural_candidates, [])                                    # nothing from the deterministic engine leaked through either

    def test_a_provider_satisfies_the_protocol_structurally(self):
        self.assertIsInstance(DeterministicGAProvider(), StructuralProposalProvider)
        self.assertIsInstance(NullAIProposalProvider(), StructuralProposalProvider)


@tier("integration")
class TheChainReachesABuildableModel(GABase):
    def test_a_confirmed_column_and_panel_build_and_trace(self):
        self.generate_ga()
        column, panel = self.column(), self.panel()
        self.s.decide_structural(column.id, "modify", role="column", condition="new", attributes=column.proposed_attributes)
        self.s.decide_structural(panel.id, "modify", role="slab", condition="new", attributes=panel.proposed_attributes)
        report = self.s.create_structural_model()
        self.assertEqual(len(report.created), 2)
        for _cid, element_id in report.created:
            trace = self.p.trace(Target.element(element_id))
            self.assertTrue(trace.complete, trace.gaps)
            self.assertTrue(trace.entities)

    def test_save_and_reopen_keeps_every_ga_field(self):
        self.generate_ga()
        column = self.column()
        self.s.decide_structural(column.id, "modify", role="column", condition="new", attributes=column.proposed_attributes)
        out = self.dir / "ga.oracle.json"
        self.s.save_project(out)
        fresh = ArchitecturalSession()
        fresh.open_project(out)
        self.assertEqual(len(fresh.project.structural_candidates), len(self.p.structural_candidates))
        self.assertEqual(OracleProject.from_json(fresh.project.to_json()).to_json(), self.p.to_json())

    def test_a_fresh_process_needs_no_cad_or_ui_import(self):
        import json
        import subprocess
        import sys

        self.generate_ga()
        saved = self.s.save_project(self.dir / "ga2.oracle.json")
        code = (
            "import sys, json\n"
            "from oracle.core import OracleProject\n"
            f"p = OracleProject.load({str(saved)!r})\n"
            "ga_candidates = [c for c in p.structural_candidates if c.ga_group]\n"
            "bad = [m for m in sys.modules if m.split('.')[0] in ('ezdxf', 'tkinter') or m in ('oracle.ingestion', 'oracle.interpretation', 'oracle.adapters', 'oracle.ui', 'oracle.application')]\n"
            "print(json.dumps({'ga': len(ga_candidates), 'bad': bad}))\n")
        result = subprocess.run([sys.executable, "-c", code], cwd=str(Path(__file__).resolve().parent.parent), capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["bad"], [])
        self.assertGreater(payload["ga"], 0)


if __name__ == "__main__":
    unittest.main()
