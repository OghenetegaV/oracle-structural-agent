"""Tests for using an existing GA drawing in Oracle Studio (tests/test_studio_existing_ga.py)

Protects:
    Recognising a drawing that is already a structural GA (GA titles, column and beam layers, no
    architecture) and not mistaking an architectural drawing for one; reading it in when the engineer
    chooses to use it: one framing level per GA view named from its own title, columns snapped to grid
    intersections, beams onto the grid segments they run along (off-grid lines reported, not guessed),
    slab wherever beams close an area however many grid bays it spans, openings left open whether
    marked by the word VOID or by the drafting X, no slab at roof level unless one is drawn; members at
    the standard initial sizes; the choice saved with the project so it is asked only once; and the
    same through the web API.

Test type:
    Integration: DXFs built in memory, read by the real pipeline.

Dependencies:
    oracle.studio.ga_import, project, server; ezdxf; tests.test_studio (the architectural drawing).
"""

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import ezdxf

from oracle.studio import project as project_mod
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from tests.test_studio import build_drawing
from tests.tiers import tier

XS = (0, 5000, 10000, 15000)          # grids 1-4
YS = (0, 4000, 8000)                  # grids C, B, A (bottom to top)


def build_ga(path: Path, void_as_text: bool = False) -> Path:
    """First floor, second floor and roof GAs on a 3 x 2 bay grid. Every grid line carries a beam except the
    interior line on grid 3 between A and B, so bays A-B/2-3 and A-B/3-4 make one panel. Bay B-C/3-4 is an
    opening (an X, or the word VOID). One beam line is drawn off the grid."""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for name in ("GRIDLINES", "GRID NAME", "COLUMNS", "BEAMS", "G-ANNO-TITL", "S-ANNO"):
        doc.layers.add(name)
    titles = ("FIRST FLOOR GENERAL ARRANGEMENT", "SECOND FLOOR GENERAL ARRANGEMENT", "ROOF GENERAL ARRANGEMENT")
    for k, title in enumerate(titles):
        ox = k * 40000.0
        for x, lab in zip(XS, "1234"):
            msp.add_line((x + ox, -1500), (x + ox, 9500), dxfattribs={"layer": "GRIDLINES"})
            msp.add_circle((x + ox, 10300), 800, dxfattribs={"layer": "GRID NAME"})
            msp.add_text(lab, height=500, dxfattribs={"layer": "GRID NAME"}).set_placement((x - 150 + ox, 10050))
        for y, lab in zip(YS, "CBA"):
            msp.add_line((-1500 + ox, y), (16500 + ox, y), dxfattribs={"layer": "GRIDLINES"})
            msp.add_circle((17300 + ox, y), 800, dxfattribs={"layer": "GRID NAME"})
            msp.add_text(lab, height=500, dxfattribs={"layer": "GRID NAME"}).set_placement((17150 + ox, y - 250))
        for x in XS:
            for y in YS:
                msp.add_lwpolyline([(x - 112 + ox, y - 112), (x + 112 + ox, y - 112), (x + 112 + ox, y + 112), (x - 112 + ox, y + 112)],
                                   close=True, dxfattribs={"layer": "COLUMNS"})
        for x in XS:
            if x == 10000:
                msp.add_line((x + ox, 0), (x + ox, 4000), dxfattribs={"layer": "BEAMS"})     # grid 3 only from C to B
            else:
                msp.add_line((x + ox, 0), (x + ox, 8000), dxfattribs={"layer": "BEAMS"})
        for y in YS:
            msp.add_lwpolyline([(0 + ox, y), (15000 + ox, y)], dxfattribs={"layer": "BEAMS"})
        msp.add_line((2500 + ox, 1000), (2500 + ox, 3000), dxfattribs={"layer": "BEAMS"})    # off the grid
        if void_as_text:
            msp.add_text("VOID", height=300, dxfattribs={"layer": "S-ANNO"}).set_placement((12000 + ox, 2000))
        else:
            msp.add_line((10000 + ox, 0), (15000 + ox, 4000), dxfattribs={"layer": "S-ANNO"})
            msp.add_line((10000 + ox, 4000), (15000 + ox, 0), dxfattribs={"layer": "S-ANNO"})
        msp.add_text(title, height=700, dxfattribs={"layer": "G-ANNO-TITL"}).set_placement((1000 + ox, -4500))
    doc.saveas(path)
    return path


