"""Tests for Oracle Studio's design calculation sheets (tests/test_studio_calcsheets.py)

Protects:
    oracle.studio.calcsheets: a calculation line's code references go to the Ref column and out of the text; the
    Output column gives the bars provided, OK / NOT OK only where a computed value meets its limit (never for a rule
    such as "0.05h ≤ 20 mm"), and a column's classification; the set has every part an approving engineer expects
    (design basis, loads, analysis with reactions, slabs, beams, columns, foundations, stairs, schedules) with every
    member designed; the assumptions an engineer must confirm (lateral load, covers) are stated; a design that fails
    anywhere or is out of date marks the set NOT FOR APPROVAL; the PDF is A4 with every sheet numbered; the server
    makes it as a job and serves it.

Test type:
    Unit (reading lines) and integration (the synthetic two-storey building, designed from its STAAD report).

Dependencies:
    oracle.studio.calcsheets, design, server; tests.test_studio (the drawing); tests/fixtures/studio_two_storey.ANL.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oracle.studio import calcsheets as cs
from oracle.studio import design, project as project_mod
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from oracle.studio.staad import DesignBasis
from tests.test_studio import build_drawing, frame
from tests.tiers import tier

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@tier("unit")
class ReadingALine(unittest.TestCase):
    def test_references_go_to_the_ref_column(self):
        line = "As,min = 0.13% bh = 176 mm² (Table 3.25); As,max = 4% bh = 5400 mm² (cl 3.12.6.1)"
        self.assertEqual(cs.refs_of(line), ["Table 3.25", "3.12.6.1"])
        self.assertEqual(cs.strip_refs(line), "As,min = 0.13% bh = 176 mm²; As,max = 4% bh = 5400 mm²")
        mixed = "Effective height le = 3278 mm (braced, Table 3.19, pinned foot)"
        self.assertIn("(braced, Table 3.19, pinned foot)", cs.strip_refs(mixed))      # words stay
        self.assertEqual(cs.refs_of(mixed), ["Table 3.19"])

    def test_the_output_column(self):
        self.assertEqual(cs.output_of("    provide 4Y20 (1257 mm², at least 100 mm² over)"), ("4Y20", "out"))
        self.assertEqual(cs.output_of("B1: d = 274, As,req = 768 mm²/m -> Y12 at 125 (905 mm²/m)"), ("Y12 at 125", "out"))
        self.assertEqual(cs.output_of("K = M/(fcu b d²) = 0.104 ≤ 0.156, z = 481 mm")[0], "OK")
        self.assertEqual(cs.output_of("v = 0.64 N/mm² ≤ vc = 0.46 N/mm²")[0], "NOT OK")
        self.assertEqual(cs.output_of("lx/d = 27.1 against 29.4")[0], "OK")
        self.assertEqual(cs.output_of("modification factor 1.15, allowed 29.8, actual L/d = 13.4")[0], "OK")
        self.assertEqual(cs.output_of("le/h = 13.1 ≤ 15: short (cl 3.8.1.3)")[0], "Short")
        self.assertEqual(cs.output_of("Minimum eccentricity 0.05h ≤ 20 mm (cl 3.8.2.4): design moments")[0], "")
        self.assertEqual(cs.output_of("Waist 150 mm does not pass; try 175 mm")[0], "NOT OK")


@tier("unit")
class TheSet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        cls.patch = mock.patch.object(project_mod, "PROJECT_DIR", tmp)
        cls.patch.start()
        p = Project(open_sheet(build_drawing(tmp / "two storey.dxf")))
        for lv in p.levels:
            frame(lv.ga, p.grid)
        p.info.update({"title": "Two storey test", "engineer": "Engr. Test", "coren": "R.00001", "project_code": "T-1"})
        cls.p = p
        cls.basis = DesignBasis()
        cls.results = design.run(p, cls.basis, anl_text=(FIXTURES / "studio_two_storey.ANL").read_text(encoding="latin-1"))

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.tmp.cleanup()

    def test_every_part_and_every_member(self):
        s = cs.build(self.p, self.results, self.basis)
        titles = [t for t, _p, _i in s["sections"]]
        for want in ("Design basis", "Loads", "Analysis", "Slabs", "Beams", "Columns", "Foundations", "Staircases",
                     "Schedules"):
            self.assertTrue(any(want in t for t in titles), want)
        text = repr(s["sections"])
        for lv in self.results["levels"]:
            for b in lv["beams"]:
                self.assertIn(f"Beam {b['id']}:", text)
            for c in lv["columns"]:
                self.assertIn(f"Column {c['id']} at {c['ref']}", text)
        self.assertIn("Lateral loads (wind", text)                       # the assumption is stated, for the engineer
        self.assertIn("exposure condition and fire resistance", text)
        reactions = next(i for t, _p, items in s["sections"] if "Analysis" in t for i in items if i[0] == "table")
        self.assertEqual(len(reactions[2]), len(self.results["reactions"]))

    def test_not_for_approval_until_the_design_passes_and_is_current(self):
        self.assertEqual(cs.build(self.p, self.results, self.basis, stale="The beams have changed")["status"],
                         "NOT FOR APPROVAL: The beams have changed")
        bad = {**self.results, "levels": [dict(lv) for lv in self.results["levels"]]}
        bad["levels"][0] = {**bad["levels"][0], "beams": [dict(b) for b in bad["levels"][0]["beams"]]}
        bad["levels"][0]["beams"][0]["ok"] = False
        out = cs.build(self.p, bad, self.basis)
        self.assertTrue(out["status"].startswith("NOT FOR APPROVAL"))
        self.assertIn(bad["levels"][0]["beams"][0]["id"], " ".join(out["failed"]))

    def test_the_pdf_is_a4_and_numbered(self):
        path = Path(self.tmp.name) / "calcs.pdf"
        made = cs.make(self.p, self.results, self.basis, path)
        self.assertTrue(path.exists())
        self.assertGreaterEqual(made["sheets"], 8)
        data = path.read_bytes()
        self.assertIn(b"/MediaBox [ 0 0 595.27", data)                   # A4: 595.28 × 841.89 pt
        self.assertIn(b"841.88", data)

    def test_the_server_makes_and_serves_it(self):
        import time
        from fastapi.testclient import TestClient
        from oracle.studio import server
        st = server.State()
        st.project = self.p
        design.results_path(self.p).write_text(design.to_json(self.results), encoding="utf-8")
        with mock.patch.object(server, "PROJECT_DIR", Path(self.tmp.name)):
            c = TestClient(server.create_app(st))
            job = c.post("/api/export/calcs").json()["job"]
            for _ in range(600):
                j = c.get(f"/api/job/{job}").json()
                if j["state"] != "running":
                    break
                time.sleep(0.2)
            self.assertEqual(j["state"], "done", j.get("error"))
            r = c.get("/api/export/calcs.pdf")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.content.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
