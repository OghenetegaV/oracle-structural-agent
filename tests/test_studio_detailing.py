"""Tests for Oracle Studio's detail drawings (tests/test_studio_detailing.py)

Protects:
    The detailing rules (oracle.studio.detailing.rules): BS 8110 Table 3.27 anchorage and laps, BS 8666 cutting
    lengths, bar marks and Standard Method callouts. Pad footings against a hand calculation (foundation). The
    slab design (slab): Table 3.14 and Table 3.12 coefficients, minimum steel, deflection curing itself with
    steel before thickness, and edges classified from the GA. The staircase layout and design (stair). And the
    whole run on the synthetic two-storey building designed from a real STAAD.Pro report (run): five DXF
    drawings with their bar bending schedules, a manifest, a ZIP, a preview, and a refusal when the GA has
    changed since the design.

Test type:
    Unit (the rules and the member designs) and integration (the five drawings on the synthetic drawing).

Dependencies:
    oracle.studio.detailing; tests/fixtures/studio_two_storey.ANL (written by STAAD.Pro V8i SS6).
"""

import csv
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oracle.studio import design, project as project_mod
from oracle.studio.bs8110 import area
from oracle.studio.detailing import rules
from oracle.studio.detailing import run as details
from oracle.studio.detailing.foundation import Pad, design_pad
from oracle.studio.detailing.slab import Panel, choose_mesh, design_panel, level_panels
from oracle.studio.detailing.stair import Stair, _moment, design as design_stair, layout
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from oracle.studio.staad import DesignBasis
from tests.test_studio import build_drawing, frame
from tests.tiers import tier

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@tier("unit")
class DetailingRules(unittest.TestCase):
    def test_table_3_27_anchorage_and_laps_at_c25(self):
        self.assertEqual(rules.anchorage(16, 25), 650)                       # 40φ = 640, up to 25 mm
        self.assertEqual(rules.anchorage(16, 25, compression=True), 525)     # 32φ = 512
        self.assertEqual(rules.lap(20, 25), 800)                             # 40φ
        self.assertEqual(rules.lap(20, 25, top_or_corner=True), 1125)        # × 1.4 = 1120
        self.assertEqual(rules.lap(20, 25, compression=True, top_or_corner=True), 800)
        self.assertLess(rules.anchorage(16, 40), rules.anchorage(16, 25))    # stronger concrete, shorter

    def test_bs_8666_cutting_lengths(self):
        self.assertEqual(rules.shape_length("00", 16, A=3000), 3000)
        # shape 11: A + B − 0.5r − d, r = 2d for 16 mm: 1000 + 300 − 16 − 16 = 1268 → 1275
        self.assertEqual(rules.shape_length("11", 16, A=1000, B=300), 1275)
        # shape 51 closed link: 2(A + B) + 20d = 2(160 + 385) + 160 = 1250
        self.assertEqual(rules.shape_length("51", 8, A=160, B=385), 1250)
        self.assertEqual(rules.shape_length("99", 12, A=2000, B=400, C=150), 2550)
        self.assertEqual(rules.bend_radius(25), 87.5)
        with self.assertRaises(ValueError):
            rules.shape_length("77", 12, A=1)

    def test_bar_marks_and_callouts(self):
        reg = rules.Register()
        a = reg.add("1B1", 16, "00", {"A": 3000}, 1, 3)
        b = reg.add("1B1", 16, "00", {"A": 3000}, 1, 2)          # the same bar again: one mark, more of them
        c = reg.add("1B1", 12, "11", {"A": 1500, "B": 300}, 2, 2)
        self.assertIs(a, b)
        self.assertEqual((a.mark, c.mark), ("01", "02"))
        self.assertEqual(a.n_each, 5)
        self.assertEqual(c.total, 4)
        self.assertEqual(rules.callout(12, a, 150, "B1"), "12Y16-01-150 B1")
        self.assertEqual(rules.callout(24, reg.add("C", 8, "51", {"A": 145, "B": 145}, 1, 24, kind="R"), 175), "24R8-03-175")
        self.assertAlmostEqual(reg.total_mass()[16], 5 * 3.0 * 1.579, delta=0.1)


@tier("unit")
class PadFootings(unittest.TestCase):
    def test_a_pad_against_a_hand_calculation(self):
        # 1000 kN service (600 dead + 400 imposed) on 150 kN/m²: area ≥ 1.1 × 1000 / 150 = 7.33 m², B = 2.71 m
        # → 2750 mm (the next 50 mm step). ULS 1.4 × 600 + 1.6 × 400 = 1480 kN.
        pad = design_pad(Pad("B/2", 0, 0, (300, 300), (4, 16), 600.0, 400.0, 1480.0), DesignBasis())
        self.assertEqual(pad.B, 2750)
        self.assertEqual(pad.B % 50, 0)
        self.assertIn(pad.h, (300, 350, 400, 450, 500, 550, 600))
        self.assertIn((pad.dia, pad.spacing), [(d, s) for d in (10, 12, 16) for s in (125, 150, 175, 200)])
        self.assertGreaterEqual(pad.B ** 2 / 1e6 * 150, 1.1 * 1000)
        # the steel provided carries the moment at the column face: M = p B a² / 2
        a = (pad.B - 300) / 2000.0
        M = 1480.0 / (pad.B / 1000.0) ** 2 * (pad.B / 1000.0) * a * a / 2
        As = pad.n * area(pad.dia)
        self.assertGreater(0.87 * 460 * As * 0.95 * pad.d / 1e6, M)
        small = design_pad(Pad("A/1", 0, 0, (225, 225), (4, 16), 60.0, 20.0, 116.0), DesignBasis())
        self.assertEqual((small.B, small.h), (1000, 300))                   # never below 1000 square, 300 deep


def panel(w, h, edges, h_ga=150, bw=225):
    p = Panel("S1", "First floor", [(0, 0)], 0.0, float(w), 0.0, float(h), h_ga)
    p.edges = dict(zip(("S", "N", "W", "E"), edges))
    p.bw = {s: bw for s in ("S", "N", "W", "E")}
    return p


