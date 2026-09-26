"""Tests for measured walls and grid axes, and for what the structural engine does with them (tests/test_wall_and_grid_geometry.py)

Protects:
    Pairing parallel wall lines into wall segments (rectangle, thickness, length; the rules stated in oracle.interpretation.structure_geometry), reading grid
    axes with their labels, and the structural engine's use of both: proposals that say WHERE they are in the drawing's own grid names, wall proposals that
    lean structural or partition for stated cues (never as fact), a squat square block offered as a column beside a wall reading, walls with no cue
    informational (not a required decision), MEASURED evidence as its own honest kind (never called exact, never called aggregated), and a bulk decision
    that is one recorded engineer decision per proposal.

Test type:
    Unit (tier "unit"): plain drawn entities and hand-built approved architecture; no drawing files.

Dependencies:
    oracle.interpretation.structure_geometry, oracle.structural_intent.generate, oracle.ingestion.drawing.
"""

import unittest

from oracle.core import CandidateKind
from oracle.core.approved import ApprovedObservation
from oracle.core.structural import EvidenceRef, MEASURED
from oracle.ingestion.drawing import DrawnEntity
from oracle.interpretation.structure_geometry import grid_axes, wall_segments
from oracle.structural_intent.generate import propose
from tests.test_structural_intent_unit import TWO_LEVELS, approved, obs
from tests.tiers import tier


def line(i, x1, y1, x2, y2, layer="A-WALL"):
    return DrawnEntity(f"E{i}", "LINE", layer, (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)), ((x1, y1), (x2, y2)))


def text(i, s, x, y, layer="S-GRID-IDEN"):
    return DrawnEntity(f"T{i}", "TEXT", layer, (x, y, x, y), ((x, y),), text=s, height=900.0)


def wall(oid, view, x0, y0, x1, y1, count=2, confidence=0.8):
    return ApprovedObservation(oid, view, "wall_segment", None, count, True, ((x0, y0), (x1, y0), (x1, y1), (x0, y1)), "building", confidence, "inferred")


def axis(oid, view, label, x1, y1, x2, y2):
    return ApprovedObservation(oid, view, "grid_axis", label, 1, False, ((x1, y1), (x2, y2)), "building", 0.9, "source")


@tier("unit")
class WallsAreMeasuredFromParallelLines(unittest.TestCase):
    def test_two_parallel_lines_a_wall_thickness_apart_are_one_wall(self):
        found = wall_segments([line(1, 0, 0, 3000, 0), line(2, 0, 225, 3000, 225)], 1.0)
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0].axis, round(found[0].thickness), round(found[0].length), found[0].box), ("h", 225, 3000, (0, 0, 3000, 225)))
        self.assertEqual(set(found[0].entity_ids), {"E1", "E2"})                                # it keeps the lines it was measured from

    def test_a_vertical_wall_is_found_the_same_way(self):
        found = wall_segments([line(1, 0, 0, 0, 4000), line(2, 300, 0, 300, 4000)], 1.0)
        self.assertEqual((found[0].axis, round(found[0].thickness), round(found[0].length)), ("v", 300, 4000))

    def test_lines_too_far_apart_or_too_close_or_barely_overlapping_are_not_a_wall(self):
        self.assertEqual(wall_segments([line(1, 0, 0, 3000, 0), line(2, 0, 2000, 3000, 2000)], 1.0), [])       # a room, not a wall
        self.assertEqual(wall_segments([line(1, 0, 0, 3000, 0), line(2, 0, 40, 3000, 40)], 1.0), [])           # a doubled line
        self.assertEqual(wall_segments([line(1, 0, 0, 3000, 0), line(2, 2900, 225, 6000, 225)], 1.0), [])      # they hardly face each other

    def test_a_line_between_two_others_means_the_outer_pair_is_not_a_wall(self):
        found = wall_segments([line(1, 0, 0, 3000, 0), line(2, 0, 200, 3000, 200), line(3, 0, 400, 3000, 400)], 1.0)
        self.assertEqual([round(f.thickness) for f in found], [200, 200])                       # never the outer pair across the middle line

    def test_a_wall_drawn_in_pieces_is_one_wall_and_diagonals_are_ignored(self):
        found = wall_segments([line(1, 0, 0, 1500, 0), line(2, 1500, 0, 3000, 0), line(3, 0, 225, 3000, 225), line(4, 0, 0, 3000, 3000)], 1.0)
        self.assertEqual((len(found), round(found[0].length)), (1, 3000))

    def test_a_squat_block_drawn_as_a_rectangle_is_found_once(self):
        found = wall_segments([line(1, 0, 0, 225, 0), line(2, 225, 0, 225, 225), line(3, 225, 225, 0, 225), line(4, 0, 225, 0, 0)], 1.0)
        self.assertEqual(len(found), 1)

    def test_the_drawing_unit_is_respected(self):
        found = wall_segments([line(1, 0, 0, 120, 0), line(2, 0, 9, 120, 9)], 25.4)             # inches: a 9 in (228.6 mm) wall
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0].thickness * 25.4, 228.6, places=1)


@tier("unit")
class GridAxesCarryTheirLabels(unittest.TestCase):
    def test_long_grid_lines_become_labelled_axes_and_short_marks_do_not(self):
        lines = [line(1, 1000, 0, 1000, 20000, "S-GRID"), line(2, 4000, 0, 4000, 20000, "S-GRID"), line(3, 0, 5000, 12000, 5000, "S-GRID"), line(4, 700, 100, 700, 300, "S-GRID")]
        labels = [text(1, "1", 1000, 20900), text(2, "2", 4000, 20900), text(3, "A", -900, 5000)]
        axes = grid_axes(lines, labels, 1.0)
        self.assertEqual(sorted(a.label for a in axes), ["1", "2", "A"])
        self.assertEqual(len(axes), 3)

    def test_an_axis_without_a_label_is_still_an_axis_and_says_so(self):
        axes = grid_axes([line(1, 1000, 0, 1000, 20000, "S-GRID")], [], 1.0)
        self.assertEqual([a.label for a in axes], [None])


