"""Tests for Oracle Studio's reinforcement in 3D (tests/test_studio_rebar3d.py)

Protects:
    oracle.studio.detailing.rebar3d and its use by the detail drawings: bends at the BS 8666 radius (the arc meets
    both legs at the right distance from the corner); a corner bar sits in its link's bend, touching it; a link
    as drawn is as long as the schedule's cutting length for it (2(A + B) + 20 dia); every bar of the drawings is in
    3D with the mark, size, shape and cutting length its drawing's bar schedule gives it; the bars of the test
    building stand in its concrete (beam bars within the beam, pad bars within the pad); the clash check finds two
    bars in the same place, and does not take touching bars or a lap for a clash; the 3D bars are reported stale
    once the design runs again.

Test type:
    Unit (geometry, clashes) and integration (the synthetic two-storey building, designed from its STAAD report and
    detailed).

Dependencies:
    oracle.studio.detailing.rebar3d, run; tests.test_studio (the drawing); tests/fixtures/studio_two_storey.ANL.
"""

import csv
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oracle.studio import design, project as project_mod
from oracle.studio.detailing import rebar3d as r3
from oracle.studio.detailing import run as drun
from oracle.studio.detailing.rules import shape_length
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from oracle.studio.staad import DesignBasis
from tests.test_studio import build_drawing, frame
from tests.tiers import tier

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _length(path):
    return sum(math.dist(p, q) for p, q in zip(path, path[1:]))


@tier("unit")
class Geometry(unittest.TestCase):
    def test_a_bend_is_an_arc_at_the_bs8666_radius(self):
        r = r3.radius(16)                                   # 2 x 16 former + 8 = 40 on the centre line
        self.assertEqual(r, 40)
        p = r3.fillet([(0, 0, 500), (0, 0, 0), (1000, 0, 0)], r)
        self.assertEqual(p[1], [0.0, 0.0, 40.0])            # the arc leaves the leg 40 from the corner
        self.assertEqual(p[-2], [40.0, 0.0, 0.0])
        for q in p[1:-1]:                                   # every point of the arc is r from its centre
            self.assertAlmostEqual(math.dist(q, (40, 0, 40)), 40, delta=0.2)

    def test_a_corner_bar_sits_in_the_bend_of_its_link(self):
        c, ld, db = 40, 10, 16
        inset = r3.corner_inset(c, ld, db)
        self.assertGreater(inset, c + ld + db / 2)          # further in than against straight legs
        loop = r3.fillet(r3.link_loop(225 - 2 * c - ld, 225 - 2 * c - ld, ld), r3.radius(ld, "R"))
        bar = (-112.5 + inset, 112.5 - inset)
        d = min(math.dist((p[0], p[1]), bar) for p in loop)
        self.assertAlmostEqual(d, (ld + db) / 2, delta=0.5)  # touching, not through it

    def test_a_link_drawn_is_as_long_as_its_cutting_length(self):
        for A, B, d in ((145, 145, 10), (175, 400, 10), (175, 700, 10)):
            path = r3.fillet(r3.link_loop(A - d, B - d, d), r3.radius(d, "R"))
            self.assertAlmostEqual(_length(path), shape_length("51", d, A, B), delta=30)


@tier("unit")
class Clashes(unittest.TestCase):
    def bar(self, path, dia=16, layer="B", el="beam", at=((0, 0, 0),)):
        return {"el": el, "layer": layer, "shape": "00", "dia": dia, "kind": "Y", "label": "x", "path": path,
                "at": [list(a) for a in at]}

    def test_two_bars_through_one_place_clash(self):
        a = self.bar([[0, 0, 0], [1000, 0, 0]])
        b = self.bar([[500, -500, 5], [500, 500, 5]], layer="T")
        found = r3.clashes([a, b])
        self.assertEqual(sum(g["count"] for g in found), 1)
        self.assertAlmostEqual(found[0]["at"][0][0], 500, delta=20)

    def test_touching_bars_and_laps_are_not_clashes(self):
        a = self.bar([[0, 0, 0], [1000, 0, 0]])
        b = self.bar([[500, -500, 16], [500, 500, 16]], layer="T")       # crossing, touching
        lap = self.bar([[800, 4, 0], [2000, 4, 0]])                         # a lap laid alongside
        self.assertEqual(r3.clashes([a, b, lap]), [])


