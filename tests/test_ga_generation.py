"""Tests for preliminary GA generation: slab classification, column sites, two options, defaults (tests/test_ga_generation.py)

Protects:
    Phase 4B's reasoning core: the nine two-way slab cases, one-way direction and cantilever detection are read mechanically from edge continuity
    and aspect ratio, never invented; column sites are proposed only at wall intersections, grid crossings near something drawn, or a pre-existing
    reading (never in empty space, never re-proposing a column the base engine already found); two genuinely different options are produced when the
    geometry supports it, and honestly reduced to one, with a note, when it does not; support conditions (pinned at a run's end, fixed at an
    intermediate column) follow from position along a beam line; and the pinned default dimensions (225x225 columns, 225x450/225x300 beams, 150 mm
    slabs) are proposed, never asserted as SOURCE, and never on an Oracle-origin candidate's `attributes`.

Test type:
    Unit (tier "unit"): hand-built approved projections; no drawing files.

Dependencies:
    oracle.structural_intent.ga, oracle.core.structural.
"""

import unittest

from oracle.core import CandidateKind, ProposalStatus, RelationKind
from oracle.core.structural import ATTRIBUTE_KEYS, EvidenceRef, LOAD_TRANSFER_CASES, ValidationError, check_proposed_attributes
from oracle.structural_intent.ga import (
    DEFAULT_BEAM_SECTION, DEFAULT_COLUMN_SECTION, DEFAULT_ROOF_BEAM_SECTION, DEFAULT_SLAB_THICKNESS_MM, GAResult, _classify_panel, generate_ga_options,
)
from tests.test_structural_intent_unit import approved, level, obs, plan
from tests.test_wall_and_grid_geometry import axis, wall
from tests.tiers import tier


def grid(cols: int, rows: int, spacing: float = 6000.0, view="VIEW-01") -> list:
    """A regular cols x rows grid, labelled 1..cols and A..Z."""
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    out = []
    x1, y1 = (cols - 1) * spacing, (rows - 1) * spacing
    for i in range(cols):
        x = i * spacing
        out.append(axis(f"G{i}", view, str(i + 1), x, -500, x, y1 + 500))
    for j in range(rows):
        y = j * spacing
        out.append(axis(f"G{100 + j}", view, letters[j], -500, y, x1 + 500, y))
    return out


def perimeter_walls(cols: int, rows: int, spacing: float = 6000.0, thickness: float = 225.0, view="VIEW-01") -> list:
    x1, y1 = (cols - 1) * spacing, (rows - 1) * spacing
    return [
        wall("PW1", view, -thickness / 2, -thickness / 2, x1 + thickness / 2, thickness / 2),
        wall("PW2", view, -thickness / 2, y1 - thickness / 2, x1 + thickness / 2, y1 + thickness / 2),
        wall("PW3", view, -thickness / 2, -thickness / 2, thickness / 2, y1 + thickness / 2),
        wall("PW4", view, x1 - thickness / 2, -thickness / 2, x1 + thickness / 2, y1 + thickness / 2),
    ]