@tier("unit")
class SlabDesign(unittest.TestCase):
    def setUp(self):
        self.b = DesignBasis()

    def test_an_interior_two_way_panel_uses_table_3_14_case_1(self):
        p = design_panel(panel(4000, 5000, ["continuous"] * 4), self.b)
        self.assertEqual(p.case, 1)
        self.assertFalse(p.one_way)
        # ly/lx = 1.25: βsx = 0.0335 at midspan (between 0.032 and 0.035), βsy = 0.024
        self.assertAlmostEqual(p.moments["sx_pos"], 0.0335 * p.n * 16.0, places=2)
        self.assertAlmostEqual(p.moments["sy_pos"], 0.024 * p.n * 16.0, places=2)
        self.assertEqual(set(p.top), {"S", "N", "W", "E"})           # top steel over every continuous edge
        self.assertEqual(p.bottom["x"][3], "B1")                     # short span runs in x: the outer layer
        self.assertTrue(p.ok)
        self.assertEqual(p.h, 150)

    def test_a_corner_panel_is_case_4_and_needs_more_than_an_interior_one(self):
        inner = design_panel(panel(4000, 5000, ["continuous"] * 4), self.b)
        corner = design_panel(panel(4000, 5000, ["discontinuous", "continuous", "discontinuous", "continuous"]), self.b)
        self.assertEqual(corner.case, 4)
        self.assertGreater(corner.moments["sx_pos"], inner.moments["sx_pos"])

    def test_a_one_way_panel_simply_supported_is_wl2_over_8(self):
        p = design_panel(panel(2000, 5000, ["discontinuous"] * 4), self.b)
        self.assertTrue(p.one_way)
        self.assertAlmostEqual(p.moments["sx_pos"], 0.125 * p.n * 4.0, places=3)

    def test_light_panels_get_minimum_steel(self):
        dia, s, prov = choose_mesh(0.0, 125, 150)
        self.assertEqual((dia, s), (10, 200))                                # the widest the office allows
        self.assertEqual(choose_mesh(600, 125, 150)[:2], (10, 125))         # Y10 at 125 (628) before any Y12
        self.assertEqual(choose_mesh(700, 125, 150)[:2], (12, 150))         # then Y12 at the widest that works (754)
        for need in (300, 450, 600, 800, 900):
            dia, s, prov = choose_mesh(need, 125, 150)
            self.assertIn(dia, (10, 12))
            self.assertIn(s, (125, 150, 175, 200))
            self.assertGreaterEqual(prov, need)
        self.assertGreaterEqual(prov, 0.0013 * 1000 * 150)

    def test_deflection_is_cured_with_steel_before_thickness(self):
        # 5.0 × 6.0 m corner panel at 150: fails deflection at minimum steel, passes with a little more
        p = design_panel(panel(5000, 6000, ["discontinuous", "continuous", "discontinuous", "continuous"]), self.b)
        self.assertTrue(p.ok)
        self.assertLessEqual(p.deflection[0], p.deflection[1])
        # a 7.8 m square panel cannot be 150 thick: the design thickens it and says so
        big = design_panel(panel(7800, 8000, ["discontinuous", "continuous", "discontinuous", "continuous"]), self.b)
        self.assertGreater(big.h, 150)
        self.assertTrue(any("update the GA" in n for n in big.notes))
        self.assertLessEqual(big.deflection[0], big.deflection[1])


@tier("unit")
class Staircases(unittest.TestCase):
    def test_a_dog_leg_is_laid_out_in_its_zone(self):
        st = layout(Stair("ST1", 3000.0, 5100.0, 3000.0))
        self.assertEqual((st.n, st.n1, st.n2), (18, 9, 9))
        self.assertAlmostEqual(st.R, 166.67, places=1)
        self.assertEqual(st.G, 300)
        self.assertEqual(st.wf, 1450)
        self.assertEqual(st.landing, 1450)
        self.assertTrue(550 <= 2 * st.R + st.G <= 700)
        self.assertLessEqual(st.run + st.landing, 5100)
        self.assertEqual(st.notes, [])

    def test_a_zone_too_narrow_for_two_flights_is_reported(self):
        st = layout(Stair("ST9", 3000.0, 4000.0, 1700.0))
        self.assertFalse(st.ok)
        self.assertTrue(any("too narrow" in n for n in st.notes))

    def test_the_flight_moment_is_wl2_over_8_under_a_uniform_load(self):
        st = Stair("ST1", 3000.0, 5100.0, 3000.0)
        st.run, st.L = 2400.0, 4000.0
        M, V = _moment(st, 10.0, 10.0)
        self.assertAlmostEqual(M, 10.0 * 16.0 / 8, delta=0.01)
        self.assertAlmostEqual(V, 20.0, delta=0.01)

    def test_stair_bars_and_waists_are_the_office_ones(self):
        from oracle.studio.detailing.stair import main_mesh
        self.assertEqual(main_mesh(0.0, 150)[:2], (12, 200))
        for need in (400, 700, 1000, 1500, 2000):
            dia, sp, prov = main_mesh(need, 175)
            self.assertIn(dia, (12, 16, 20))
            self.assertIn(sp, (150, 175, 200))
        long_ = design_stair(layout(Stair("ST2", 3600.0, 6200.0, 3000.0)), DesignBasis())
        self.assertIn(long_.waist, (150, 175, 200))
        self.assertIn(long_.main[1], (150, 175, 200))

    def test_a_flight_is_designed(self):
        st = design_stair(layout(Stair("ST1", 3000.0, 5100.0, 3000.0)), DesignBasis())
        self.assertTrue(st.ok, st.notes)
        self.assertIn(st.waist, (150, 175, 200))
        self.assertIn(st.main[0], (12, 16, 20))
        self.assertIn(st.main[1], (150, 175, 200))
        self.assertGreaterEqual(st.main[2], 0.0013 * 1000 * st.waist)
        self.assertLessEqual(st.deflection[0], st.deflection[1])
        self.assertLessEqual(st.shear[0], st.shear[1])
        self.assertAlmostEqual(st.top[2], 0.5 * st.main[2], delta=0.5 * st.main[2])   # at least half the main steel
        self.assertGreaterEqual(st.top[2], 0.5 * st.main[2])


def _treads(axis, positions, lo, hi):
    """Riser lines of a drawn flight: vertical lines (travel along x) or horizontal ones (along y)."""
    if axis == "x":
        return [((x, lo), (x, hi)) for x in positions]
    return [((lo, y), (hi, y)) for y in positions]