@tier("unit")
class TheBuildingsBars(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        cls.patch = mock.patch.object(project_mod, "PROJECT_DIR", tmp)
        cls.patch.start()
        p = Project(open_sheet(build_drawing(tmp / "two storey.dxf")))
        for lv in p.levels:
            frame(lv.ga, p.grid)
        cls.basis = DesignBasis()
        cls.results = design.run(p, cls.basis, anl_text=(FIXTURES / "studio_two_storey.ANL").read_text(encoding="latin-1"))
        cls.manifest = drun.run(p, cls.results, cls.basis)
        cls.project = p
        cls.rebar = drun.load_rebar(p, cls.results)

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.tmp.cleanup()

    def schedule(self, number):
        d = next(x for x in self.manifest["drawings"] if x["number"] == number)
        with open(drun.details_dir(self.project) / d["csv"], encoding="utf-8") as fh:
            return [row for row in csv.DictReader(fh) if row.get("Bar mark")]

    def test_every_drawing_gives_its_bars(self):
        sets = self.rebar["sets"]
        self.assertIsNone(self.rebar["stale"])
        self.assertEqual({s["el"] for s in sets}, {"beam", "column", "slab", "stair", "foundation"})
        self.assertTrue(all(s["mark"] and s["length"] > 0 and len(s["path"]) >= 2 for s in sets))

    def test_each_bar_is_its_schedules_bar(self):
        for number, el in (("S-201", "beam"), ("S-401", "slab"), ("S-101", "foundation")):
            rows = {(r["Bar mark"], r["Type & size"], int(r["Length of each bar (mm)"]), r["Shape code"]) for r in self.schedule(number)}
            mine = [s for s in self.rebar["sets"] if s["el"] == el and s["drawing"] == number]
            self.assertTrue(mine, number)
            for s in mine:
                self.assertIn((s["mark"], f"{s['kind']}{s['dia']}", s["length"], s["shape"]), rows, (number, s["label"]))
        cols = {(r["Bar mark"], int(r["Length of each bar (mm)"])) for r in self.schedule("S-301")}
        for s in (s for s in self.rebar["sets"] if s["el"] == "column"):
            n_type = s["label"].split("-C")[1].split("-")[0]
            self.assertIn((f"C{n_type}-{s['mark']}", s["length"]), cols, s["label"])
        stairs = {(r["Bar mark"], int(r["Length of each bar (mm)"])) for r in self.schedule("S-501")}
        for s in (s for s in self.rebar["sets"] if s["el"] == "stair"):
            st = s["member"].split()[0]                                  # "ST1 flight 1"
            self.assertIn((f"{st}-{s['mark']}", s["length"]), stairs, s["label"])

    def test_a_straight_bar_is_drawn_its_scheduled_length(self):
        for s in self.rebar["sets"]:
            if s["shape"] == "00" and s["el"] in ("slab", "foundation"):
                self.assertAlmostEqual(_length(s["path"]), s["length"], delta=30, msg=s["label"])

    def test_the_bars_stand_in_their_concrete(self):
        b = self.basis
        lvr = self.results["levels"][0]
        z_top = lvr["elevation"] * 1000
        for s in (s for s in self.rebar["sets"] if s["el"] == "beam" and s["level"] == 0):
            for a in s["at"]:
                for p in s["path"]:
                    z = p[2] + a[2]
                    self.assertLessEqual(z, z_top - b.cover_beam + 1, s["label"])
                    self.assertGreaterEqual(z, z_top - 900, s["label"])
        top = -b.foundation_depth * 1000
        for s in (s for s in self.rebar["sets"] if s["el"] == "foundation" and s["label"].endswith("B")):
            for p in s["path"]:
                self.assertLessEqual(p[2], top - b.cover_foundation + 1, s["label"])

    def test_the_bars_go_stale_when_the_design_runs_again(self):
        again = dict(self.results, ran="later")
        self.assertIn("design has run again", drun.load_rebar(self.project, again)["stale"])

    def test_the_clash_check_runs_with_the_drawings(self):
        cl = self.rebar["clashes"]
        self.assertIsInstance(cl, list)
        for g in cl:
            self.assertGreater(g["count"], 0)
            self.assertTrue(g["at"])
            self.assertIn(" meet ", g["what"])


if __name__ == "__main__":
    unittest.main()