@tier("integration")
class ExistingGA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ga_path = build_ga(Path(cls.tmp.name) / "tower GAs.dxf")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_a_ga_drawing_is_recognised_and_an_architectural_one_is_not(self):
        p = Project(open_sheet(self.ga_path))
        self.assertIsNotNone(p.detected)
        self.assertEqual(len(p.detected["views"]), 3)
        self.assertTrue(any("no walls" in r for r in p.detected["reasons"]))
        self.assertIsNotNone(p.summary_dict()["ga_detected"])
        arch = Project(open_sheet(build_drawing(Path(self.tmp.name) / "architecture.dxf")))
        self.assertIsNone(arch.detected)

    def test_using_it_reads_the_levels_columns_beams_and_slabs(self):
        p = Project(open_sheet(self.ga_path))
        report = p.use_existing_ga()
        self.assertEqual(p.mode, "ga")
        self.assertEqual([lv.ga.name for lv in p.levels], ["First floor", "Second floor", "Roof"])
        first = p.levels[0].ga
        self.assertEqual(len(first.columns), 12)
        self.assertNotIn("A/3~B/3", first.beams)                   # the one interior line without a beam
        self.assertIn("B/3~C/3", first.beams)
        self.assertEqual(report["off_grid_beams"], 3)              # the stray line on each level
        self.assertEqual(report["off_grid_columns"], 0)
        bays = set(first.slabs)
        self.assertIn(p.grid.bay_name(2, 1), bays)                 # A-B/3-4, joined to A-B/2-3 across grid 3
        self.assertIn(p.grid.bay_name(1, 1), bays)
        self.assertNotIn(p.grid.bay_name(2, 0), bays)              # the X-marked opening B-C/3-4
        self.assertEqual(len(bays), 5)
        r = p.analysis()[0]
        self.assertTrue(any(len(s["bays"]) == 2 for s in r["slabs"]))
        self.assertEqual(p.levels[2].ga.slabs, {})                 # no slab drawn on the roof GA
        self.assertEqual({tuple(b["section"]) for b in p.analysis()[2]["beams"]}, {(225, 300)})
        self.assertEqual({tuple(b["section"]) for b in r["beams"]}, {(225, 450)})
        self.assertEqual({m["source"] for m in first.columns.values()}, {"drawing"})
        self.assertEqual(p.chat[-1]["role"], "note")

    def test_an_opening_can_be_marked_with_the_word_void(self):
        p = Project(open_sheet(build_ga(Path(self.tmp.name) / "void text.dxf", void_as_text=True)))
        p.use_existing_ga()
        self.assertNotIn(p.grid.bay_name(2, 0), p.levels[0].ga.slabs)
        self.assertEqual(len(p.levels[0].ga.slabs), 5)

    def test_the_choice_is_saved_and_not_asked_again(self):
        with mock.patch.object(project_mod, "PROJECT_DIR", Path(self.tmp.name) / "projects"):
            p = Project.open(self.ga_path)
            p.use_existing_ga()
            p.save()
            q = Project.open(self.ga_path)
            self.assertEqual(q.mode, "ga")
            self.assertIsNone(q.summary_dict()["ga_detected"])
            self.assertEqual(len(q.levels), 3)
            self.assertEqual(q.levels[0].ga.columns.keys(), p.levels[0].ga.columns.keys())

    def test_creating_a_new_ga_keeps_the_architectural_workflow(self):
        p = Project(open_sheet(self.ga_path))
        p.create_new_ga()
        self.assertEqual(p.mode, "architecture")
        self.assertIsNone(p.summary_dict()["ga_detected"])
        self.assertFalse(p.summary_dict()["has_ga"])

    def test_through_the_web_api(self):
        from fastapi.testclient import TestClient
        from oracle.studio import server
        root = Path(self.tmp.name) / "api"
        root.mkdir(exist_ok=True)
        with mock.patch.object(project_mod, "PROJECT_DIR", root / "projects"), \
                mock.patch.object(server, "PROJECT_DIR", root / "projects"):
            client = TestClient(server.create_app())
            job = client.post("/api/open", json={"path": str(self.ga_path)}).json()
            for _ in range(200):
                j = client.get(f"/api/job/{job['job']}").json()
                if j["state"] != "running":
                    break
                time.sleep(0.05)
            snap = client.get("/api/project").json()
            self.assertIsNotNone(snap["ga_detected"])
            out = client.post("/api/existing-ga", json={"use": True}).json()
            self.assertEqual(out["mode"], "ga")
            self.assertEqual(len(out["report"]["levels"]), 3)
            self.assertTrue(out["has_ga"])
            self.assertIsNone(out["ga_detected"])


if __name__ == "__main__":
    unittest.main()