@tier("unit")
class SlabPanelClassification(unittest.TestCase):
    """The nine two-way cases, from the panel's own extents and which edges are continuous. Lengths in mm; a "short" edge is one whose OWN
    length is the shorter of the panel's two edge-lengths (see oracle.structural_intent.ga._classify_panel)."""

    def test_all_four_continuous_is_interior_panel(self):
        self.assertEqual(_classify_panel(6000, 8000, True, True, True, True), ("interior_panel", None))

    def test_one_short_edge_discontinuous(self):
        # lx=6000 < ly=8000: short edges are the y0/y1 pair (cont_y0/cont_y1)
        self.assertEqual(_classify_panel(6000, 8000, True, True, False, True), ("one_short_edge_discontinuous", None))

    def test_one_long_edge_discontinuous(self):
        self.assertEqual(_classify_panel(6000, 8000, False, True, True, True), ("one_long_edge_discontinuous", None))

    def test_two_adjacent_edges_discontinuous(self):
        self.assertEqual(_classify_panel(6000, 8000, False, True, False, True), ("two_adjacent_edges_discontinuous", None))

    def test_two_short_edges_discontinuous(self):
        self.assertEqual(_classify_panel(6000, 8000, True, True, False, False), ("two_short_edges_discontinuous", None))

    def test_two_long_edges_discontinuous(self):
        self.assertEqual(_classify_panel(6000, 8000, False, False, True, True), ("two_long_edges_discontinuous", None))

    def test_one_long_edge_continuous(self):
        self.assertEqual(_classify_panel(6000, 8000, True, False, False, False), ("one_long_edge_continuous", None))

    def test_one_short_edge_continuous(self):
        self.assertEqual(_classify_panel(6000, 8000, False, False, True, False), ("one_short_edge_continuous", None))

    def test_four_edges_discontinuous(self):
        self.assertEqual(_classify_panel(6000, 8000, False, False, False, False), ("four_edges_discontinuous", None))

    def test_classification_is_symmetric_in_which_dimension_is_short(self):
        a = _classify_panel(6000, 8000, True, True, False, True)                 # lx short
        b = _classify_panel(8000, 6000, False, True, True, True)                 # ly short, same physical edges relabelled
        self.assertEqual(a[0], b[0])

    def test_a_panel_twice_as_long_one_way_is_one_way_not_two_way(self):
        case, direction = _classify_panel(4000, 8000, True, True, True, True)
        self.assertEqual((case, direction), ("one_way", 0.0))                    # spans the SHORT direction (x)
        case, direction = _classify_panel(8000, 4000, True, True, True, True)
        self.assertEqual((case, direction), ("one_way", 90.0))

    def test_a_degenerate_panel_is_unclassified_not_a_crash(self):
        self.assertEqual(_classify_panel(0, 8000, True, True, True, True), ("unclassified", None))

    def test_every_case_name_is_in_the_shared_vocabulary(self):
        for case in ("interior_panel", "one_short_edge_discontinuous", "one_long_edge_discontinuous", "two_adjacent_edges_discontinuous",
                    "two_short_edges_discontinuous", "two_long_edges_discontinuous", "one_long_edge_continuous", "one_short_edge_continuous",
                    "four_edges_discontinuous", "one_way", "cantilever", "unclassified"):
            self.assertIn(case, LOAD_TRANSFER_CASES)


