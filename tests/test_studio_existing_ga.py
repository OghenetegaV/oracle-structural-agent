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

    def test_a_beam_drawn_off_the_grid_gets_its_own_grid_line(self):
        path = build_ga(Path(self.tmp.name) / "off grid.dxf")
        doc = ezdxf.readfile(path)
        for k in range(3):                                         # a full-bay beam 2.5 m right of grid 1
            doc.modelspace().add_line((2500 + k * 40000.0, 4000), (2500 + k * 40000.0, 8000), dxfattribs={"layer": "BEAMS"})
        doc.saveas(path)
        p = Project(open_sheet(path))
        p.use_existing_ga()
        self.assertEqual([ax["label"] for ax in p.extra_axes], ["1a"])  # once for all three levels; the stub gets none
        self.assertIn("1a", [a.label for a in p.grid.v])
        self.assertIn("A/1a~B/1a", p.levels[0].ga.beams)
        self.assertIn("1a", p.chat[-1]["text"])

    def test_an_opening_can_be_marked_with_the_word_void(self):
        p = Project(open_sheet(build_ga(Path(self.tmp.name) / "void text.dxf", void_as_text=True)))
        report = p.use_existing_ga()
        self.assertNotIn(p.grid.bay_name(2, 0), p.levels[0].ga.slabs)
        self.assertEqual(len(p.levels[0].ga.slabs), 5)
        self.assertEqual(p.levels[0].ga.openings[p.grid.bay_name(2, 0)]["kind"], "void")
        self.assertEqual(report["levels"][0]["void_bays"], 1)

    def test_voids_and_stairs_are_identified(self):
        p = Project(open_sheet(self.ga_path))
        p.use_existing_ga()
        first, bay = p.levels[0].ga, p.grid.bay_name(2, 0)
        self.assertEqual(first.openings[bay]["kind"], "void")          # the X-marked bay
        r = p.analysis()[0]
        self.assertEqual([o["bay"] for o in r["openings"]], [bay])
        self.assertEqual(r["counts"]["voids"], 1)
        # a stairwell marked by its text is a stair zone for the staircase design
        path = build_ga(Path(self.tmp.name) / "stair text.dxf", void_as_text=True)
        doc = ezdxf.readfile(path)
        for e in doc.modelspace().query("TEXT"):
            if e.dxf.text == "VOID":
                e.dxf.text = "STAIRCASE"
        doc.saveas(path)
        q = Project(open_sheet(path))
        report = q.use_existing_ga()
        self.assertEqual(q.levels[0].ga.openings[bay]["kind"], "stair")
        self.assertEqual(report["levels"][0]["stair_bays"], 1)
        self.assertEqual(len(q.facts(q.levels[0].plan).stairs), 1)
        # the engineer can change the mark, fill the bay with slab, and it all survives a save
        q.levels[0].ga.set_opening(q.grid, bay, "void")
        self.assertEqual(q.levels[0].ga.openings[bay]["kind"], "void")
        with mock.patch.object(project_mod, "PROJECT_DIR", Path(self.tmp.name) / "projects2"):
            q.save()
            again = Project.open(path)
        self.assertEqual(again.levels[0].ga.openings[bay]["kind"], "void")
        q.levels[0].ga.set_slab(q.grid, bay, True)
        self.assertNotIn(bay, q.levels[0].ga.openings)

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


@tier("unit")
class AuditFixes(unittest.TestCase):
    """Defects found in the November 2026 audit, kept fixed."""

    def test_a_stair_is_named_by_the_grid_lines_at_its_edges(self):
        from oracle.studio.detailing.stair import _where
        from oracle.studio.grid import Axis, Grid
        g = Grid([Axis("15", "V", 7108, 0, 1), Axis("16", "V", 9748, 0, 1), Axis("16``", "V", 12388, 0, 1)],
                 [Axis("21", "H", 7009, 0, 1), Axis("20``", "H", 8429, 0, 1), Axis("20`", "H", 9139, 0, 1),
                  Axis("20", "H", 10671, 0, 1)], "drawn")
        # a stair from 21 to 20 over three bays: named by its whole extent, not by the bay at its middle
        self.assertEqual(_where(g, (7163, 7133, 9583, 10585)), "15–16 / 21–20")

    def test_a_level_takes_the_views_words_only_when_they_name_a_level(self):
        from oracle.studio.project import _names_a_level, title_level_name
        self.assertTrue(_names_a_level("PENT FLOOR GENERAL ARRANGEMENT"))
        self.assertEqual(title_level_name("PENT FLOOR GENERAL ARRANGEMENT"), "Pent floor")
        self.assertFalse(_names_a_level("Audit plan"))             # a roof view renamed this stays "Roof"

    def test_grid_labels_take_primes_as_drawn(self):
        from oracle.studio.project import _label_ok
        for ok in ("3", "3a", "15`", "15``", "B'", "D1"):
            self.assertTrue(_label_ok(ok), ok)
        for bad in ("", "`", "a b", "3/4", "1-2"):
            self.assertFalse(_label_ok(bad), bad)

    def test_a_malformed_edit_is_refused_and_rolled_back(self):
        from fastapi.testclient import TestClient
        from oracle.studio import server
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = build_drawing(root / "plan.dxf")
            with mock.patch.object(project_mod, "PROJECT_DIR", root / "projects"),                     mock.patch.object(server, "PROJECT_DIR", root / "projects"),                     mock.patch.object(server, "INPUT_DIR", root), mock.patch.object(server, "UPLOAD_DIR", root / "uploads"):
                c = TestClient(server.create_app())
                job = c.post("/api/open", json={"path": str(path)}).json()["job"]
                for _ in range(200):
                    if c.get(f"/api/job/{job}").json()["state"] != "running":
                        break
                    time.sleep(0.05)
                snap = c.get("/api/project").json()
                level = snap["levels"][0]["plan_id"]
                r = c.post("/api/ga/edit", json={"level": level, "op": "delete"})         # no key (an opening's Delete)
                self.assertEqual(r.status_code, 200)
                r = c.post("/api/ga/edit", json={"level": level, "op": "column", "ref": None})
                self.assertEqual(r.status_code, 400)                                     # not a server error
                after = c.get("/api/project").json()
                self.assertEqual(after["ga"][0]["counts"], snap["ga"][0]["counts"])        # nothing half-applied


if __name__ == "__main__":
    unittest.main()