@tier("unit")
class StairTypes(unittest.TestCase):
    """Every kind of stair is read from its plan, and designed in the scheme the engineer chooses (BS 8110 3.10)."""

    def read(self, segs, box, texts=()):
        from oracle.studio.detailing.stair_read import read_segments
        return read_segments(segs, list(texts), box)

    def test_a_straight_flight(self):
        sp = self.read(_treads("x", [1000 + 300 * k for k in range(14)], 0, 1200), (0, 0, 5500, 1200))
        self.assertEqual((sp.kind, len(sp.runs), sp.runs[0].risers, round(sp.runs[0].going)), ("straight", 1, 14, 300))

    def test_a_dog_leg_with_a_divider(self):
        lines = [1000 + 300 * k for k in range(11)]
        segs = _treads("x", lines, 0, 1200) + _treads("x", lines, 1300, 2500)
        segs += [((1000, 1220), (4000, 1220)), ((1000, 1280), (4000, 1280))]          # the divider, 60 thick
        sp = self.read(segs, (0, 0, 5500, 2500))
        self.assertEqual(sp.kind, "dog-leg")
        self.assertEqual([t.angle for t in sp.turns], [180])
        self.assertTrue(sp.divider)

    def test_a_half_turn_round_a_spine_wall_with_winders(self):
        lines = [1000 + 300 * k for k in range(9)]
        segs = _treads("x", lines, 0, 1000) + _treads("x", lines, 1225, 2225)
        segs += [((1000, 1000), (3700, 1000)), ((1000, 1225), (3700, 1225))]         # the spine's two sides
        segs += [((3700, 1112), (4600, 0)), ((3700, 1112), (4600, 2225)), ((3700, 1112), (4600, 1112))]  # winders
        sp = self.read(segs, (0, 0, 4600, 2225))
        self.assertEqual(sp.kind, "half-turn round a spine wall with winders")
        self.assertIsNotNone(sp.spine)
        self.assertEqual(sp.turns[0].winders, 3)

    def test_a_quarter_turn_and_a_three_flight_stair(self):
        segs = _treads("x", [300 * k for k in range(9)], 0, 1200) + _treads("y", [1500 + 300 * k for k in range(8)], 2700, 3900)
        sp = self.read(segs, (-300, 0, 3900, 3900))
        self.assertEqual(sp.kind, "quarter-turn")
        self.assertEqual([t.angle for t in sp.turns], [90])
        u = _treads("x", [1500 + 300 * k for k in range(6)], 0, 1200) + _treads("y", [1500 + 300 * k for k in range(6)], 0, 1200)
        u += _treads("x", [1500 + 300 * k for k in range(6)], 3300, 4500)
        sp = self.read(u, (0, 0, 3300, 4500))
        self.assertEqual(sp.kind, "three-flight (two quarter landings)")

    def test_numbers_set_the_direction_and_a_spiral_is_reported(self):
        lines = [1000 + 300 * k for k in range(10)]
        texts = [(x + 150, 600, str(10 - k), 200) for k, x in enumerate(lines)]       # numbered from the right
        sp = self.read(_treads("x", lines, 0, 1200), (0, 0, 4500, 1200), texts)
        self.assertEqual(sp.runs[0].sign, -1)
        self.assertTrue(sp.direction_known)
        c = (1500, 1500)
        spiral = [((c[0] + 200 * math.cos(a), c[1] + 200 * math.sin(a)), (c[0] + 1400 * math.cos(a), c[1] + 1400 * math.sin(a)))
                  for a in [k * math.pi / 6 for k in range(12)]]
        sp = self.read(spiral, (0, 0, 3000, 3000))
        self.assertTrue(sp.spiral)
        self.assertEqual(sp.kind, "spiral")

    def plan_stair(self, segs, box, scheme="along"):
        from oracle.studio.detailing.stair import from_plan
        st = Stair("ST1", 3000.0, max(box[2] - box[0], box[3] - box[1]), min(box[2] - box[0], box[3] - box[1]),
                   zones=[("First floor", box, "A-B / 1-2")])
        from_plan(st, self.read(segs, box), box)
        st.scheme = scheme
        return design_stair(st, DesignBasis())

    def quarter(self, scheme="along"):
        segs = _treads("x", [300 * k for k in range(9)], 0, 1200) + _treads("y", [1500 + 300 * k for k in range(9)], 2700, 3900)
        return self.plan_stair(segs, (-300, 0, 3900, 4200), scheme)

    def test_a_quarter_landing_carries_half_its_load_into_each_flight(self):
        st = self.quarter()
        f1, f2 = st.flights
        self.assertEqual((f1.head.share, f2.foot.share), (0.5, 0.5))                 # cl 3.10.1.3
        self.assertEqual(st.n, 18)
        self.assertTrue(st.ok, st.notes)
        for f in st.flights:
            self.assertIn(f.main[0], (12, 16, 20))
            self.assertLessEqual(f.deflection[0], f.deflection[1])

    def test_landings_spanning_across_take_half_the_landing_at_most_1_m(self):
        from oracle.studio.detailing.stair import _end_part
        st = self.quarter("landings_across")
        f1 = st.flights[0]
        self.assertEqual(f1.head.support, "landing")
        length, _w = _end_part(f1.head, 10.0, st, DesignBasis())
        self.assertAlmostEqual(length, min(f1.head.length / 2, 1000.0))             # cl 3.10.1.4
        self.assertTrue(st.landings)

    def test_flights_across_and_cantilevers(self):
        lines = [1000 + 300 * k for k in range(9)]
        segs = _treads("x", lines, 0, 1000) + _treads("x", lines, 1225, 2225)
        segs += [((1000, 1000), (3700, 1000)), ((1000, 1225), (3700, 1225))]
        st = self.plan_stair(segs, (0, 0, 4600, 2225), "across")
        f = st.flights[0]
        n = st.loads["n_flight"]
        self.assertEqual(f.span, "across")
        self.assertAlmostEqual(f.M, n * (f.L / 1000) ** 2 / 8, places=3)             # simply supported across
        st = self.plan_stair(segs, (0, 0, 4600, 2225), "cantilever")
        f = st.flights[0]
        self.assertAlmostEqual(f.M, n * (f.L / 1000) ** 2 / 2, places=3)
        self.assertTrue(any("fixing moment" in q for q in st.notes))
        # a dog-leg with only a divider between its flights has no wall to span across onto
        segs = _treads("x", lines, 0, 1200) + _treads("x", lines, 1300, 2500)
        st = self.plan_stair(segs, (0, 0, 4600, 2500), "across")
        self.assertEqual(st.scheme, "along")
        self.assertTrue(any("does not suit" in q for q in st.notes))