@tier("unit")
class TheEngineReadsWallsAndGrid(unittest.TestCase):
    GRID = [axis("G1", "VIEW-01", "1", 0, -500, 0, 9000), axis("G2", "VIEW-01", "2", 6000, -500, 6000, 9000),
            axis("G3", "VIEW-01", "A", -500, 0, 9000, 0), axis("G4", "VIEW-01", "B", -500, 6000, 9000, 6000)]

    def candidates(self, observations, views=None):
        return propose(approved(views or TWO_LEVELS, observations), "SRC-1").candidates

    def test_a_wall_on_a_grid_line_says_where_it_is_and_leans_structural(self):
        found = self.candidates(self.GRID + [wall("W1", "VIEW-01", 0, -112, 6000, 112)])
        leading = max((c for c in found if c.kind == CandidateKind.WALL_CANDIDATE), key=lambda c: c.confidence)
        self.assertEqual((leading.role, leading.grid), ("wall", "along grid A, from 1 to 2"))
        self.assertIn("lies on a grid line", leading.reason)
        self.assertIn("not proof", leading.reason)

    def test_a_thin_wall_off_the_grid_leans_partition_and_is_not_a_required_decision(self):
        found = self.candidates(self.GRID + [wall("W1", "VIEW-01", 2000, 2900, 4000, 3050)])
        walls = [c for c in found if c.kind == CandidateKind.WALL_CANDIDATE]
        self.assertEqual(max(walls, key=lambda c: c.confidence).role, "non_structural")
        self.assertTrue(all(not c.required for c in walls))                                     # nothing points to load: informational, not blocking

    def test_a_wall_stacked_above_a_wall_gains_a_stated_cue(self):
        lower, upper = wall("W1", "VIEW-01", 1000, 3000, 5000, 3225), wall("W2", "VIEW-02", 1000, 3000, 5000, 3225)
        alone = self.candidates([lower])
        stacked = self.candidates([lower, upper])
        first = lambda cs: next(c for c in cs if c.role == "wall" and c.evidence[0].ref == "W1")   # noqa: E731
        self.assertGreater(first(stacked).confidence, first(alone).confidence)
        self.assertIn("directly above or below", first(stacked).reason)

    def test_a_squat_square_block_at_a_grid_crossing_is_offered_as_a_column_beside_the_wall_and_partition_readings(self):
        found = self.candidates(self.GRID + [wall("W1", "VIEW-01", -112, -112, 112, 112, count=1)])
        block = [c for c in found if c.group_id]
        self.assertEqual({(c.kind, c.role) for c in block},
                         {(CandidateKind.COLUMN_CANDIDATE, "column"), (CandidateKind.WALL_CANDIDATE, "wall"), (CandidateKind.WALL_CANDIDATE, "non_structural")})
        column = next(c for c in block if c.role == "column")
        self.assertEqual(column.grid, "at grid A/1")
        self.assertIn("no section is known", column.reason)
        self.assertEqual(column.attributes, {})                                                  # Oracle never supplies a size

    def test_a_long_measured_wall_is_never_offered_as_a_column(self):
        found = self.candidates([wall("W1", "VIEW-01", 0, 0, 5000, 225)])
        self.assertEqual({c.kind for c in found}, {CandidateKind.WALL_CANDIDATE})

    def test_measured_evidence_is_its_own_honest_kind(self):
        found = self.candidates([wall("W1", "VIEW-01", 0, 0, 5000, 225, count=3)])
        self.assertEqual({e.exactness for c in found for e in c.evidence}, {MEASURED})
        single = self.candidates([wall("W2", "VIEW-01", 0, 0, 5000, 225, count=1)])
        self.assertEqual({e.exactness for c in single for e in c.evidence}, {"exact"})           # one entity is still exact
        self.assertEqual(EvidenceRef("observation", "W1", MEASURED).to_dict()["exactness"], "measured")

    def test_the_layer_lump_adds_nothing_where_walls_were_measured(self):
        lump = ApprovedObservation("OBS-LUMP", "VIEW-01", "wall", None, 2769, True, ((0, 0), (9000, 0), (9000, 9000), (0, 9000)), "building", 0.85, "source")
        with_walls = self.candidates([lump, wall("W1", "VIEW-01", 0, 0, 5000, 225)])
        self.assertNotIn("OBS-LUMP", {e.ref for c in with_walls for e in c.evidence if c.kind == CandidateKind.WALL_CANDIDATE})
        without = self.candidates([lump])
        self.assertIn("OBS-LUMP", {e.ref for c in without for e in c.evidence})                   # with nothing measured the lump still gets its proposals

    def test_grid_words_never_appear_when_there_is_no_grid(self):
        found = self.candidates([wall("W1", "VIEW-01", 0, 0, 5000, 225)])
        self.assertEqual({c.grid for c in found}, {None})

    def test_a_column_symbol_says_where_it_is(self):
        found = self.candidates(self.GRID + [obs("C1", "VIEW-01", "column_symbol", ((-150, -150), (150, -150), (150, 150), (-150, 150)))])
        self.assertEqual(next(c for c in found if c.kind == CandidateKind.COLUMN_CANDIDATE).grid, "at grid A/1")


if __name__ == "__main__":
    unittest.main()
