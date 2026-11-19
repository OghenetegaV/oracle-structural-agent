"""Tests for Oracle Studio's 3D structural model (tests/test_studio_model3d.py)

Protects:
    oracle.studio.model3d: every column, beam and slab of every framing level at its GA size and level; columns
    running from the top of the footings (ground storey) or the slab below; the walls under the first-floor beams
    standing on their strips; the staircase's flights as closed stepped profiles rising the storey; the foundation
    only once the design has run, at the office's levels; a member resized since the design shown as not designed;
    and the /api/model3d route.

Test type:
    Integration, on the synthetic two-storey drawing and the STAAD report of it (tests/fixtures/studio_two_storey.ANL).

Dependencies:
    oracle.studio.model3d, design, server; tests.test_studio (the drawing).
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oracle.studio import design, model3d, project as project_mod
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from oracle.studio.staad import DesignBasis
from tests.test_studio import build_drawing, frame
from tests.tiers import tier

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@tier("unit")
class Model3D(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.sheet = open_sheet(build_drawing(Path(cls.tmp.name) / "two storey.dxf"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def framed(self) -> Project:
        p = Project(self.sheet)
        for lv in p.levels:
            frame(lv.ga, p.grid)
        return p

    def designed(self, p):
        with mock.patch.object(project_mod, "PROJECT_DIR", Path(self.tmp.name)):
            return design.run(p, DesignBasis(), anl_text=(FIXTURES / "studio_two_storey.ANL").read_text(encoding="latin-1"))

    def test_the_frame_is_every_member_at_its_size_and_level(self):
        p = self.framed()
        b = DesignBasis()
        m = model3d.build(p, b)
        res = p.analysis()
        self.assertEqual([lv["z"] for lv in m["levels"]], [3000.0, 6000.0])
        top_ftg = -b.foundation_depth * 1000                         # the top of the footings, below the ground floor
        for k, lv in enumerate(m["levels"]):
            self.assertEqual(len(lv["columns"]), len(res[k]["columns"]))
            self.assertEqual(len(lv["beams"]), len(res[k]["beams"]))
            self.assertEqual({s["id"] for s in lv["slabs"]}, {s["id"] for s in res[k]["slabs"]})
            for c in lv["columns"]:
                self.assertEqual(c["z1"], lv["z"])
                self.assertEqual(c["z0"], top_ftg if k == 0 else m["levels"][k - 1]["z"])
            for bm, ga in zip(lv["beams"], res[k]["beams"]):
                self.assertEqual((bm["w"], bm["h"]), tuple(ga["section"]))
                self.assertEqual(bm["key"], ga["key"])                   # the 3D view edits through the GA's keys
        self.assertIsNone(m["foundation"])                              # no reactions yet
        self.assertTrue(any("foundations appear" in n for n in m["notes"]))
        # the office's walls: one under every first-floor beam, on its strip, up to the beam's soffit
        self.assertTrue(m["walls"])
        for w in (w for w in m["walls"] if w["storey"] == 0):
            self.assertEqual(w["z0"], top_ftg - 300 + 225)
            self.assertLess(w["z1"], 3000.0)

    def test_the_stair_rises_the_storey_in_closed_profiles(self):
        m = model3d.build(self.framed(), DesignBasis())
        self.assertEqual(len(m["stairs"]), 1)
        st = m["stairs"][0]
        self.assertEqual((st["z0"], st["z1"]), (0.0, 3000.0))
        risers = sum(f["risers"] for f in st["flights"])
        self.assertAlmostEqual(risers * st["R"], 3000.0, delta=2)
        for f in st["flights"]:
            prof = f["profile"]
            self.assertGreaterEqual(len(prof), 2 * f["risers"] + 2)
            self.assertAlmostEqual(max(z for _, z in prof), f["risers"] * st["R"], delta=1)   # the top tread
            self.assertAlmostEqual(min(z for _, z in prof), -st["waist"], delta=1)          # the waist at the foot
            self.assertEqual(abs(f["along"][0]) + abs(f["along"][1]), 1)
            self.assertNotEqual(prof[0], prof[-1])                                           # closed by the shape

    def test_winders_are_treads_rising_round_the_turn(self):
        from oracle.studio.detailing.stair import Stair, from_plan
        from oracle.studio.detailing.stair_read import read_segments
        from tests.test_studio_detailing import _treads
        lines = [1000 + 300 * k for k in range(9)]
        segs = _treads("x", lines, 0, 1000) + _treads("x", lines, 1225, 2225)
        segs += [((1000, 1000), (3700, 1000)), ((1000, 1225), (3700, 1225))]          # the spine wall
        segs += [((3700, 1112), (4600, 0)), ((3700, 1112), (4600, 2225)), ((3700, 1112), (4600, 1112))]
        box = (0, 0, 4600, 2225)
        st = Stair("ST1", 3000.0, 4600, 2225, zones=[("First floor", box, "x")])
        from_plan(st, read_segments(segs, [], box), box)
        f1, f2 = st.flights
        turn = st.turns[0]
        treads = model3d._winders(st, turn, model3d._turn_level(st, turn["box"]))
        self.assertEqual(len(treads), len(turn["lines"]) + 1)
        tops = [z for _, z in treads]
        self.assertAlmostEqual(tops[0], f1.level + f1.risers * st.R)               # level with the flight arriving
        self.assertAlmostEqual(tops[-1], f2.level)                                  # the next flight's foot
        self.assertTrue(all(b - a == st.R for a, b in zip(tops, tops[1:])) or
                        all(abs(b - a - st.R) < 1e-6 for a, b in zip(tops, tops[1:])))
        mid = lambda poly: sum(v for _, v in poly) / len(poly)                      # noqa: E731
        self.assertLess(mid(treads[0][0]), mid(treads[-1][0]))                      # the first on flight 1's side
        area = 0.0
        for poly, _ in treads:
            area += abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]))) / 2
        u0, v0, u1, v1 = turn["box"]
        self.assertAlmostEqual(area, (u1 - u0) * (v1 - v0), delta=1)                # they fill the landing

    def test_the_foundation_and_the_design_once_it_has_run(self):
        p = self.framed()
        out = self.designed(p)
        m = model3d.build(p, DesignBasis(), out)
        f = m["foundation"]
        self.assertEqual(f["system"], "pads")
        self.assertEqual(len(f["pads"]), 9)
        for pad in f["pads"]:
            self.assertEqual(pad["z1"], m["levels_z"]["top_of_footings"])
            self.assertEqual(pad["z1"] - pad["z0"], pad["h"])
            self.assertAlmostEqual(pad["x1"] - pad["x0"], pad["B"])
        self.assertTrue(all(s["z1"] - s["z0"] == s["h"] for s in f["strips"]))
        self.assertTrue(all(c["ok"] is not None for lv in m["levels"] for c in lv["columns"]))
        # a beam resized since the design is not shown with the old design
        lv = p.levels[0]
        key = m["levels"][0]["beams"][0]["key"]
        lv.ga.set_size(key, [225, 750], "engineer")
        m2 = model3d.build(p, DesignBasis(), out)
        b = next(x for x in m2["levels"][0]["beams"] if x["key"] == key)
        self.assertIsNone(b["ok"])
        self.assertTrue(b["stale"])
        self.assertEqual(b["h"], 750)

    def test_the_route_serves_it(self):
        from fastapi.testclient import TestClient
        from oracle.studio import server
        st = server.State()
        st.project = self.framed()
        r = TestClient(server.create_app(st)).get("/api/model3d")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(len(d["levels"]), 2)
        self.assertTrue(d["schemes"] and d["systems"])


if __name__ == "__main__":
    unittest.main()
