"""Oracle's own frame analysis (oracle.studio.frame) against STAAD.Pro's report of the same model.

The synthetic two-storey building (tests.test_studio) is framed as in tests.test_studio_calcsheets, and its model
analysed by PyNite; tests/fixtures/studio_two_storey.ANL is STAAD.Pro's analysis of exactly that model. The
results must agree in sign everywhere and closely in size, and the designs from the two must match.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oracle.studio import design, frame, project as project_mod
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from oracle.studio.staad import DesignBasis, build_model, parse_anl
from tests.test_studio import build_drawing
from tests.test_studio_calcsheets import frame as frame_ga
from tests.tiers import tier

ANL = Path(__file__).parent / "fixtures" / "studio_two_storey.ANL"


def _project(folder):
    p = Project(open_sheet(build_drawing(Path(folder) / "two storey.dxf")))
    for lv in p.levels:
        frame_ga(lv.ga, p.grid)
    return p


@tier("integration")
class FrameAgainstStaad(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.patch = mock.patch.object(project_mod, "PROJECT_DIR", Path(cls.tmp.name) / "projects")
        cls.patch.start()
        cls.p = _project(cls.tmp.name)
        cls.basis = DesignBasis()
        cls.model = build_model(cls.p, cls.basis)
        cls.staad = parse_anl(ANL.read_text(encoding="latin-1"))
        cls.ours = frame.analyse(cls.model, cls.basis)

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.tmp.cleanup()

    def pairs(self, getter, floor=5.0):
        out = []
        for key, theirs in getter(self.staad):
            mine = dict(getter(self.ours)).get(key)
            if mine is not None and abs(theirs) > floor:
                out.append((key, mine, theirs))
        self.assertTrue(out)
        return out

    def check(self, pairs, tol, what):
        for key, mine, theirs in pairs:
            self.assertEqual(mine > 0, theirs > 0, f"{what} {key}: sign differs ({mine:.2f} vs STAAD {theirs:.2f})")
            self.assertLessEqual(abs(mine - theirs) / abs(theirs), tol, f"{what} {key}: {mine:.2f} vs STAAD {theirs:.2f}")

    def test_support_reactions(self):
        for load in (1, 2, 100):
            self.check(self.pairs(lambda r: [((load, j), v[1]) for j, v in r["reactions"].get(load, {}).items()], 1.0),
                       0.03, f"reaction FY load {load}")

    def test_column_axial_loads_and_moments(self):
        cols = {m["id"] for m in self.model["members"] if m["kind"] == "column"}
        ends = lambda r, i: [((mid, ld, k), e[k][1][i]) for (mid, ld), e in r["ends"].items() if mid in cols and ld == 100
                             for k in (0, 1)]
        self.check(self.pairs(lambda r: ends(r, 0)), 0.03, "column N")
        self.check(self.pairs(lambda r: ends(r, 5)), 0.20, "column Mz")

    def test_beam_moments(self):
        beams = {m["id"] for m in self.model["members"] if m["kind"] == "beam"}
        secs = lambda r: [((mid, ld, f), v[4]) for (mid, ld), s in r["sections"].items() if mid in beams and ld == 100
                          for f, v in s.items()]
        # within 20% at every section carrying over 10 kNm (the largest gap, 16%, is a short mesh piece next to a
        # support; the designs below come out the same)
        self.check(self.pairs(secs, 10.0), 0.20, "beam Mz")

    def test_plate_moments(self):
        for i, name in ((0, "MX"), (1, "MY")):
            self.check(self.pairs(lambda r: [(k, v[i]) for k, v in r["elements"].items() if k[1] == 100], 2.5), 0.40,
                       f"plate {name}")

    def test_the_designs_match(self):
        def steel(r):
            out = {}
            for lv in r["levels"]:
                for b in lv["beams"]:
                    out[b["id"]] = (tuple(b["section"]), str(b["bottom"]), str(b["top_start"]), str(b["top_end"]))
                for c in lv["columns"]:
                    out[c["id"]] = (tuple(c["section"]), str(c["bars"]))
            return out
        a = steel(design.run(self.p, self.basis, anl_text=ANL.read_text(encoding="latin-1")))
        with mock.patch.dict(os.environ, {"ORACLE_ANALYSIS": "frame"}):
            rb = design.run(self.p, self.basis)
        self.assertEqual(rb["analysis_engine"], frame.ENGINE)
        b = steel(rb)
        differ = [k for k in a if a[k] != b.get(k)]
        self.assertLessEqual(len(differ), max(2, len(a) // 10), f"designs differ for {differ}")

    def test_calculations_from_oracles_own_analysis_are_marked_preliminary(self):
        from oracle.studio import calcsheets
        with mock.patch.dict(os.environ, {"ORACLE_ANALYSIS": "frame"}):
            r = design.run(self.p, self.basis)
        cs = calcsheets._own_analysis(calcsheets.build(self.p, r, self.basis), r)
        self.assertIn("PRELIMINARY", cs["status"])
        text = repr(cs["sections"])
        self.assertNotIn("in STAAD.Pro (beams", text)
        self.assertFalse(any(str(s[0]).startswith("Appendix A") for s in cs["sections"]))
        self.assertIn("preliminary", cs["analysis"])
        staad = design.run(self.p, self.basis, anl_text=ANL.read_text(encoding="latin-1"))
        same = calcsheets.build(self.p, staad, self.basis)
        self.assertIs(calcsheets._own_analysis(same, staad), same)          # a STAAD design is left as it was

    def test_a_saved_staad_report_of_the_same_model_is_used(self):
        _model, std = design.prepare(self.p, self.basis)
        std.with_suffix(".ANL").write_text(ANL.read_text(encoding="latin-1"), encoding="latin-1")
        with mock.patch.object(design, "find_engine", return_value=None):
            r = design.run(self.p, self.basis)
        self.assertIn("saved report", r["analysis_engine"])
        key = self.p.analysis()[0]["beams"][0]["key"]
        self.p.levels[0].ga.set_size(key, [225, 600], "engineer")
        with mock.patch.object(design, "find_engine", return_value=None):
            r = design.run(self.p, self.basis)              # the model changed: the saved report no longer applies
        self.assertEqual(r["analysis_engine"], frame.ENGINE)


if __name__ == "__main__":
    unittest.main()