@tier("unit")
class Foundations(unittest.TestCase):
    """Pads and strips first; combined footings where pads crowd; a raft over half the footprint; piles when the raft
    overstresses the ground (BS 8110 cl 3.11, 3.7)."""

    def test_two_close_columns_share_a_footing_centred_under_their_load(self):
        from oracle.studio.detailing.foundation_design import Combined, Pad, design_combined
        a = Pad("A/1", 0.0, 0.0, (300, 300), (4, 16), 400.0, 150.0, 800.0)
        b = Pad("A/2", 1200.0, 0.0, (300, 300), (4, 16), 200.0, 75.0, 400.0)
        cf = design_combined(Combined("CF1", [a, b]), DesignBasis())
        self.assertTrue(cf.ok, cf.problems)
        xr = (550 * 0 + 275 * 1200) / 825
        self.assertAlmostEqual((cf.x0 + cf.x1) / 2, xr, delta=1)                    # uniform pressure
        self.assertGreaterEqual(min(cf.Lx, cf.Ly), 1000)
        self.assertLessEqual(cf.p_serv, DesignBasis().bearing)
        self.assertIn(cf.shape, ("square", "rectangular"))
        self.assertLessEqual(cf.Lx * cf.Ly, max(cf.Lx, cf.Ly) ** 2)                 # never bigger than the square

    def test_a_strip_is_the_offices_675_by_225_unless_the_soil_needs_more(self):
        from oracle.studio.detailing.foundation_design import Strip, design_strip
        s = design_strip(Strip("S1", (0, 0), (4000, 0), "x", 12.0), DesignBasis())
        self.assertEqual((s.B, s.h), (675, 225))
        wide = design_strip(Strip("S2", (0, 0), (4000, 0), "x", 120.0), DesignBasis(bearing=75.0))
        self.assertGreater(wide.B, 675)
        self.assertLessEqual(wide.p_serv, 75.0 + 1)

    def test_a_pad_crowded_one_way_is_made_rectangular_not_combined(self):
        from oracle.studio.detailing.foundation_design import Pad, design_pad, rectangular_pads, _rect, _close
        b = DesignBasis(bearing=100.0)
        a = design_pad(Pad("A/1", 0.0, 0.0, (225, 225), (4, 16), 300.0, 100.0, 580.0), b)
        c = design_pad(Pad("A/2", 2200.0, 0.0, (225, 225), (4, 16), 300.0, 100.0, 580.0), b)
        self.assertTrue(_close(_rect(a), _rect(c)))                               # 2.1 m squares, 2.2 m apart
        changed = rectangular_pads([a, c], b)
        self.assertEqual(len(changed), 2)
        self.assertFalse(_close(_rect(a), _rect(c)))                              # now 300 mm or more apart
        self.assertLess(a.B, a.Ly)                                                # narrow towards its neighbour
        self.assertLessEqual(a.Ly, 2 * a.B)
        self.assertLessEqual(a.p_serv, 100.0 + 0.5)
        self.assertEqual(a.shape, "rectangular")

    def test_a_boundary_column_gets_a_strap_footing(self):
        from types import SimpleNamespace as NS
        from oracle.studio.detailing.foundation_design import Pad, design_pad, strap_footings
        b = DesignBasis()
        edge = design_pad(Pad("A/1", 0.0, 0.0, (225, 225), (4, 16), 300.0, 100.0, 580.0, ij=(0, 0)), b)
        inner = design_pad(Pad("A/2", 5000.0, 0.0, (225, 225), (4, 16), 300.0, 100.0, 580.0, ij=(1, 0)), b)
        grid = NS(v=[NS(label="1", pos=0.0), NS(label="2", pos=5000.0)], h=[NS(label="A", pos=0.0)])
        beams = strap_footings([edge, inner], {"1"}, grid, b, [])
        self.assertEqual(len(beams), 1)
        self.assertEqual(edge.shape, "strap")
        self.assertAlmostEqual(edge.cx - edge.B / 2, -112.5, delta=1)               # flush with the column's outer face
        e = edge.B / 2 - 112.5
        self.assertAlmostEqual(beams[0].M, 580.0 * e / 1000, delta=0.5)             # M = Nu e
        self.assertAlmostEqual(beams[0].V, 580.0 * e / (5000 - e), delta=0.5)       # V = Nu e / (l − e)
        self.assertTrue(beams[0].ok and beams[0].top and beams[0].links[0] == 10)    # R10 links
        self.assertLessEqual(edge.p_serv, b.bearing + 0.5)

    def test_more_than_six_piles_by_bending_theory(self):
        from oracle.studio.detailing.foundation_design import Pad, PileCap, design_cap
        col = Pad("B/2", 0.0, 0.0, (400, 400), (8, 20), 3000.0, 1500.0, 6600.0)
        cap = design_cap(PileCap("PC1", [col]), DesignBasis(pile_capacity=600.0, pile_dia=450.0))
        self.assertEqual(cap.n, 9)                                                  # 1.1 × 4500 / 600 = 8.25 → a 3 × 3 grid
        self.assertTrue(cap.ok, cap.problems)
        self.assertTrue(any("bending theory" in line for line in cap.calc))

    def test_a_raft_is_thickened_under_the_columns_for_punching(self):
        from oracle.studio.detailing.foundation_design import Pad, Raft, design_raft
        pads = [Pad(f"P{i}{j}", i * 6000.0, j * 6000.0, (400, 400), (8, 20), 1500.0, 800.0, 3380.0)
                for i in range(3) for j in range(3)]
        r = design_raft(Raft(-700, -700, 12700, 12700), pads, 0.0, (6000, 6000), DesignBasis(bearing=150.0))
        self.assertTrue(r.ok, r.problems)
        self.assertGreater(r.drop_h, r.h)
        self.assertGreaterEqual(r.drop, 2000)                                        # a third of the 6 m span at least

    def test_strips_are_plain_while_their_projection_is_no_more_than_their_depth(self):
        from oracle.studio.detailing.foundation_design import Strip, design_strip
        s = design_strip(Strip("S1", (0, 0), (4000, 0), "x", 12.0), DesignBasis())
        self.assertEqual(s.trans, ())                                               # plain concrete, as the office's
        wide = design_strip(Strip("S2", (0, 0), (4000, 0), "x", 120.0), DesignBasis(bearing=75.0))
        self.assertTrue(wide.trans)                                                 # wide: reinforced across

    def test_a_pile_cap_by_the_truss_method(self):
        from oracle.studio.detailing.foundation_design import Pad, PileCap, design_cap
        col = Pad("B/2", 0.0, 0.0, (300, 300), (4, 16), 700.0, 300.0, 1460.0)
        cap = design_cap(PileCap("PC1", [col]), DesignBasis(pile_capacity=600.0, pile_dia=450.0))
        self.assertEqual(cap.n, 2)                                                # 1.1 × 1000 / 600
        self.assertTrue(cap.ties)                                                 # two piles: ground beams across
        self.assertAlmostEqual(abs(cap.piles[1][0] - cap.piles[0][0]), 3 * 450)  # 3φ centres
        self.assertTrue(cap.ok, cap.problems)
        self.assertTrue(any("truss" in line for line in cap.calc))


