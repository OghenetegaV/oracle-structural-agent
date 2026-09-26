"""Tests for the observation recognizer abstraction, and that stair/handrail linework is never proposed
(tests/test_observation_recognizers.py)

Protects:
    That oracle.interpretation.recognizers is a real seam (ObservationRecognizer, a default recognizer list, an AI
    recognizer that is null unless the caller supplies one) rather than a hard-wired call to plan_observations, and
    that nothing here is ever auto-accepted: every proposal returned is the same PROPOSED ObservationSpec the rest of
    Oracle already reviews. Also protects the engineer's explicit instruction that stair and handrail LINEWORK
    carries no structural reading worth proposing: a "STAIR"/"STAIRS"/"STAIRCASE" text label with its enclosure is
    still observed (that is a labelled space, not linework), but raw lines on a stair or handrail layer are not
    observed at all, in any form.

Test type:
    Unit (tier "unit"): plain drawn entities, no drawing files, no AI/network dependency.

Dependencies:
    oracle.interpretation.recognizers, oracle.interpretation.observations, oracle.ingestion.drawing.
"""

import unittest
from dataclasses import dataclass

from oracle.core import ValueStatus
from oracle.ingestion.drawing import DrawnEntity
from oracle.interpretation.observations import ObservationSpec, plan_observations
from oracle.interpretation.recognizers import AIObservationRecognizer, DeterministicRecognizer, NullAIRecognizer, default_recognizers, recognize_plan
from tests.tiers import tier


def line(i, x1, y1, x2, y2, layer="A-WALL"):
    return DrawnEntity(f"E{i}", "LINE", layer, (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)), ((x1, y1), (x2, y2)))


@dataclass
class _Region:
    geometry: list
    texts: list = None

    def __post_init__(self):
        self.texts = self.texts or []


@tier("unit")
class StairAndHandrailLineworkIsNeverProposed(unittest.TestCase):
    def test_lines_on_a_stair_layer_produce_no_observation_at_all(self):
        treads = [line(i, 0, i * 280, 1200, i * 280, layer="S-STRS") for i in range(8)]
        region = _Region(geometry=treads)
        found = plan_observations(region, {"S-STRS": "stair"}, {"S-STRS": 0.8}, 1.0, plan=True)
        self.assertEqual(found, [])

    def test_lines_on_a_handrail_layer_produce_no_observation_at_all(self):
        rails = [line(i, 0, i * 900, 3000, i * 900, layer="A-FLOR-HRAL") for i in range(4)]
        region = _Region(geometry=rails)
        found = plan_observations(region, {"A-FLOR-HRAL": "handrail"}, {"A-FLOR-HRAL": 0.9}, 1.0, plan=True)
        self.assertEqual(found, [])

    def test_other_layers_in_the_same_region_are_unaffected(self):
        treads = [line(i, 0, i * 280, 1200, i * 280, layer="S-STRS") for i in range(8)]
        walls = [line(100, 0, 0, 5000, 0), line(101, 0, 225, 5000, 225)]
        region = _Region(geometry=treads + walls)
        found = plan_observations(region, {"S-STRS": "stair", "A-WALL": "wall"}, {"S-STRS": 0.8, "A-WALL": 0.9}, 1.0, plan=True)
        self.assertTrue(found)
        self.assertEqual({o.kind for o in found}, {"wall", "wall_segment"})                        # the stair layer produced nothing; the wall layer is untouched

    def test_a_stair_text_label_is_still_observed_it_is_not_linework(self):
        label = DrawnEntity("T1", "TEXT", "A-ANNO-TEXT", (500, 500, 500, 500), ((500, 500),), text="STAIR")
        region = _Region(geometry=[], texts=[label])
        found = plan_observations(region, {}, {}, 1.0, plan=True)
        self.assertEqual([o.kind for o in found], ["stair"])                                      # a labelled space, kept; not affected by the linework removal


@tier("unit")
class TheRecognizerAbstractionIsReal(unittest.TestCase):
    def test_the_default_recognizer_list_runs_deterministic_rules_and_no_ai_by_default(self):
        recognizers = default_recognizers()
        self.assertEqual([type(r) for r in recognizers], [DeterministicRecognizer, NullAIRecognizer])

    def test_null_ai_recognizer_always_proposes_nothing(self):
        region = _Region(geometry=[line(1, 0, 0, 5000, 0), line(2, 0, 225, 5000, 225)])
        self.assertEqual(NullAIRecognizer().propose(region, {"A-WALL": "wall"}, {"A-WALL": 0.8}, 1.0, plan=True), [])

    def test_recognize_plan_concatenates_every_recognizers_proposals(self):
        region = _Region(geometry=[])

        class Extra:
            def propose(self, region, layer_class, layer_conf, unit_factor, *, plan=False):
                return [ObservationSpec("wall", ValueStatus.SOURCE, 0.5, None, ["X"], [], False, None, 1, None, [])]

        found = recognize_plan(region, {}, {}, 1.0, plan=True, recognizers=[DeterministicRecognizer(), Extra()])
        self.assertEqual([o.kind for o in found], ["wall"])                                        # a plugged-in recognizer's proposals are not dropped

    def test_a_recognizers_proposal_is_a_spec_not_a_recorded_or_accepted_observation(self):
        class Enthusiastic:
            def propose(self, region, layer_class, layer_conf, unit_factor, *, plan=False):
                return [ObservationSpec("column_symbol", ValueStatus.INFERRED, 0.99, None, ["X"], [], True, None, 1, None, [])]

        found = recognize_plan(_Region(geometry=[]), {}, {}, 1.0, plan=True, recognizers=[Enthusiastic()])
        self.assertEqual(len(found), 1)
        self.assertIsInstance(found[0], ObservationSpec)

    def test_an_ai_recognizer_is_only_used_when_the_caller_supplies_one(self):
        class AlwaysColumn:
            def propose(self, region, layer_class, layer_conf, unit_factor, *, plan=False):
                return [ObservationSpec("column_symbol", ValueStatus.INFERRED, 0.6, None, ["X"], [], True, None, 1, None, [])]

        self.assertIsInstance(default_recognizers()[-1], NullAIRecognizer)
        self.assertIsInstance(default_recognizers(ai=AlwaysColumn())[-1], AlwaysColumn)
        self.assertIsInstance(NullAIRecognizer(), AIObservationRecognizer)                         # structural typing: no inheritance required


if __name__ == "__main__":
    unittest.main()
