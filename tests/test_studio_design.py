"""Tests for Oracle Studio's analysis and design phase (tests/test_studio_design.py)

Protects:
    BS 8110 design (oracle.studio.bs8110): singly and doubly reinforced flexure against a textbook result,
    the Table 3.8 concrete shear stress, beam design end to end (bars that fit, links from shear,
    deflection, a failure that suggests a bigger section), column design (minimum eccentricity,
    slenderness, capacity growing with steel, congestion flagged), and the Table 3.15 slab-to-beam
    coefficients. The STAAD side (oracle.studio.staad): the report parser on a real STAAD.Pro V8i report,
    the model written from a GA (members, supports, loads that add up), and design of every beam and column
    from a real STAAD report of the synthetic two-storey building (oracle.studio.design). With STAAD.Pro
    installed, the release tier also runs the engine for real.

Test type:
    Unit (the design rules) and integration (model, report and design on the synthetic drawing); one
    release test needs STAAD.Pro.

Dependencies:
    oracle.studio.bs8110, staad, design; tests/fixtures/staad_small_frame.ANL and studio_two_storey.ANL
    (reports written by STAAD.Pro V8i SS6).
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oracle.studio import bs8110 as bs
from oracle.studio import design, project as project_mod
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from oracle.studio.staad import DesignBasis, build_model, find_engine, parse_anl, run_engine, write_std
from tests.test_studio import build_drawing, frame
from tests.tiers import tier

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@tier("unit")
class BS8110Design(unittest.TestCase):
    def setUp(self):
        self.m = bs.Materials()

    def test_flexure_matches_the_textbook(self):
        # b = 300, d = 440, M = 165 kNm, fcu 25, fy 460: K = 0.114, z = 375 mm, As = 1100 mm² (0.87 fy)
        f = bs.flexure(165, 300, 440, 25, 460)
        self.assertAlmostEqual(f["K"], 0.1136, places=3)
        self.assertAlmostEqual(f["As"], 1100, delta=3)
        self.assertFalse(f["doubly"])

    def test_beyond_k_prime_needs_compression_steel(self):
        f = bs.flexure(300, 225, 400, 25, 460)
        self.assertTrue(f["doubly"])
        self.assertGreater(f["As2"], 0)

    def test_table_3_8_concrete_shear_stress(self):
        # 100As/bd = 1, d = 400, fcu 25: vc = 0.79 × 1 × 1 / 1.25 = 0.632 N/mm²
        self.assertAlmostEqual(bs.vc_table38(0.01 * 250 * 400, 250, 400, 25), 0.632, places=3)

    def test_a_beam_is_designed_with_bars_that_fit(self):
        r = bs.design_beam(5000, 225, 450, 39.7, 67.6, 126.4, 135.7, self.m, continuous=True)
        self.assertTrue(r.ok, r.problems)
        for pick, where in ((r.top_start, "start"), (r.bottom, "span"), (r.top_end, "end")):
            self.assertGreaterEqual(pick[2], r.as_req[where])
            self.assertTrue(bs.fits(pick[0], pick[1], 225, self.m, 10))
        self.assertLessEqual(r.links[1], 0.75 * r.d)
        self.assertTrue(any("Table 3.10" in line for line in r.calc))

    def test_an_overloaded_beam_fails_and_suggests_a_deeper_one(self):
        r = bs.design_beam(7425, 225, 500, 133, 290, 224, 264, self.m, continuous=True)
        self.assertFalse(r.ok)
        self.assertIsNotNone(r.suggest)
        self.assertGreater(r.suggest[1], 500)
        self.assertTrue(bs.design_beam(7425, *r.suggest, 133, 290, 224, 264, self.m, continuous=True).ok)

    def test_a_long_shallow_beam_fails_deflection(self):
        r = bs.design_beam(8000, 225, 300, 5, 45, 5, 30, self.m, continuous=False)
        self.assertTrue(any("Deflection" in p for p in r.problems))

    def test_column_design(self):
        c = bs.design_column(1200, 40, 15, 300, 300, 2700, self.m)
        self.assertTrue(c.ok, c.problems)
        self.assertFalse(c.slender)
        self.assertGreaterEqual(c.bars[2], c.as_req)
        self.assertGreaterEqual(c.bars[2], 0.004 * 300 * 300)
        tiny = bs.design_column(200, 0, 0, 300, 300, 2700, self.m)
        self.assertTrue(any("0.05h" in line for line in tiny.calc))       # minimum eccentricity still applies
        slender = bs.design_column(300, 10, 5, 225, 225, 5000, self.m)
        self.assertTrue(slender.slender)

    def test_capacity_grows_with_steel_and_congestion_is_flagged(self):
        low = bs.column_moment_capacity(800e3, 300, 300, 58, 300, 25, 460)
        high = bs.column_moment_capacity(800e3, 300, 300, 58, 900, 25, 460)
        self.assertGreater(high, low)
        c = bs.design_column(535, 48, 23, 225, 225, 3700, self.m)
        self.assertFalse(c.ok)
        self.assertIn("congested", c.problems[0])
        self.assertEqual(c.suggest, (225, 300))              # the next in the office's sequence (short, long)
        self.assertTrue(bs.design_column(535, 48, 23, 225, 300, 3700, self.m).ok)

    def test_the_office_bars_and_links(self):
        r = bs.design_beam(5000, 225, 450, 39.7, 67.6, 126.4, 135.7, self.m, continuous=True)
        for pick, where in ((r.top_start, "start"), (r.bottom, "span"), (r.top_end, "end")):
            self.assertIn(pick[1], (16, 20, 25))
            self.assertGreaterEqual(pick[2] - r.as_req[where], 100)           # the extra margin
        self.assertEqual(r.links[0], 10)
        self.assertGreaterEqual(r.links[1], 175)
        heavy = bs.design_beam(5000, 225, 450, 40, 60, 120, 260, self.m, continuous=True)
        self.assertFalse(heavy.ok)                                           # would need links closer than 175
        self.assertTrue(any("closer than 175" in p for p in heavy.problems))
        self.assertIsNotNone(heavy.suggest)
        c = bs.design_column(900, 30, 15, 225, 300, 2700, self.m)
        self.assertIn(c.bars[1], (16, 20, 25))
        self.assertEqual(c.links[0], 10)
        self.assertGreaterEqual(c.links[1], 175)

    def test_links_at_150_only_where_the_engineer_allows_it(self):
        from oracle.studio.design import _beam_question
        args = (7425, 350, 900, 150, 250, 300, 320)
        m = self.m
        r = bs.design_beam(*args, m, continuous=True)
        self.assertFalse(r.ok)
        self.assertIsNone(r.suggest)                                         # nothing standard works at 175
        beam = {"id": "1B8", "from": "A/1", "to": "A/2", "span": 7425, "section": [350, 900], "continuous": True}
        q = _beam_question(beam, r, args[3:], m, allowed=False, dismissed=False)
        self.assertEqual([o["id"] for o in q["options"]], ["allow150", "ga", "leave"])
        allow = q["options"][0]
        ok = bs.design_beam(7425, *allow["section"], 150, 250, 300, 320, m, continuous=True, link_min=150)
        self.assertTrue(ok.ok)
        self.assertEqual(ok.links[1], 150)
        self.assertIsNone(_beam_question(beam, r, args[3:], m, allowed=False, dismissed=True))   # "leave" sticks

    def test_standard_sizes(self):
        sizes = bs.column_sizes()
        self.assertEqual(sizes[:5], [(225, 225), (225, 300), (225, 350), (225, 450), (250, 250)])
        self.assertTrue(all(bs.is_column(b, h) for b, h in sizes))           # never longer than 4 × the width
        self.assertIn((250, 1000), sizes)
        self.assertNotIn((250, 1050), sizes)
        self.assertEqual(bs.beam_sizes(225, 450)[:3], [(225, 450), (225, 600), (225, 750)])
        order = bs.beam_sizes(225, 300)
        self.assertLess(order.index((225, 750)), order.index((250, 300)))  # deeper before wider
        self.assertEqual(order[-1][1], 900)                                 # 900 deep only as a last resort
        self.assertTrue(all(d in (300, 450, 600, 750, 900) and b in (225, 250, 300, 350) for b, d in order))
        r = bs.design_beam(7425, 225, 300, 60, 120, 90, 110, self.m, continuous=True)
        self.assertFalse(r.ok)
        self.assertIn(tuple(r.suggest), order)

    def test_table_3_15_coefficients(self):
        square = bs.edge_coefficients(4, 4, (True, True), (True, True))
        self.assertEqual(square["case"], 1)
        self.assertEqual(square["long"], (0.33, 0.33))
        one_way = bs.edge_coefficients(2, 6, (True, False), (True, True))
        self.assertTrue(one_way["one_way"])
        self.assertEqual(one_way["long"], (0.6, 0.4))
        self.assertEqual(one_way["short"], (0.0, 0.0))
        corner = bs.edge_coefficients(4, 5, (True, False), (True, False))
        self.assertEqual(corner["case"], 4)
        self.assertGreater(corner["long"][0], corner["long"][1])     # the continuous edge takes more


@tier("integration")
class StaadModelAndResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.drawing = build_drawing(Path(cls.tmp.name) / "two storey.dxf")
        cls.sheet = open_sheet(cls.drawing)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def framed(self) -> Project:
        p = Project(self.sheet)
        for lv in p.levels:
            frame(lv.ga, p.grid)
        return p

    def test_the_report_parser_reads_a_real_staad_report(self):
        r = parse_anl((FIXTURES / "staad_small_frame.ANL").read_text(encoding="latin-1"))
        self.assertEqual(r["errors"], [])
        (j1, f1), (j2, f2) = r["ends"][(4, 3)]
        self.assertEqual((j1, j2), (4, 5))
        self.assertAlmostEqual(f1[1], 101.01)                # shear at the start of beam 4
        self.assertAlmostEqual(f2[5], -126.43)               # moment at its end
        self.assertAlmostEqual(r["sections"][(4, 3)][0.4][4], -67.62)
        self.assertEqual(sorted(r["reactions"][3]), [1, 2, 3])
        self.assertAlmostEqual(r["reactions"][3][2][1], 280.29)

    def test_the_model_has_every_member_and_loads_that_add_up(self):
        p = self.framed()
        b = DesignBasis()
        m = build_model(p, b)
        self.assertEqual(len(m["supports"]), 9)                          # the ground-storey columns
        kinds = [x["kind"] for x in m["members"]]
        self.assertEqual(kinds.count("column"), 18)
        beams = [x for x in m["members"] if x["kind"] == "beam"]
        self.assertEqual(len({(x["level"], x["from"], x["to"]) for x in beams}), 24)   # 12 grid segments per level ...
        self.assertGreater(len(beams), 24)                               # ... split at the plate mesh
        self.assertEqual(m["elevations"], [3.0, 6.0])
        # the slabs are plates, no bigger than 1 m, covering the 10 × 8 m floor exactly
        first = [pl for pl in m["plates"] if pl["level"] == 0]
        self.assertTrue(first)
        area = 0.0
        for pl in first:
            xs = [m["nodes"][n - 1][0] for n in pl["nodes"]]
            zs = [m["nodes"][n - 1][2] for n in pl["nodes"]]
            self.assertLessEqual(max(xs) - min(xs), 1.0001)
            self.assertLessEqual(max(zs) - min(zs), 1.0001)
            area += (max(xs) - min(xs)) * (max(zs) - min(zs))
        self.assertAlmostEqual(area, 80.0, places=3)
        pressure = sum(m["plate_dead"][pl["id"]] for pl in first) / len(first)
        self.assertAlmostEqual(pressure, 0.150 * 24 + b.finishes + b.partitions)   # own weight as pressure too
        self.assertAlmostEqual(sum(m["plate_live"][pl["id"]] for pl in first) / len(first), b.imposed)
        roof = [pl for pl in m["plates"] if pl["level"] == 1]
        self.assertTrue(all(m["plate_live"][pl["id"]] == b.roof_imposed for pl in roof))   # a roof slab
        self.assertEqual(len(m["patterns"]), 6)                          # BS 8110 cl 3.2.1.2.2 arrangements
        for pat in m["patterns"]:
            self.assertTrue(0 < len(pat["loaded"]) < len(m["plates"]))
        # every plate corner is a node the beams or the other plates share: the mesh is connected to the frame
        beam_nodes = {n for x in beams for n in (x["n1"], x["n2"])}
        edge = [n for pl in first for n in pl["nodes"] if m["nodes"][n - 1][0] in (0.0, 10.0)]
        self.assertTrue(set(edge) <= beam_nodes)
        # discontinuous beam ends are pinned: the outer ends of every grid line, 2 per line, 3 + 3 lines per level
        self.assertEqual(len(m["releases"]), 2 * 6 * 2)
        std = write_std(m, b, "two storey")
        for cmd in ("STAAD SPACE", "ELEMENT INCIDENCES SHELL", "ELEMENT PROPERTY", "ELEMENT LOAD", "MEMBER RELEASE",
                    "SELFWEIGHT Y -1 LIST", "LOAD COMBINATION 100", "LOAD COMBINATION 106", "-0.4",
                    "PRINT ELEMENT STRESSES", "PERFORM ANALYSIS", "SECTION 0.4 0.5 0.6 ALL", "FINISH"):
            self.assertIn(cmd, std)
        self.assertNotIn(" FIXED", std)
        self.assertIn("PINNED", std)
        self.assertTrue(all(len(line) <= 79 for line in std.splitlines()), "STAAD reads 79 characters a line")

    def test_rectangular_columns_lie_along_their_walls_and_stand_flush(self):
        from oracle.studio.ga import column_long_axis, column_offset
        wall = {"wall": True, "beam": True, "slab": False}
        none = {"wall": False, "beam": False, "slab": False}
        slab = {"wall": False, "beam": False, "slab": True}
        # a corner: walls go +x and +y from the node, slab in the +x+y quadrant
        corner = {"-x": none, "+x": {**wall, "slab": True}, "-y": none, "+y": {**wall, "slab": True}}
        self.assertEqual(column_offset((450, 225), corner), (112.5, 0.0))   # its -x face on the wall's outer face
        self.assertEqual(column_offset((225, 225), corner), (0.0, 0.0))
        self.assertEqual(column_offset((300, 300), corner), (37.5, 37.5))
        # the middle of a perimeter wall along x: centred along it, pushed inside across it when wider than the wall
        middle = {"-x": wall, "+x": wall, "-y": none, "+y": slab}
        self.assertEqual(column_offset((450, 250), middle), (0.0, 12.5))
        self.assertEqual(column_long_axis(middle), "x")
        self.assertEqual(column_long_axis({"-x": none, "+x": none, "-y": wall, "+y": wall}), "y")
        # STAAD takes the offset and the orientation
        p = self.framed()
        g = p.grid
        p.levels[0].ga.set_size(f"col:{g.ref(0, 0)}", [450, 225], "engineer")
        m = build_model(p, DesignBasis())
        col = next(x for x in m["members"] if x["kind"] == "column" and x["level"] == 0 and x["ref"] == g.ref(0, 0))
        self.assertNotEqual(col["offset"], (0.0, 0.0))
        std = write_std(m, DesignBasis(), "t")
        self.assertIn("MEMBER OFFSETS", std)
        self.assertIn(f"{col['id']} PRIS YD 0.45 ZD 0.225", std)            # YD is the x dimension

    def test_imposed_loads_follow_the_use_of_each_panel(self):
        from oracle.studio import loads
        self.assertEqual(loads.classify("Dormitory 3"), "bedroom")
        self.assertEqual(loads.classify("Conv."), "toilet")
        self.assertEqual(loads.classify("Common Room/ Lounge"), "communal")    # "room" is a bedroom word; lounge is heavier
        self.assertEqual(loads.classify("Porter's Office"), "office")
        self.assertEqual(loads.classify("Entrance Foyer"), "circulation")
        self.assertIsNone(loads.classify("4500"))
        self.assertEqual(loads.heaviest(["bedroom", "toilet", "circulation"]), "circulation")
        self.assertEqual(loads.qk("store", DesignBasis()), 5.0)
        self.assertEqual(loads.qk("default", DesignBasis(imposed=2.0)), 2.0)
        p = self.framed()
        slabs = p.analysis()[0]["slabs"]
        bed = [s for s in slabs if s["use"] == "bedroom"]
        self.assertTrue(bed and bed[0]["use_from"] == "plan" and bed[0]["qk"] == 1.5)   # "BEDROOM" on the plan
        self.assertTrue(all(s["use"] == "roof" for s in p.analysis()[1]["slabs"]))
        # the engineer's choice wins, and reaches the STAAD plates
        g = p.grid
        p.levels[0].ga.slabs[g.bay_name(0, 0)]["use"] = "store"
        s0 = next(s for s in p.analysis()[0]["slabs"] if [0, 0] in s["bays"])
        self.assertEqual((s0["use"], s0["use_from"], s0["qk"]), ("store", "engineer", 5.0))
        m = build_model(p, DesignBasis())
        self.assertTrue(any(m["plate_live"][pl["id"]] == 5.0 for pl in m["plates"] if pl["panel"] == s0["id"]))

    def test_a_bay_without_a_name_takes_the_nearest_one_in_sight(self):
        from oracle.studio.ga import _room_in_sight
        from oracle.studio.grid import PlanFacts
        # two rooms side by side, a wall between them at x = 4000
        facts = PlanFacts({}, {}, [((4000, 0), (4000, 8000))], [], [(500, 6000, "Bedroom 1"), (6000, 6000, "Store")])
        # the store's name is nearer (2.5 m against 3.0 m), but behind the wall
        self.assertEqual(_room_in_sight(facts, (3500, 6000)), ("bedroom", "Bedroom 1"))
        self.assertEqual(_room_in_sight(facts, (4500, 6000)), ("store", "Store"))
        self.assertIsNone(_room_in_sight(PlanFacts({}, {}, [], [], [(99000, 0, "Bedroom")]), (0, 0)))   # too far

    def test_the_report_gives_every_load_arrangement(self):
        r = parse_anl((FIXTURES / "studio_two_storey.ANL").read_text(encoding="latin-1"))
        for what in ("ends", "sections", "elements"):
            self.assertEqual(sorted({load for _, load in r[what]}), list(range(100, 107)), what)
        self.assertTrue({1, 2, 3, 100} <= set(r["reactions"]))

    def test_the_engineer_adds_and_removes_a_grid_line(self):
        p = self.framed()
        g = p.grid
        n_v = len(g.v)
        x = (g.v[0].pos + g.v[1].pos) / 2
        label = p.add_grid("V", x, "1a")
        self.assertEqual(label, "1a")
        self.assertEqual(len(p.grid.v), n_v + 1)
        ga = p.levels[0].ga
        # the beams and bays it crosses are split at it; nothing else changes
        self.assertTrue(any("1a" in key for key in ga.beams))
        self.assertTrue(any("1a" in name for name in ga.slabs))
        res = p.analysis()[0]
        self.assertEqual(sum(1 for b in res["beams"] if "1a" in (b["from"] + b["to"])), 0)   # no column there: runs straight
        with self.assertRaises(ValueError):
            p.add_grid("V", x + 50)                              # too close to 1a
        with self.assertRaises(ValueError):
            p.add_grid("H", 500, "1a")                            # the label is taken
        # undo takes it away with the GA as it was; redo brings it back
        p.checkpoint()
        p.add_grid("H", (g.h[0].pos + g.h[1].pos) / 2, "Z")
        self.assertTrue(p.undo())
        self.assertFalse(any(a.label == "Z" for a in p.grid.h))
        self.assertTrue(p.redo())
        self.assertTrue(any(a.label == "Z" for a in p.grid.h))
        # a column on it stops its removal; without one the beams and slabs join up again
        ga = p.levels[0].ga                                       # undo/redo restored fresh copies
        ref = p.grid.ref(1, 0)                                    # vertical line 1 is now 1a
        ga.toggle_column(p.grid, ref)
        with self.assertRaises(ValueError):
            p.remove_grid("1a")
        ga.toggle_column(p.grid, ref)
        before = len(ga.slabs)
        p.remove_grid("1a")
        self.assertFalse(any("1a" in key for key in p.levels[0].ga.beams))
        self.assertLess(len(p.levels[0].ga.slabs), before)
        self.assertEqual(len(p.grid.v), n_v)
        self.assertEqual(len(p.analysis()[0]["beams"]), len(self.framed().analysis()[0]["beams"]))

    def test_a_rename_that_sorts_the_other_way_keeps_every_beam(self):
        # beam segments are keyed by their two ends in text order (Da/1 after D/1, but C'/1 before it), so a new
        # name can flip a key's order: the beams on the line must all still be found, and nothing else change
        p = self.framed()
        g, ga = p.grid, p.levels[0].ga
        before = p.analysis()[0]
        old = g.h[1].label
        on_it = [k for k in ga.beams if old in k.replace("~", "/").split("/")]
        flips = lambda new: sum((a.replace(old, new) < b.replace(old, new)) != (a < b)    # noqa: E731
                                for a, b in (k.split("~") for k in on_it))
        new = next(n for n in ("0", "A0", "Z9", "zz") if flips(n) and all(a.label != n for a in g.v + g.h))
        p.rename_grid(old, new)
        self.assertTrue(all(k == "~".join(sorted(k.split("~"))) for k in ga.beams))
        after = p.analysis()[0]
        self.assertEqual([(b["span"], b["section"]) for b in after["beams"]], [(b["span"], b["section"]) for b in before["beams"]])
        self.assertEqual(len(after["slabs"]), len(before["slabs"]))
        self.assertEqual(len(after["issues"]), len(before["issues"]))

    def test_the_engineer_renames_and_deletes_drawing_grid_lines(self):
        p = self.framed()
        g, ga = p.grid, p.levels[0].ga
        old = g.v[1].label
        on_it = [k for k in list(ga.columns) + list(ga.beams) if old in k.replace("~", "/").split("/")]
        self.assertTrue(on_it)
        p.rename_grid(old, "Q9")
        self.assertEqual(g.v[1].label, "Q9")
        keys = list(ga.columns) + list(ga.beams)
        self.assertFalse(any(old in k.replace("~", "/").split("/") for k in keys))
        self.assertEqual(sum("Q9" in k for k in keys), len(on_it))
        with self.assertRaises(ValueError):
            p.rename_grid("Q9", g.v[0].label)                     # the label is taken
        # primed labels as drawings write them: renaming 7` leaves 7`` and everything on it alone
        h0, h1 = g.h[0].label, g.h[1].label
        p.rename_grid(h0, "7`")
        p.rename_grid(h1, "7``")
        keys = lambda: list(ga.columns) + list(ga.beams)              # noqa: E731
        on_twin = sum(k.count("7``") for k in keys())
        self.assertTrue(on_twin)
        p.rename_grid("7`", "R")
        self.assertEqual(sum(k.count("7``") for k in keys()), on_twin)   # every 7`` untouched
        self.assertFalse(any("R`" in k for k in keys()))                 # and none half-renamed
        self.assertTrue(any("R" in k.replace("Q9", "").split("/") or "~R/" in k for k in keys()))
        self.assertTrue(any(a.label == "7``" for a in g.h))
        p.rename_grid("R", "7`")                                  # and back again, primes and all
        p.rename_grid("7`", h0)
        p.rename_grid("7``", h1)
        p.analysis()
        # a line from the drawing can go, once no column stands on it
        mid = g.v[2].label
        for lv in p.levels:
            for ref in [r for r in lv.ga.columns if mid in r.split("/")]:
                lv.ga.toggle_column(g, ref)
        p.remove_grid(mid)
        self.assertFalse(any(a.label == mid for a in p.grid.v))
        p.analysis()
        # both survive the grid being read from the drawing again (as when the project is reopened)
        n_v = len(p.grid.v)
        p.setup(keep={lv.ga.plan_id: lv.ga for lv in p.levels})
        self.assertEqual(len(p.grid.v), n_v)
        self.assertEqual(p.grid.v[1].label, "Q9")
        self.assertFalse(any(a.label == mid for a in p.grid.v))

    def test_sizes_follow_the_office_sections(self):
        from oracle.studio.server import check_size
        check_size("beam:A/1-A/2", 225, 450)
        check_size("beam:A/1-A/2", 350, 900)
        check_size("col:A/1", 300, 1200)
        for key, b, h in (("beam:A/1-A/2", 225, 500), ("beam:A/1-A/2", 400, 450), ("col:A/1", 200, 300),
                          ("col:A/1", 225, 600), ("col:A/1", 300, 1250)):
            with self.assertRaises(ValueError, msg=(key, b, h)):
                check_size(key, b, h)

    def test_every_beam_and_column_is_designed_from_the_staad_report(self):
        p = self.framed()
        with mock.patch.object(project_mod, "PROJECT_DIR", Path(self.tmp.name) / "projects"):
            out = design.run(p, DesignBasis(), anl_text=(FIXTURES / "studio_two_storey.ANL").read_text(encoding="latin-1"))
            self.assertEqual(design.load_results(p)["counts"], out["counts"])
        self.assertEqual(out["counts"]["beams"], 24)                     # a column at every node: 12 spans per level
        self.assertEqual(out["counts"]["columns"], 18)
        self.assertEqual(len(out["reactions"]), 9)
        self.assertGreater(out["totals"]["uls"], out["totals"]["dead"])
        beam = out["levels"][0]["beams"][0]
        self.assertGreater(beam["forces"]["m_span"], 0)
        self.assertTrue(beam["bottom"]["text"].startswith(str(beam["bottom"]["n"]) + "Y"))
        interior = next(c for c in out["levels"][0]["columns"] if c["ref"] == "B/2")
        corner = next(c for c in out["levels"][0]["columns"] if c["ref"] == "A/1")
        self.assertGreater(interior["forces"]["N"], corner["forces"]["N"])

    def test_members_are_designed_for_the_envelope_of_the_patterns(self):
        p = self.framed()
        with mock.patch.object(project_mod, "PROJECT_DIR", Path(self.tmp.name) / "projects"):
            out = design.run(p, DesignBasis(), anl_text=(FIXTURES / "studio_two_storey.ANL").read_text(encoding="latin-1"))
        beams = out["levels"][0]["beams"]
        self.assertTrue(all(b["governs"] for b in beams))
        self.assertTrue(any(c != 100 for b in beams for c in b["governs"].values()))    # some pattern governs somewhere
        for b in beams:
            top = max(e[1] for e in b["envelope"])
            self.assertAlmostEqual(b["forces"]["m_span"], max(0.0, top), delta=0.11)
            self.assertGreaterEqual(b["forces"]["m_span"], max(q[1] for q in b["diagram"]) - 0.11)
        plates = out["levels"][0]["slabs"]
        self.assertTrue(all(s["plate"] and s["plate"]["sag"]["x"] > 0 for s in plates))
        self.assertEqual(out["model"]["patterns"][0], "alternate bays across x (odd)")

    def test_every_design_updates_the_ga(self):
        p = self.framed()
        lv = p.levels[0].ga
        fake = {"levels": [{"plan_id": lv.plan_id, "beams": [
            {"ok": False, "id": "1B1", "key": "beam:A/1-A/3", "from": "A/1", "to": "A/3", "section": [225, 450], "suggest": [225, 600]},
            {"ok": True, "id": "1B2", "key": "beam:B/1-B/3", "from": "B/1", "to": "B/3", "section": [225, 450], "suggest": None}],
            "columns": []}]}
        changed = design.update_ga(p, fake, DesignBasis())
        self.assertEqual(changed[0], "1B1: 225×450 → 225×600")
        self.assertEqual((lv.sizes["beam:A/1-A/3"], lv.sized("beam:A/1-A/3")), ([225, 600], "design"))
        self.assertNotIn("beam:B/1-B/3", lv.sizes)
        # a slab that has to be thicker than the GA's goes into the GA too
        lv.set_size(f"slab:{p.analysis()[0]['slabs'][0]['id']}", [100, 100], "engineer")
        changed = design.update_ga(p, fake, DesignBasis())
        self.assertTrue(any(c.startswith("slab ") and c.endswith("mm") for c in changed))

    def test_suggested_sizes_go_into_the_ga(self):
        p = self.framed()
        fake = {"levels": [{"plan_id": p.levels[0].ga.plan_id, "beams": [
            {"ok": False, "key": "beam:A/1-A/3", "suggest": [225, 600]}], "columns": []}]}
        self.assertEqual(design.apply_suggestions(p, fake), 1)
        self.assertEqual(p.levels[0].ga.sizes["beam:A/1-A/3"], [225, 600])


@tier("release")
class RealStaad(unittest.TestCase):
    def test_staad_runs_headless_on_a_path_with_spaces(self):
        if not find_engine():
            self.skipTest("STAAD.Pro is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "a folder with spaces"
            folder.mkdir()
            std = folder / "frame.std"
            std.write_text(_SMALL_FRAME)
            text = run_engine(std, timeout=120)
            r = parse_anl(text)
            self.assertEqual(r["errors"], [])
            self.assertAlmostEqual(r["reactions"][3][2][1], 280.29, places=1)
            self.assertTrue((folder / "frame.ANL").exists())


_SMALL_FRAME = """STAAD SPACE
UNIT METER KN
JOINT COORDINATES
1 0 0 0; 2 5 0 0; 3 10 0 0; 4 0 3 0; 5 5 3 0; 6 10 3 0;
MEMBER INCIDENCES
1 1 4; 2 2 5; 3 3 6; 4 4 5; 5 5 6;
DEFINE MATERIAL START
ISOTROPIC CONCRETE
E 2.17185e+007
POISSON 0.17
DENSITY 23.5616
ALPHA 1e-005
DAMP 0.05
END DEFINE MATERIAL
MEMBER PROPERTY BRITISH
1 TO 3 PRIS YD 0.3 ZD 0.3
4 5 PRIS YD 0.45 ZD 0.225
CONSTANTS
MATERIAL CONCRETE ALL
SUPPORTS
1 TO 3 FIXED
LOAD 1 LOADTYPE Dead TITLE DEAD
SELFWEIGHT Y -1
MEMBER LOAD
4 5 UNI GY -20
LOAD 2 LOADTYPE Live TITLE LIVE
MEMBER LOAD
4 5 UNI GY -10
LOAD COMBINATION 3 ULS
1 1.4 2 1.6
PERFORM ANALYSIS
LOAD LIST 3
PRINT SUPPORT REACTION ALL
FINISH
"""


if __name__ == "__main__":
    unittest.main()