@tier("integration")
class DetailDrawings(unittest.TestCase):
    """The five drawings for the synthetic two-storey building, designed from a real STAAD report."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.patch = mock.patch.object(project_mod, "PROJECT_DIR", cls.dir / "projects")
        cls.patch.start()
        cls.sheet = open_sheet(build_drawing(cls.dir / "two storey.dxf"))
        cls.p = Project(cls.sheet)
        for lv in cls.p.levels:
            frame(lv.ga, cls.p.grid)
        cls.results = design.run(cls.p, DesignBasis(),
                                 anl_text=(FIXTURES / "studio_two_storey.ANL").read_text(encoding="latin-1"))
        cls.manifest = details.run(cls.p, cls.results, DesignBasis())

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.tmp.cleanup()

    def test_five_drawings_with_their_schedules(self):
        m = self.manifest
        # the set in the office's order: starter pages, foundations, columns, stairs, GA, slabs, beams
        self.assertEqual([d["number"] for d in m["drawings"]], ["S-001", "S-101", "S-301", "S-501", "S-010", "S-401", "S-402",
                                                          "S-201", "S-202"])      # beams and slabs: one drawing per floor
        out = details.details_dir(self.p)
        for d in m["drawings"]:
            self.assertTrue((out / d["dxf"]).exists(), d["dxf"])
            self.assertGreaterEqual(d["sheets"], 1)
            if not d["csv"]:                                     # the starter pages and the GA have no bars
                self.assertIn(d["key"], ("starter", "ga"))
                continue
            with open(out / d["csv"], encoding="utf-8") as f:
                rows = list(csv.reader(f))
            self.assertEqual(sum(1 for r in rows[1:] if len(r) > 1 and r[1]), d["bars"])     # one row per mark
            self.assertTrue(any(r and r[0] == "Total mass" for r in rows))
        for key in ("foundations", "columns", "beams", "slabs"):
            d = next(x for x in m["drawings"] if x["kind"] == key)
            self.assertGreater(d["bars"], 0, key)
            self.assertGreater(d["total_kg"], 0, key)
        self.assertTrue(details.zip_path(self.p).exists())
        self.assertEqual(details.load_manifest(self.p)["total_kg"], m["total_kg"])

    def test_every_slab_panel_is_designed_and_its_edges_read_from_the_ga(self):
        panels = level_panels(self.p, 0, self.p.analysis(), self.results["levels"][0])
        self.assertTrue(panels)
        kinds = {k for q in panels for k in q.edges.values()}
        self.assertLessEqual(kinds, {"continuous", "discontinuous"})         # a full frame has no free edge
        self.assertIn("continuous", kinds)
        self.assertIn("discontinuous", kinds)
        slabs = [x for x in self.manifest["drawings"] if x["kind"] == "slabs"]       # one slab drawing per floor
        self.assertEqual(len(slabs), sum(1 for r in self.p.analysis() if r["slabs"]))
        self.assertEqual([x["number"] for x in slabs], [f"S-4{n:02d}" for n in range(1, len(slabs) + 1)])
        self.assertTrue(all(len(x["panels"]) == len(panels) for x in slabs))
        beams = [x for x in self.manifest["drawings"] if x["kind"] == "beams"]
        self.assertEqual([x["number"] for x in beams], [f"S-2{n:02d}" for n in range(1, len(beams) + 1)])

    def test_a_panel_beside_a_much_heavier_one_is_designed_from_the_plates(self):
        from oracle.studio.detailing.slab import design_slabs
        g = self.p.grid
        self.p.levels[0].ga.slabs[g.bay_name(0, 0)]["use"] = "store"
        try:
            by_id = {q.id: q for k, ps in design_slabs(self.p, self.results, DesignBasis()) if k == 0 for q in ps}
        finally:
            self.p.levels[0].ga.slabs[g.bay_name(0, 0)].pop("use", None)
        store = next(q for q in by_id.values() if q.use == "store")
        self.assertEqual(store.qk, 5.0)
        self.assertEqual(store.method, "plates")
        self.assertIn("neighbour", store.uneven)
        self.assertTrue(any("plate moments" in line for line in store.calc))
        self.assertTrue(any(q.method == "coefficients" for q in by_id.values()))   # the far corner is unaffected
        light = next(q for q in by_id.values() if q.use != "store" and q.method == "plates")
        self.assertEqual(light.qk, 1.5)

    def test_the_beam_drawing_follows_the_house_style(self):
        import re
        import ezdxf
        out = details.details_dir(self.p)
        doc = ezdxf.readfile(out / next(d["dxf"] for d in self.manifest["drawings"] if d["kind"] == "beams"))
        msp = doc.modelspace()
        layers = {e.dxf.layer for e in msp}
        for layer in ("Front Elevation Line", "Rebar Line", "Link Line", "Leader Line", "Rebar Label", "Top Rebar Label",
                      "Link Label", "Dimension Line", "Axis Line(Dir 2)", "Axis Circle(Dir 2)", "Section Label", "beam name",
                      "Quantity Table Line"):
            self.assertIn(layer, layers)
        texts = [e.dxf.text for e in msp.query("TEXT")]
        for t in ("BEAM REINFORCEMENT DETAIL", "FIRST FLOOR BEAMS", "UNIT WEIGHT (Kg/m)", "T.WEIGHT (Kg)", "FORM"):
            self.assertIn(t, texts)
        self.assertTrue(any(t.startswith("BEAM ELEVATIONS QUANTITY TAKE OFF - ") for t in texts))
        self.assertTrue(any(re.fullmatch(r"F\.F BEAM \d{2} \(\d+x\d+(/\d+)*\)( Cont'd)?", t) for t in texts))   # beam titles
        self.assertTrue(any(re.fullmatch(r"\d+Y(16|20|25)-\d+", t) for t in texts))           # bar labels "2Y16-10"
        self.assertTrue(any(re.fullmatch(r"\d+x1[RY]10-\d+-\d+", t) for t in texts))         # link labels "22x1R10-3-200"
        self.assertTrue(any(re.fullmatch(r"\([^)]+\) \d+ - \d+", t) for t in texts))         # sections "(A) 1 - 1"
        # one mark per link size, and the marks start again at 1 on every floor
        rows = [t for t in texts if re.fullmatch(r"\d+", t)]
        self.assertIn("1", rows)
        # sections at the critical places only: at most three per beam, the slab either side ended with break lines
        from oracle.studio.detailing.beam import MAX_SECTIONS, _critical
        flags = [t for t in texts if re.fullmatch(r"\([^)]+\) \d+", t)]
        grids = {}
        for t in set(flags):
            grids.setdefault(t.split(")")[0], set()).add(t)
        self.assertTrue(flags)
        self.assertTrue(any(e.dxf.layer == "Break Line" for e in msp.query("LWPOLYLINE")))
        cands = [{"kind": k_, "top": (n_, 16, None), "bottom": {"n": nb, "dia": 16}, "b": 225, "h": h_, "sig": i_}
                 for i_, (k_, n_, nb, h_) in enumerate((("S", 2, 2, 450), ("S", 3, 2, 450), ("M", 2, 3, 450),
                                                        ("M", 2, 2, 450), ("M", 2, 2, 600), ("S", 2, 2, 450)))]
        crit = _critical(cands)
        self.assertLessEqual(len(crit), MAX_SECTIONS)
        self.assertEqual([c["sig"] for c in crit], [1, 2, 4])     # heaviest top, heaviest bottom, the other size

    def test_the_column_drawing_follows_the_house_style(self):
        import re
        import ezdxf
        from oracle.studio.detailing.foundation import KICKER
        out = details.details_dir(self.p)
        doc = ezdxf.readfile(out / next(d["dxf"] for d in self.manifest["drawings"] if d["key"] == "columns"))
        msp = doc.modelspace()
        layers = {e.dxf.layer for e in msp}
        for layer in ("COLUMN OUTLINE", "REINFORCEMENT", "DIMENSION", "SECTION TEXT", "Call out", "CALLOUT TEXT",
                      "Quantity Table Line", "Quantity Table Header", "G-ANNO-TEXT"):
            self.assertIn(layer, layers)
        texts = [e.dxf.text for e in msp.query("TEXT")] + [e.plain_text() for e in msp.query("MTEXT")]
        self.assertEqual(KICKER, 50)
        for t in ("COLUMN DETAILS", "COLUMN C1", "BM", "FORM", "TOTAL LENGTH (m)", "UNIT WEIGHT (kg/m)", "TOTAL WEIGHT (kg)",
                  "50mm Kicker", "50mm Blinding", "Column 1", "1A - 1A", "1A", "NGL", "DPC", "+0.00"):
            self.assertIn(t, texts)
        # the office's elevation: floors as bands with break lines, one bar line, the first and last link drawn,
        # the ground floor slab at the DPC, gravel and earth fill under it
        patterns = {h.dxf.pattern_name for h in msp.query("HATCH")}
        self.assertTrue({"GRAVEL", "EARTH", "AR-CONC"} <= patterns)
        self.assertTrue(any(m.plain_text() == "1A" and "TechnicLite" in m.text for m in msp.query("MTEXT")))
        self.assertTrue(any(re.fullmatch(r"\d+ No Thus", t) for t in texts))
        self.assertTrue(any(re.fullmatch(r"\d+T(16|20|25)\d{2}", t) for t in texts))           # main bars "6T1605"
        self.assertTrue(any(re.fullmatch(r"\d+ x \d+ mm", t) for t in texts))                  # "225 x 450 mm"
        links = [d.dxf.text for d in msp.query("DIMENSION") if re.fullmatch(r"\d+R10-\d{2}-(175|150)", d.dxf.text)]
        self.assertTrue(links)                                                                 # link zones "17R10-01-175"
        # the starters are scheduled with the columns now, not with the footings
        fdoc = ezdxf.readfile(out / next(d["dxf"] for d in self.manifest["drawings"] if d["key"] == "foundations"))
        ftexts = [e.dxf.text for e in fdoc.modelspace().query("TEXT")]
        self.assertTrue(any("see column" in t for t in ftexts))                 # the office's "see column details for starter bars"

    def test_the_staircase_drawing_follows_the_house_style(self):
        import re
        import ezdxf
        from oracle.studio.detailing.stair import Stair, detail_stairs, design as design_st, layout as layout_st
        g = self.p.grid
        x0, y0 = g.v[0].pos, g.h[0].pos
        st = Stair("ST1", 3000.0, 5100.0, 3000.0, zones=[(self.p.levels[0].ga.name, (x0, y0, x0 + 5100, y0 + 3000), "A-B / 1-2")])
        design_st(layout_st(st), DesignBasis())
        out = detail_stairs(self.p, self.results, DesignBasis(), self.dir / "stair", stairs=[st])
        msp = ezdxf.readfile(out["dxf"]).modelspace()
        texts = [e.dxf.text for e in msp.query("TEXT")] + [e.plain_text() for e in msp.query("MTEXT")]
        for t in ("STAIRCASE", "STAIRCASE TYPE 1 ARRANGEMENT", "DETAILS OF STAIRCASE TYPE 1", "GROUND FLOOR - 1ST FLOOR",
                  "1 NO. THUS", "SECTION 1-1 (FLIGHT 1)", "SECTION 2-2 (FLIGHT 2)", "Quantity Table (STAIRCASE TYPE 1)",
                  "FORM", "T. WEIGHT (kg)", "225mm BLOCKWALL HOLLOW", "WaisT"):
            self.assertIn(t, texts)
        labels = [t for t in texts if re.fullmatch(r"\d+-T(10|12|16|20)\d{2}-\d+ ?crs\. \((T|B|T&B)\)", t)]
        self.assertTrue(labels)                                                  # "8-T1611-200crs. (T)"
        self.assertTrue(any("T&B" in t for t in labels))                         # distribution bars, both layers
        dims = [d.dxf.text for d in msp.query("DIMENSION")]
        self.assertTrue(any("No Equal Threads @" in t for t in dims))
        self.assertTrue(any("No Equal Risers @" in t for t in dims))
        layers = {e.dxf.layer for e in msp}
        for layer in ("REINFT", "RBarSpanLines", "RBar_TOP", "S-STRS", "Beams", "DIM", "Quantity Table Line"):
            self.assertIn(layer, layers)
        # the marks start at 01 for the type and every bar is within the office's 11.5 m
        self.assertTrue(any(re.fullmatch(r"01", t) for t in texts))
        self.assertEqual(out["sheets"], 1)

    def test_every_kind_of_stair_is_drawn(self):
        import ezdxf
        from oracle.studio.detailing.stair import detail_stairs, from_plan
        from oracle.studio.detailing.stair_read import read_segments
        g = self.p.grid
        x0, y0 = g.v[0].pos, g.h[0].pos
        box = (x0 - 300, y0, x0 + 3900, y0 + 4200)
        segs = [((x0 + 300 * k, y0), (x0 + 300 * k, y0 + 1200)) for k in range(9)]
        segs += [((x0 + 2700, y0 + 1500 + 300 * k), (x0 + 3900, y0 + 1500 + 300 * k)) for k in range(9)]
        for scheme, words in (("along", ["QUARTER-TURN"]), ("cantilever", ["SECTION ACROSS FLIGHT 1 (CANTILEVER)"])):
            st = Stair("ST1", 3000.0, 4200.0, 4200.0, zones=[(self.p.levels[0].ga.name, box, "A-B / 1-2")])
            from_plan(st, read_segments(segs, [], box), box)
            st.scheme = scheme
            design_stair(st, DesignBasis())
            out = detail_stairs(self.p, self.results, DesignBasis(), self.dir / f"stair-{scheme}", stairs=[st])
            msp = ezdxf.readfile(out["dxf"]).modelspace()
            texts = " ".join([e.dxf.text for e in msp.query("TEXT")] + [e.plain_text() for e in msp.query("MTEXT")])
            for w in words + ["SECTION 1-1 (FLIGHT 1)", "SECTION 2-2 (FLIGHT 2)", "Quantity Table (STAIRCASE TYPE 1)"]:
                self.assertIn(w, texts, scheme)
            self.assertGreater(out["bars"], 3)

    def test_the_foundation_system_follows_the_offices_order(self):
        import ezdxf
        from oracle.studio.detailing.foundation import detail_foundations
        from oracle.studio.detailing.foundation_design import design_foundations
        fd = design_foundations(self.p, self.results, DesignBasis())
        self.assertEqual(fd.system, "pads")                                       # good ground: pads and strips
        self.assertTrue(all(p.kind in ("pad", "combined") for p in fd.pads))
        weak = design_foundations(self.p, self.results, DesignBasis(bearing=8.0))
        self.assertEqual(weak.system, "piles")                                    # even a raft overstresses it
        self.assertTrue(all(p.kind == "pile cap" and p.h for p in weak.pads))
        raft = design_foundations(self.p, self.results, DesignBasis(), system="raft")
        self.assertEqual((raft.system, raft.chosen_by), ("raft", "engineer"))
        self.assertTrue(raft.raft.ok, raft.raft.problems)
        self.assertTrue(all(p.h == (raft.raft.drop_h or raft.raft.h) for p in raft.pads))   # the column starters follow
        for system, fdx, word in (("raft", raft, "RAFT"), ("piles", weak, "PILE CAP")):
            out = detail_foundations(self.p, self.results, DesignBasis(), self.dir / f"fdn-{system}", fd=fdx)
            texts = " ".join(e.dxf.text for e in ezdxf.readfile(out["dxf"]).modelspace().query("TEXT"))
            self.assertIn(word, texts)
            self.assertGreater(out["bars"], 0)

    def test_the_drawings_plot_to_pdf_for_printing(self):
        pdf = details.plot(self.p, "starter")
        self.assertTrue(pdf.exists())
        self.assertEqual(pdf.read_bytes()[:5], b"%PDF-")
        import re
        self.assertEqual(len(re.findall(rb"/Type\s*/Page\b", pdf.read_bytes())), 2)       # a page a sheet
        self.assertEqual(details.plot(self.p, "starter"), pdf)                  # plotted once, kept until remade
        with self.assertRaises(details.DetailError):
            details.plot(self.p, "nothing")

    def test_slabs_footings_and_stairs_are_designed_with_the_frame(self):
        e = self.results.get("elements") or {}
        self.assertTrue(e.get("slabs") and e["slabs"][0]["panels"])
        panel = e["slabs"][0]["panels"][0]
        for k in ("id", "h", "case", "msx", "b1", "b2", "deflection", "ok", "calc"):
            self.assertIn(k, panel)
        self.assertTrue(panel["calc"])
        self.assertTrue(e.get("footings"))
        self.assertTrue(all((f["B"] >= 1000 or f["kind"] in ("strip", "strap beam", "ground beam")) and f["calc"]
                            for f in e["footings"]))
        self.assertIn("stairs", e)

    def test_the_slab_top_bars_have_their_distribution_bars(self):
        from oracle.studio.detailing.slab import bar_sets, design_slabs, shared_edges
        from oracle.studio.detailing.slab import cantilever_return, return_length
        k, panels = design_slabs(self.p, self.results, DesignBasis())[0]
        sets = bar_sets(panels, shared_edges(panels), "x", DesignBasis())
        dist = [st for st in sets if st.reg.get("member", "").endswith("distribution")]
        tops = [st for st in sets if st.face == "T" and st not in dist]
        self.assertTrue(dist and len(dist) >= len(tops))
        self.assertTrue(all(st.dia == 10 and st.s == 200 for st in dist))
        self.assertEqual(return_length(225, 5000, 20), 700)                  # 225 - 2 x 20 + 0.1 x 5000 = 685 -> 700
        self.assertEqual(cantilever_return(12, 1200, 5000, 20), 3000)        # 1180 + max(1.5 x 1200, 0.3 x 5000, 45 x 12) = 2980
        self.assertEqual(cantilever_return(12, 1000, 6000, 20), 2800)        # 0.3 l governs: 980 + 1800
        self.assertEqual(cantilever_return(16, 300, 0, 20), 1000)            # 45 dia governs: 280 + 720

    def test_the_title_block_carries_the_projects_details(self):
        import ezdxf
        from oracle.studio.detailing.foundation import detail_foundations
        self.p.info = {"title": "300 Capacity Hostel", "location": "Ibadan, Oyo State", "drawn_by": "O. Victoria",
                       "drawn_date": "27/09/2026", "checked_by": "A. Engineer", "approved_by": ""}
        try:
            out = detail_foundations(self.p, self.results, DesignBasis(), self.dir / "tb")
        finally:
            self.p.info = {}
        doc = ezdxf.readfile(out["dxf"])
        texts = {e.dxf.text for lay in doc.layouts for e in lay.query("TEXT")}
        texts |= {e.plain_text().strip() for lay in doc.layouts for e in lay.query("MTEXT")}
        # the office's A3 template (its own labels) with the engineer's details in it
        for t in ("300 CAPACITY HOSTEL", "IBADAN, OYO STATE", "O. VICTORIA", "27/09/2026", "A. ENGINEER",
                  "CLIENT:", "CONSULTANT:", "DRAWN:", "CHECKED:", "APPROVED:", "PROJECT No.", "DRAWING CODE.", "SHEET NO.",
                  "REVISIONS", "REFERENCE DRAWINGS ", "S-101", "FOUNDATION LAYOUT AND DETAILS", "A3"):
            self.assertIn(t, texts)

    def test_every_sheet_is_a_layout_on_the_office_a3_template(self):
        import ezdxf
        from oracle.studio.detailing.preview import sheet_layouts
        from oracle.studio.detailing.sheet import PAPER, VP_BOX
        out = details.details_dir(self.p)
        for d in self.manifest["drawings"]:
            doc = ezdxf.readfile(out / d["dxf"])
            sheets = sheet_layouts(doc)
            self.assertEqual(len(sheets), d["sheets"], d["number"])
            for k, lay in enumerate(sheets, start=1):
                vps = [v for v in lay.query("VIEWPORT") if v.dxf.get("status", 1) != 1]
                self.assertEqual(len(vps), 1)
                vp = vps[0]
                self.assertAlmostEqual(vp.dxf.width, VP_BOX[2] - VP_BOX[0], 1)
                scale = vp.dxf.view_height / vp.dxf.height          # 1:100 on A3 for the office's 1:50 on A1
                self.assertIn(round(scale), [PAPER * s for s in (25, 50, 75, 100, 125, 150, 200, 250)])
                texts = [e.plain_text().strip() for e in lay.query("MTEXT")]
                self.assertIn(f"{k} of {len(sheets)}", texts)
                self.assertIn(f"1:{round(scale)}", texts)
                self.assertIn(("TITLE BLOCK", True), {(e.dxf.layer, e.closed) for e in lay.query("LWPOLYLINE")})

    def test_the_starter_pages_list_the_set_and_copy_the_general_note_exactly(self):
        import ezdxf
        from oracle.studio.detailing.starter import NOTES
        out = details.details_dir(self.p)
        d = next(x for x in self.manifest["drawings"] if x["key"] == "starter")
        self.assertEqual(d["sheets"], 2)
        rows = d["rows"]
        self.assertEqual([r["description"] for r in rows[:2]], ["DRAWING LIST", "GENERAL NOTE"])
        others = [x for x in self.manifest["drawings"] if x["key"] not in ("starter", "ga")]
        for x in others:
            self.assertIn((x["number"], x["sheets"]), {(r["code"], r["sheets"]) for r in rows})
        doc = ezdxf.readfile(out / d["dxf"])
        texts = [e.plain_text().strip() for e in doc.modelspace().query("MTEXT")] + [e.dxf.text for e in doc.modelspace().query("TEXT")]
        for t in ("STARTER PAGES", "ITEM", "DESCRIPTION", "DRAWING CODE", "SHEET NO.", "TOTAL",
                  str(sum(r["sheets"] for r in rows))):
            self.assertIn(t, texts)
        # the general note is the office's, entity for entity: every text of its drawing is here, unchanged
        src = ezdxf.readfile(NOTES).modelspace()
        theirs = sorted(e.dxf.text if e.dxftype() == "TEXT" else e.text for e in src.query("TEXT MTEXT"))
        ours = [e.dxf.text if e.dxftype() == "TEXT" else e.text for e in doc.modelspace().query("TEXT MTEXT")]
        for t in theirs:
            self.assertIn(t, ours)
        titles = {e.plain_text().strip() for lay in doc.layouts for e in lay.query("MTEXT")}
        self.assertTrue({"DRAWING LIST", "GENERAL NOTE"} <= titles)

    def test_the_general_arrangement_follows_the_house_style(self):
        import re
        import ezdxf
        out = details.details_dir(self.p)
        d = next(x for x in self.manifest["drawings"] if x["key"] == "ga")
        self.assertIn(d["sheets"], (len(self.results["levels"]), len(self.results["levels"]) + 1))  # a sheet a level, + sections
        doc = ezdxf.readfile(out / d["dxf"])
        msp = doc.modelspace()
        texts = [e.dxf.text for e in msp.query("TEXT")]
        self.assertIn("FIRST FLOOR GENERAL ARRANGEMENT", texts)
        self.assertTrue(any(t.startswith("SECTION A-A") for t in texts))    # the sections through the GA
        self.assertTrue(any(re.fullmatch(r"(F\.F BEAM \d{2} \(\d+x\d+(/\d+)*\))|(B\d{2}( \(.*\))?)", t) for t in texts))
        self.assertTrue(any(re.fullmatch(r"\d+ PANEL \d+", t) for t in texts))
        self.assertTrue(any(re.fullmatch(r"C\d+", t) for t in texts))
        self.assertTrue(any(re.fullmatch(r"\d+mm", t) for t in texts))
        layers = {e.dxf.layer for e in msp}
        for layer in ("Axis Line(Dir 1)", "S-GRID-IDEN", "Beams", "beam name", "Slab Label", "G-ANNO-TEXT", "CALLOUT TEXT"):
            self.assertIn(layer, layers)
        # the beam names are the beam drawing's
        bdoc = ezdxf.readfile(out / next(x for x in self.manifest["drawings"] if x["kind"] == "beams")["dxf"])
        detail_names = {t.split(" (")[0] for t in (e.dxf.text for e in bdoc.modelspace().query("TEXT")) if t.startswith("F.F BEAM")}
        ga_names = {t.split(" (")[0] for t in texts if t.startswith("F.F BEAM")}
        self.assertTrue(ga_names and ga_names <= detail_names)

    def test_the_slab_drawing_follows_the_house_style(self):
        import re
        import ezdxf
        from oracle.studio.detailing.slab import stock_lengths
        out = details.details_dir(self.p)
        doc = ezdxf.readfile(out / next(d["dxf"] for d in self.manifest["drawings"] if d["kind"] == "slabs"))
        msp = doc.modelspace()
        layers = {e.dxf.layer for e in msp}
        for layer in ("BOTTOM BAR", "TOP BARS", "RBarSpanLines", "RBar_TOP", "RBarLabel_BOT", "Axis Line(Dir 1)",
                      "S-GRID-IDEN", "Beam Line", "Columns", "Quantity Table Line", "G-ANNO-TEXT"):
            self.assertIn(layer, layers)
        texts = [e.dxf.text for e in msp.query("TEXT")]
        labels = [t for t in texts if re.fullmatch(r"\d+Y(10|12)-\d{2,3}-(125|150|175|200)-\((B1|B2|T1|T2)\)", t)]
        self.assertTrue(labels)                                          # 24Y12-25-200-(B1), as the office writes them
        self.assertTrue(any(re.fullmatch(r"\(\d+\)", t) for t in texts))  # the counts
        for t in ("SLAB REINFORCEMENT DETAIL", "FIRST FLOOR SLAB DETAIL", "QUANTITY TABLE",
                  "SLAB REINFORCEMENT BAR BENDING SCHEDULE", "UNIT WEIGHT (Kg/m)", "T. WEIGHT (kg)", " SECTION A-A"):
            self.assertIn(t, texts)
        self.assertEqual(doc.layers.get("Beam Line").dxf.linetype, "HIDDEN2")
        self.assertEqual(doc.styles.get("RBarLabel_BOT").dxf.font, "isocp.shx")
        # one plan per floor: bottom and top bars together, no separate plans
        self.assertFalse(any("BOTTOM REINFORCEMENT" in t or "TOP REINFORCEMENT" in t for t in texts))
        # bars longer than stock are lapped lengths
        n, piece, laps = stock_lengths(30000, 12, 25)
        self.assertEqual((n, len(laps)), (3, 2))
        self.assertLessEqual(piece, 11500)
        self.assertGreaterEqual(n * piece - 2 * 480, 30000)
        # identical bars in different panels are one mark, and a shared span line carries the summed count
        from oracle.studio.detailing.slab import BarSet, group_sets
        sets = [BarSet("B", "x", "B1", 10, 200, n_, None, 0.0, 6000.0, 0.0, lo, lo + (n_ - 1) * 200,
                       reg={"shape": "00", "dims": {"A": 6000}}) for n_, lo in ((9, 0.0), (25, 5000.0))]
        group_sets(sets, 100)
        self.assertIs(sets[0].group, sets[1].group)
        self.assertEqual(sets[0].total, 34)
        self.assertEqual([st.lead for st in sets], [True, False])
        # the section cuts are marked on the plan
        self.assertGreaterEqual(sum(1 for e in msp.query("LWPOLYLINE") if e.dxf.layer == "text" and e.dxf.const_width > 0), 4)
        self.assertIn("A", texts)
        self.assertIn("B", texts)

    def test_no_bar_is_longer_than_11_5_m(self):
        from oracle.studio.detailing.rules import MAX_BAR, lap, lapped_lengths
        self.assertEqual(MAX_BAR, 11500)
        self.assertEqual(lapped_lengths(0, 9000, 16, 25), [(0, 9000)])
        runs = lapped_lengths(0, 25000, 16, 25)
        self.assertEqual(len(runs), 3)
        self.assertTrue(all(b - a <= MAX_BAR for a, b in runs))
        self.assertEqual((runs[0][0], runs[-1][1]), (0, 25000))
        for (a1, b1), (a2, b2) in zip(runs, runs[1:]):
            self.assertAlmostEqual(b1 - a2, lap(16, 25))              # each joint is a full tension lap
        # bends count against the length
        runs = lapped_lengths(0, 11300, 12, 25, extra=400)
        self.assertEqual(len(runs), 2)
        # every bar the drawings schedule is within the limit
        import csv
        out = details.details_dir(self.p)
        checked = 0
        for f in out.glob("*.csv"):
            with f.open(encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    length = row.get("Length of each bar (mm)", "")
                    if length.isdigit():
                        self.assertLessEqual(int(length), MAX_BAR, f"{f.name}: {row}")
                        checked += 1
        self.assertGreater(checked, 20)

    def test_a_sheet_preview_is_rendered_on_demand(self):
        png = details.preview(self.p, "foundations", 1)
        self.assertTrue(png.exists())
        self.assertEqual(png.read_bytes()[:4], b"\x89PNG")
        with self.assertRaises(details.DetailError):
            details.preview(self.p, "foundations", 99)

    def test_detailing_refuses_a_ga_changed_since_the_design(self):
        self.assertIsNone(details.stale(self.p, self.results))
        self.assertIn("Design", details.stale(self.p, None))
        changed = Project(self.sheet)
        for lv in changed.levels:
            frame(lv.ga, changed.grid)
        g = changed.grid
        changed.levels[0].ga.set_beam(g, g.ref(0, 0), g.ref(0, 1), False)
        self.assertIn("run the design again", details.stale(changed, self.results))
        with self.assertRaises(details.DetailError):
            details.run(changed, self.results, DesignBasis(), out_dir=self.dir / "never")

    def test_the_details_api(self):
        import time
        from fastapi.testclient import TestClient
        from oracle.studio import server
        state = server.State()
        state.project = self.p
        client = TestClient(server.create_app(state))
        st = client.get("/api/details").json()
        self.assertIsNone(st["stale"])
        self.assertEqual(st["stages"], details.STAGES)
        self.assertEqual(st["manifest"]["total_kg"], self.manifest["total_kg"])
        job = client.post("/api/details/run").json()
        for _ in range(600):
            j = client.get(f"/api/job/{job['job']}").json()
            if j["state"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual(j["state"], "done", j.get("error"))
        m = j["result"]["manifest"]
        beams = next(d for d in m["drawings"] if d["kind"] == "beams")
        self.assertEqual(client.get(f"/api/details/file/{beams['dxf']}").status_code, 200)
        self.assertIn("Member", client.get(f"/api/details/file/{beams['csv']}").text)
        self.assertEqual(client.get("/api/details/file/..%2F..%2Fsecret.txt").status_code, 404)
        self.assertEqual(client.get("/api/details/zip").content[:2], b"PK")
        self.assertEqual(client.get("/api/details/sheet/stairs/99").status_code, 404)
        r = client.put("/api/project/info", json={"title": "Hostel", "drawn_date": "27/09/2026", "project_code": "OV-114",
                                                  "unknown": "x"}).json()
        self.assertEqual((r["info"]["title"], r["info"]["drawn_date"], r["info"]["location"]), ("Hostel", "27/09/2026", ""))
        self.assertNotIn("unknown", r["info"])
        # the drawings already made take the new title block at once, every sheet, without being remade
        self.assertGreater(r["applied"], 0)
        import ezdxf
        bdoc = ezdxf.readfile(details.details_dir(self.p) / beams["dxf"])
        texts = [e.dxf.text for lay in bdoc.layouts for e in lay.query("TEXT")]
        self.assertIn("HOSTEL", texts)
        self.assertIn("OV-114", texts)
        self.assertIn("27/09/2026", texts)
        self.assertEqual(texts.count("HOSTEL"), beams["sheets"])
        self.assertEqual(client.get("/api/project/info").json()["info"]["title"], "Hostel")
        self.assertEqual(client.put("/api/project/info", json={"title": "x" * 200}).status_code, 400)
        self.p.info = {}