@tier("unit")
class TheEngineSynthesisesAFramingScheme(unittest.TestCase):
    def test_a_regular_grid_with_perimeter_walls_gets_a_column_at_every_crossing_in_option_a(self):
        views = [plan("VIEW-01", "GROUND")]
        observations = grid(4, 3) + perimeter_walls(4, 3)
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        self.assertEqual(len(result.options), 1)                                 # a small grid: both options land on the same points (see below)
        a = result.options[0]
        self.assertEqual(len([c for c in a.candidates if c.role == "column"]), 4 * 3)   # every crossing of a 4x3 grid

    def test_a_large_grid_produces_two_genuinely_different_options(self):
        views = [plan("VIEW-01", "GROUND")]
        observations = grid(7, 6, spacing=4000.0) + perimeter_walls(7, 6, spacing=4000.0)
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        self.assertEqual(len(result.options), 2)
        a, b = result.options
        a_cols = len([c for c in a.candidates if c.role == "column"])
        b_cols = len([c for c in b.candidates if c.role == "column"])
        self.assertGreater(a_cols, b_cols)                                       # Option A: more columns, shorter spans
        self.assertGreaterEqual(a_cols, 7 * 6)                                   # every crossing
        self.assertLess(b_cols, a_cols)

    def test_a_column_is_never_proposed_away_from_anything_drawn(self):
        views = [plan("VIEW-01", "GROUND")]
        # a grid with one crossing far from any wall or the perimeter
        observations = [axis("G1", "VIEW-01", "1", 0, -500, 0, 20000), axis("G2", "VIEW-01", "2", 30000, -500, 30000, 20000),
                        axis("GA", "VIEW-01", "A", -500, 0, 30500, 0), axis("GB", "VIEW-01", "B", -500, 20000, 30500, 20000),
                        wall("W1", "VIEW-01", -112, -112, 30112, 112), wall("W2", "VIEW-01", -112, 19888, 30112, 20112),
                        wall("W3", "VIEW-01", -112, -112, 112, 20112), wall("W4", "VIEW-01", 29888, -112, 30112, 20112)]
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        sites_xy = {c.geometry_mm[0] for o in result.options for c in o.candidates if c.role == "column"}
        self.assertTrue(all(x in (0.0, 30000.0) or y in (0.0, 20000.0) for x, y in sites_xy))   # only the perimeter crossings (no mid-span wall)

    def test_too_few_points_is_explained_not_forced(self):
        views = [plan("VIEW-01", "GROUND")]
        observations = [wall("W1", "VIEW-01", 0, 0, 3000, 225)]                  # one short wall: nowhere near enough to frame a building
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        self.assertEqual(result.options, [])
        self.assertTrue(any("too few" in n for n in result.notes))

    def test_no_footprint_is_explained_not_forced(self):
        views = [plan("VIEW-01", "GROUND")]
        result = generate_ga_options(approved(views, [], levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        self.assertEqual(result.options, [])
        self.assertTrue(any("no external wall" in n for n in result.notes))

    def test_an_already_proposed_column_is_reused_not_reproposed(self):
        views = [plan("VIEW-01", "GROUND")]
        observations = grid(4, 3) + perimeter_walls(4, 3)
        existing = {"GROUND": [("SC-EXISTING", (0.0, 0.0), (EvidenceRef("observation", "PW1", "measured"),))]}
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1", existing_columns=existing)
        a = result.options[0]
        ids_at_origin = [c.id for c in a.candidates if c.role == "column" and c.geometry_mm[0] == (0.0, 0.0)]
        self.assertEqual(ids_at_origin, [])                                      # no NEW candidate at a point already covered
        self.assertIn("already proposed from the drawing are reused", a.assumptions[0])
        supports = [r for r in a.relationships if r.relation == RelationKind.SUPPORT and r.other == "SC-EXISTING"]
        self.assertTrue(supports)                                                # a beam still connects to the pre-existing column by its own id

    def test_every_ga_candidate_is_a_lower_confidence_synthesised_proposal(self):
        views = [plan("VIEW-01", "GROUND")]
        observations = grid(4, 3) + perimeter_walls(4, 3)
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        for c in result.options[0].candidates:
            self.assertLess(c.confidence, 0.5)
            self.assertEqual(c.origin, "oracle")
            self.assertEqual(c.status, ProposalStatus.PROPOSED)
            self.assertIn("synthesised" if c.role == "column" else "No size is confirmed", c.reason)

    def test_support_conditions_are_pinned_at_the_end_and_fixed_in_the_middle(self):
        views = [plan("VIEW-01", "GROUND")]
        observations = grid(4, 1) + perimeter_walls(4, 1)
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        supports = [r for o in result.options for r in o.relationships if r.relation == RelationKind.SUPPORT]
        self.assertIn("pinned", {r.subtype for r in supports})
        self.assertIn("fixed", {r.subtype for r in supports})
        for r in supports:
            self.assertIn(r.subtype, ("pinned", "fixed"))
            self.assertFalse(r.required)                                         # informational: reviewable, never blocking on its own

    def test_default_dimensions_are_proposed_never_committed_and_match_the_brief(self):
        self.assertEqual(DEFAULT_COLUMN_SECTION, {"shape": "rectangular", "width_mm": 225.0, "depth_mm": 225.0})
        self.assertEqual(DEFAULT_BEAM_SECTION, {"shape": "rectangular", "width_mm": 225.0, "depth_mm": 450.0})
        self.assertEqual(DEFAULT_ROOF_BEAM_SECTION, {"shape": "rectangular", "width_mm": 225.0, "depth_mm": 300.0})
        self.assertEqual(DEFAULT_SLAB_THICKNESS_MM, 150.0)
        views = [plan("VIEW-01", "GROUND")]
        observations = grid(4, 3) + perimeter_walls(4, 3)
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        for c in result.options[0].candidates:
            self.assertEqual(c.attributes, {})                                   # never SOURCE, never committed
            self.assertIn("section", c.proposed_attributes)

    def test_a_roof_level_gets_the_roof_beam_default(self):
        views = [plan("VIEW-01", "GROUND", frame="building"), plan("VIEW-02", "GROUND", frame="building")]
        views[1] = type(views[1])(views[1].id, views[1].kind, "ROOF PLAN", views[1].level_id, views[1].level_key, views[1].variant,
                                  views[1].confidence, views[1].frame, views[1].bbox_mm)
        observations = grid(4, 3) + perimeter_walls(4, 3, view="VIEW-02")
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        beams = [c for c in result.options[0].candidates if c.role == "beam"]
        self.assertTrue(beams)
        self.assertEqual({tuple(sorted(b.proposed_attributes["section"].items())) for b in beams},
                         {tuple(sorted(DEFAULT_ROOF_BEAM_SECTION.items()))})

    def test_slab_panels_are_shared_across_options_not_duplicated_per_option(self):
        views = [plan("VIEW-01", "GROUND")]
        observations = grid(7, 6, spacing=4000.0) + perimeter_walls(7, 6, spacing=4000.0)
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        self.assertEqual(len(result.options), 2)
        self.assertTrue(result.panels)
        self.assertTrue(all(c.ga_group is None for c in result.panels))

    def test_no_live_or_dead_load_is_ever_proposed(self):
        views = [plan("VIEW-01", "GROUND")]
        observations = grid(4, 3) + perimeter_walls(4, 3)
        result = generate_ga_options(approved(views, observations, levels=(level(0, "GROUND", "Ground"),)), "SRC-1")
        for panel in result.panels:
            self.assertNotIn("live_load_kpa", panel.proposed_attributes)
            self.assertNotIn("dead_load_kpa", panel.proposed_attributes)
            self.assertIn("no live load or additional dead load is proposed", panel.reason)


@tier("unit")
class ProposedAttributesAreValidatedAndKeptApartFromCommitted(unittest.TestCase):
    def test_the_engineer_may_commit_any_key_oracle_may_propose(self):
        self.assertEqual(set(ATTRIBUTE_KEYS), {"section", "thickness_mm", "material", "load_bearing", "designation", "load_transfer_case",
                                                "load_direction_deg", "live_load_kpa", "dead_load_kpa", "support_condition"})

    def test_check_proposed_attributes_accepts_a_slab_classification(self):
        clean = check_proposed_attributes({"thickness_mm": 150.0, "load_transfer_case": "interior_panel", "load_direction_deg": 90.0})
        self.assertEqual(clean["load_transfer_case"], "interior_panel")

    def test_check_proposed_attributes_refuses_an_unknown_case(self):
        with self.assertRaises(ValidationError):
            check_proposed_attributes({"load_transfer_case": "diagonal_panel"})

    def test_check_proposed_attributes_refuses_a_bad_direction_or_negative_load(self):
        with self.assertRaises(ValidationError):
            check_proposed_attributes({"load_direction_deg": 400.0})
        with self.assertRaises(ValidationError):
            check_proposed_attributes({"live_load_kpa": -1.0})

    def test_support_condition_vocabulary_is_pinned_fixed_unknown(self):
        check_proposed_attributes({"support_condition": "pinned"})
        check_proposed_attributes({"support_condition": "fixed"})
        with self.assertRaises(ValidationError):
            check_proposed_attributes({"support_condition": "roller"})


if __name__ == "__main__":
    unittest.main()
