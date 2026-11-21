"""Tests for Oracle Studio's design codes (tests/test_studio_codes.py)

Protects:
    oracle.studio.codes and ec2: a project with no code recorded is a BS 8110 project and designs exactly as before
    (the same STAAD combinations, the same engine); a new project asks for its code; choosing Eurocode 2 gives the
    1.35Gk + 1.5Qk combinations with 1.35Gk on the bays a pattern leaves unloaded, B500 steel, and beams and columns
    designed by the Eurocode 2 engine; the engine against hand calculations (flexure, shear resistance without links,
    the basic span/effective depth ratio, the minimum steel); the parts not yet available to a code are refused
    plainly and never designed to another code in their place; changing the code makes the design out of date.

Test type:
    Unit (the engine) and integration (the synthetic two-storey building and its STAAD report).

Dependencies:
    oracle.studio.codes, ec2, staad, design, detailing.run, server; tests.test_studio; the STAAD fixture.
"""

import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oracle.studio import codes, design, ec2, project as project_mod
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from oracle.studio.staad import DesignBasis, build_model, write_std
from tests.test_studio import build_drawing, frame
from tests.tiers import tier

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@tier("unit")
class Eurocode2Engine(unittest.TestCase):
    """Against hand calculations (EN 1992-1-1 with the UK NA values)."""

    def setUp(self):
        self.m = ec2.Materials(fck=30, fyk=500, fywk=500)

    def test_flexure(self):
        f = ec2.flexure(200, 300, 500, self.m)
        self.assertAlmostEqual(f["K"], 200e6 / (300 * 500 ** 2 * 30), places=4)          # 0.0889
        self.assertAlmostEqual(f["z"], 250 * (1 + math.sqrt(1 - 3.53 * f["K"])), places=1)  # 457 mm
        self.assertAlmostEqual(f["As"], 200e6 / (500 / 1.15 * f["z"]), delta=1)           # 1006 mm²
        self.assertFalse(f["doubly"])
        self.assertTrue(ec2.flexure(400, 300, 400, self.m)["doubly"])                     # K > 0.167

    def test_shear_resistance_without_links(self):
        v, k, rho, vmin = ec2.vrd_c(1006, 300, 500, self.m)
        self.assertAlmostEqual(k, 1 + math.sqrt(200 / 500), places=3)
        self.assertAlmostEqual(v, 0.12 * k * (100 * rho * 30) ** (1 / 3) * 300 * 500 / 1e3, places=1)   # 79.9 kN
        self.assertAlmostEqual(vmin, 0.035 * k ** 1.5 * math.sqrt(30), places=3)

    def test_span_depth_and_minimum_steel(self):
        rho = 1006 / (300 * 500)
        r0 = math.sqrt(30) * 1e-3
        self.assertAlmostEqual(ec2.deflection_limit(rho, 30, 1.0), 11 + 1.5 * math.sqrt(30) * r0 / rho, places=2)  # 17.7
        self.assertAlmostEqual(ec2.as_min_beam(300, 500, self.m), 0.26 * 0.30 * 30 ** (2 / 3) / 500 * 300 * 500, places=1)

    def test_a_beam_and_a_column_are_designed(self):
        b = ec2.design_beam(6000, 300, 600, 150, 120, 150, 180, self.m, True)
        self.assertTrue(b.ok, b.problems)
        self.assertGreater(b.bottom[2], b.as_req["span"])
        self.assertTrue(any("VRd,c" in ln for ln in b.calc))
        self.assertTrue(any("expression 7.16" in ln for ln in b.calc))
        c = ec2.design_column(900, 40, 25, 300, 300, 3000, self.m)
        self.assertTrue(c.ok, c.problems)
        self.assertGreaterEqual(c.bars[2], max(0.10 * 900e3 / (500 / 1.15), 0.002 * 300 * 300))
        weak = ec2.design_beam(6000, 225, 300, 150, 120, 150, 180, self.m, True)
        self.assertFalse(weak.ok)
        self.assertIsNotNone(weak.suggest)                                  # a standard section that passes


@tier("unit")
class Eurocode2Slabs(unittest.TestCase):
    """Slab panels to Eurocode 2: the same panel model as BS 8110, the Eurocode loads, steel and checks."""

    def setUp(self):
        from tests.test_studio_detailing import panel
        self.panel = panel
        self.b = DesignBasis(design_code="ec2")

    def design(self, *a):
        from oracle.studio.ec2_slab import design_panel
        return design_panel(self.panel(*a), self.b)

    def test_an_interior_panel(self):
        p = self.design(4000, 5000, ["continuous"] * 4)
        gk, qk = 0.150 * 24 + self.b.finishes + self.b.partitions, self.b.imposed
        self.assertAlmostEqual(p.n, 1.35 * gk + 1.5 * qk, places=6)                  # EN 1990 6.10
        self.assertEqual(p.case, 1)
        self.assertAlmostEqual(p.moments["sx_pos"], 0.0335 * p.n * 16.0, places=2)    # the two-way coefficients
        m = ec2.Materials(fck=self.b.fck, fyk=self.b.fyk)
        d1 = 150 - self.b.cover_slab - 5
        self.assertAlmostEqual(p.bottom["x"][2], ec2.flexure(p.moments["sx_pos"], 1000, d1, m)["As"], places=3)
        self.assertTrue(any("K = 1.5 (interior panel" in ln for ln in p.calc))       # Table 7.4N
        self.assertTrue(any("VRd,c" in ln for ln in p.calc))
        self.assertTrue(any("cl 9.3.1.1" in ln for ln in p.calc))
        self.assertTrue(p.ok)

    def test_support_conditions_set_the_span_depth_ratio(self):
        from oracle.studio.ec2_slab import _k_factor
        simple = self.design(4000, 5000, ["discontinuous"] * 4)
        corner = self.design(4000, 5000, ["discontinuous", "continuous", "discontinuous", "continuous"])
        self.assertEqual(simple.case, 9)
        self.assertEqual(_k_factor(simple, (False, False))[0], 1.0)
        self.assertEqual(_k_factor(corner, (False, True))[0], 1.3)
        one = self.design(2000, 5000, ["discontinuous"] * 4)
        self.assertTrue(one.one_way)
        self.assertAlmostEqual(one.moments["sx_pos"], 0.125 * one.n * 4.0, places=3)

    def test_a_long_panel_is_thickened_until_it_passes(self):
        big = self.design(7800, 8000, ["discontinuous", "continuous", "discontinuous", "continuous"])
        self.assertGreater(big.h, 150)
        self.assertLessEqual(big.deflection[0], big.deflection[1])
        self.assertTrue(any("update the GA" in n for n in big.notes))


@tier("unit")
class Eurocode2Foundations(unittest.TestCase):
    """Footings to Eurocode 2: the same methods and records as BS 8110, the Eurocode checks."""

    def setUp(self):
        self.b = DesignBasis(design_code="ec2")
        self.m = ec2.Materials(fck=self.b.fck, fyk=self.b.fyk)

    def test_punching_of_a_column_base(self):
        from oracle.studio.ec2_foundation import punching
        Ru, p, c, d, vrdc = 1500.0, 200.0, 300.0, 400.0, 0.5
        util, a, v, res = punching(Ru, p, c, c, d, vrdc)
        # by hand at a = 2d: u = 4c + 2π·2d, the area inside c² + 4·2d·c + π(2d)², no enhancement
        a2 = 2 * d
        u = 4 * c + 2 * math.pi * a2
        inside = c * c + 4 * a2 * c + math.pi * a2 * a2
        v2 = (Ru - p * inside / 1e6) * 1e3 / (u * d)
        self.assertGreaterEqual(util, v2 / vrdc - 1e-9)                       # the worst of every perimeter to 2d
        self.assertLessEqual(a, 2 * d)
        self.assertAlmostEqual(res, vrdc * 2 * d / a, places=6)              # vRd,c enhanced by 2d/a
        # a perimeter past the footing's edge is not checked
        self.assertIsNone(punching(Ru, p, c, c, d, vrdc, edges=[50, 50, 50, 50])[1])

    def test_a_pad_is_designed_to_eurocode_2(self):
        from oracle.studio.detailing.foundation_design import Pad, design_pad
        pad = design_pad(Pad("A/1", 0, 0, (300, 300), (4, 16), 600, 250, 1185), self.b)
        self.assertTrue(pad.ok, pad.problems)
        self.assertTrue(any("cl 6.4.4(2)" in ln for ln in pad.calc))
        self.assertTrue(any("vRd,max = 0.5 ν fcd" in ln for ln in pad.calc))
        self.assertTrue(any("vRd,c" in ln for ln in pad.calc))
        self.assertFalse(any("cl 3.7.7" in ln for ln in pad.calc))           # nothing of BS 8110's
        bs = design_pad(Pad("A/1", 0, 0, (300, 300), (4, 16), 600, 250, 1185), DesignBasis())
        self.assertEqual(pad.B, bs.B)                                         # the plan size is the soil's, either code

    def test_a_plain_strip_to_expression_12_13(self):
        from oracle.studio.ec2_foundation import plain_depth_ratio
        sigma = 0.10
        fctd = 0.6 * 0.7 * self.m.fctm / 1.5
        self.assertAlmostEqual(plain_depth_ratio(sigma, self.m), math.sqrt(3 * sigma / fctd) / 0.85, places=6)
        from oracle.studio.detailing.foundation_design import Strip, design_strip
        s = design_strip(Strip("S1", (0, 0), (5000, 0), "x", load=45.0), self.b)
        self.assertTrue(any("expression 12.13" in ln for ln in s.calc))
        self.assertGreaterEqual(s.h, (s.B - 225) / 2)                        # never less than the office's 45°


@tier("unit")
class Eurocode2Stairs(unittest.TestCase):
    """Staircases to Eurocode 2: the same stair model and schemes as BS 8110, the Eurocode loads and checks."""

    def setUp(self):
        self.b = DesignBasis(design_code="ec2")

    def plan_stair(self, segs, box, scheme="along"):
        from oracle.studio.detailing.stair import Stair, design, from_plan
        from oracle.studio.detailing.stair_read import read_segments
        st = Stair("ST1", 3000.0, max(box[2] - box[0], box[3] - box[1]), min(box[2] - box[0], box[3] - box[1]),
                   zones=[("First floor", box, "A-B / 1-2")])
        from_plan(st, read_segments(segs, [], box), box)
        st.scheme = scheme
        return design(st, self.b)

    def test_a_dog_leg(self):
        from oracle.studio.detailing.stair import Stair, design, layout
        st = design(layout(Stair("ST1", 3000.0, 5100.0, 3000.0)), self.b)
        self.assertTrue(st.ok, st.notes)
        ld = st.loads
        self.assertAlmostEqual(ld["n_flight"], 1.35 * ld["gk_flight"] + 1.5 * ld["qk"], places=6)
        text = " ".join(st.calc)
        for want in ("n = 1.35gk + 1.5qk", "K = 1.0 (simply supported, Table 7.4N)", "VRd,c", "M/(fyd z)"):
            self.assertIn(want, text)
        self.assertNotIn("cl 3.10", text)                                    # nothing of BS 8110's
        self.assertLessEqual(st.deflection[0], st.deflection[1])
        self.assertLessEqual(st.shear[0], st.shear[1])
        self.assertGreaterEqual(st.dist[2], 0.2 * st.main[2])                 # distribution ≥ 20% of the main (9.3.1.1)

    def test_flights_across_and_cantilevers(self):
        from tests.test_studio_detailing import _treads
        lines = [1000 + 300 * k for k in range(9)]
        segs = _treads("x", lines, 0, 1000) + _treads("x", lines, 1225, 2225)
        segs += [((1000, 1000), (3700, 1000)), ((1000, 1225), (3700, 1225))]
        st = self.plan_stair(segs, (0, 0, 4600, 2225), "across")
        f = st.flights[0]
        n = st.loads["n_flight"]
        self.assertAlmostEqual(f.L, f.width + 2 * min(st.waist / 2, 225 / 2), places=6)   # cl 5.3.2.2
        self.assertAlmostEqual(f.M, n * (f.L / 1000) ** 2 / 8, places=3)
        st = self.plan_stair(segs, (0, 0, 4600, 2225), "cantilever")
        f = st.flights[0]
        self.assertAlmostEqual(f.M, st.loads["n_flight"] * (f.L / 1000) ** 2 / 2, places=3)
        self.assertTrue(any("K = 0.4 (cantilever" in ln for ln in st.calc))

    def test_a_quarter_turn_read_from_the_plan(self):
        from tests.test_studio_detailing import _treads
        segs = _treads("x", [300 * k for k in range(9)], 0, 1200) + _treads("y", [1500 + 300 * k for k in range(9)], 2700, 3900)
        st = self.plan_stair(segs, (-300, 0, 3900, 4200))
        self.assertTrue(st.ok, st.notes)
        self.assertEqual((st.flights[0].head.share, st.flights[1].foot.share), (0.5, 0.5))


@tier("unit")
class CodesInStudio(unittest.TestCase):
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

    def test_a_project_with_no_code_is_bs8110_and_unchanged(self):
        self.assertEqual(codes.code_of({}), "bs8110")
        b = DesignBasis()
        self.assertEqual(b.design_code, "bs8110")
        std = write_std(build_model(self.framed(), b), b, "t")
        self.assertIn("LOAD COMBINATION 100 ULS ALL BAYS 1.4G + 1.6Q (BS 8110 CL 2.4.3)", std)
        self.assertIn("1 1.4 2 1.6 3 1.6", std)
        self.assertIn("1 1.4 11 -0.4 21 1.6 3 1.6", std)
        from oracle.studio import bs8110
        self.assertIsInstance(b.materials(), bs8110.Materials)

    def test_eurocode2_combinations_and_materials(self):
        b = DesignBasis(design_code="ec2", fck=30)
        std = write_std(build_model(self.framed(), b), b, "t")
        self.assertIn("1 1.35 2 1.5 3 1.5", std)
        self.assertIn("1 1.35 21 1.5 3 1.5", std)                          # unloaded bays keep 1.35Gk (UK NA)
        self.assertNotIn("-0.4", std)
        self.assertTrue(all(len(ln) <= 79 for ln in std.splitlines()))
        m = b.materials()
        self.assertIsInstance(m, ec2.Materials)
        self.assertEqual((m.fck, m.fyk), (30, 500))

    def test_eurocode2_design_of_the_frame_and_what_waits(self):
        p = self.framed()
        p.basis = {"design_code": "ec2"}
        b = DesignBasis.from_dict(p.basis)
        with mock.patch.object(project_mod, "PROJECT_DIR", Path(self.tmp.name)):
            out = design.run(p, b, anl_text=(FIXTURES / "studio_two_storey.ANL").read_text(encoding="latin-1"))
            beams = [x for lv in out["levels"] for x in lv["beams"]]
            self.assertTrue(beams)
            self.assertTrue(all(any("fyd = fyk/γs" in ln for ln in x["calc"]) for x in beams))   # Eurocode 2's working
            self.assertTrue(all(any("λlim" in ln for ln in c["calc"]) for lv in out["levels"] for c in lv["columns"]))
            slabs = [p_ for lv in out["elements"]["slabs"] for p_ in lv["panels"]]
            self.assertTrue(slabs)                                            # slabs: to Eurocode 2 now
            self.assertTrue(all(any("1.35gk + 1.5qk" in ln for ln in p_["calc"]) for p_ in slabs))
            errors = out["elements"].get("errors", [])
            self.assertFalse(any("Slabs to" in e for e in errors))
            self.assertFalse(any("Foundations to" in e for e in errors))
            foot = out["elements"]["footings"]
            self.assertTrue(foot)                                             # foundations: to Eurocode 2 now
            self.assertTrue(all(not any("cl 3.7.7" in ln for ln in f_["calc"]) for f_ in foot))
            self.assertFalse(any("Staircases to" in e for e in errors))
            stairs = out["elements"]["stairs"]
            self.assertTrue(stairs)                                           # staircases: to Eurocode 2 now
            self.assertTrue(all(any("1.35gk + 1.5qk" in ln for ln in s_["calc"]) for s_ in stairs))
            self.assertEqual(errors, [])                                      # every element designed to Eurocode 2
            from oracle.studio.detailing import run as drun
            man = drun.run(p, out, b)                                         # detail drawings: to Eurocode 2 now
            self.check_eurocode_drawings(p, man)
            self.check_eurocode_calcs(p, out, b)                              # calculation sheets: to Eurocode 2 now
            # changing the code makes the design out of date
            p.basis = {"design_code": "bs8110"}
            self.assertIn("design ran to Eurocode 2", drun.stale(p, out))

    def check_eurocode_drawings(self, p, man):
        import csv
        import ezdxf
        from oracle.studio.detailing import run as drun
        folder = drun.details_dir(p)
        self.assertGreaterEqual(len(man["drawings"]), 6)
        kinds = set()
        for d in man["drawings"]:
            if d.get("csv"):
                with open(folder / d["csv"], encoding="utf-8") as fh:
                    kinds |= {r["Type & size"][0] for r in csv.DictReader(fh) if r.get("Bar mark")}
        self.assertEqual(kinds, {"Y"})                                       # B500 throughout: links too, no R
        rebar = drun.load_rebar(p, {"ran": man["design_ran"]}) or {}
        self.assertTrue(all(s["kind"] != "R" for s in rebar.get("sets", [])))
        for d in man["drawings"]:
            doc = ezdxf.readfile(folder / d["dxf"])
            text = " ".join(e.dxf.text if e.dxftype() == "TEXT" else e.text
                            for e in doc.modelspace() if e.dxftype() in ("TEXT", "MTEXT"))
            if d["number"] != "S-001":
                self.assertIn("DESIGN CODE:", text, d["number"])              # the design code note
            self.assertNotIn("Table 3.27", text.replace("BS 8110 TABLE 3.27", ""), d["number"])
            # the notes strip on every sheet: item 15, the lap table, to Eurocode 2; item 16 as the office wrote it
            strip = [e.text for lay in doc.layouts if lay.name != "Model" for e in lay.query("MTEXT")
                     if e.text.startswith("15. MINIMUM LAP")]
            self.assertTrue(strip, d["number"])
            for t in strip:
                self.assertIn("EN 1992-1-1 CL 8.7.3", t)
                self.assertIn("16 mm Ø HORIZONTAL - 1400 mm & VERTICAL - 975  mm", t)
                self.assertNotIn("TABLE 3.27", t)
                self.assertIn("16. VERTICAL BARS INCLUDE ALL BARS POSITIONED BETWEEN 30° AND 90°", t)

    def check_eurocode_calcs(self, p, out, b):
        from oracle.studio import calcsheets
        self.assertTrue(codes.ready("ec2", "calcs"))
        cs = calcsheets.build(p, out, b)
        self.assertEqual(cs["code"], "ec2")
        self.assertEqual(calcsheets.CODE_TEXT["ec2"][0], "Eurocode 2 (EN 1992-1-1:2004, UK NA)")
        rows = [r for _t, _p, items in cs["sections"] for r in items if r[0] in ("row", "adopt")]
        text = " ".join(str(r[2] if r[0] == "row" else r[1]) for r in rows)
        basis = " ".join(str(r[2]) for r in cs["sections"][0][2] if r[0] == "row")
        self.assertIn("EN 1992-1-1:2004", basis)
        self.assertNotIn("BS 8110-1:1997", basis)
        self.assertNotIn("fcu", basis)
        self.assertNotIn(", R10", text)                                      # B500 links, as the drawings
        self.assertIn(", Y10 @", text)
        refs = {r[1] for r in rows if r[0] == "row"}
        self.assertIn("6.2.2", refs)
        self.assertTrue(any("Exp. 7.16" in r for r in refs))
        # every line typeset as mathematics where it has working
        members = [r for t, _p, items in cs["sections"] if t.split()[-1] in ("Slabs", "Beams", "Columns", "Foundations",
                                                                              "Staircases") for r in items]
        work = [r for r in members if r[0] == "row" and "=" in r[2] and r[1] and r[1] != "STAAD"]
        self.assertTrue(work and all("$" in r[2] for r in work))
        # a value against its limit is read against the result of the limit's working
        self.assertEqual(calcsheets.output_of("vEd = 0.63 ≤ vRd,max = 0.5 ν fcd = 4.50 MPa")[0], "OK")
        self.assertEqual(calcsheets.output_of("vEd = 1.9 ≤ vRd,c × 2d/a = 1.23 MPa")[0], "NOT OK")
        self.assertEqual(calcsheets.refs_of("n = 10.08 kN/m² (EN 1990 expression 6.10, UK NA)"), ["EN 1990 Exp. 6.10"])
        self.assertEqual(calcsheets.strip_refs("VRd,c = 47.4 kN (k = 1.70, cl 6.2.2)"), "VRd,c = 47.4 kN (k = 1.70)")

    def test_the_office_lap_table_stays_for_bs8110(self):
        import ezdxf
        from oracle.studio.detailing import sheet
        office = ezdxf.readfile(sheet.TEMPLATE).entitydb["D9"].text
        self.assertTrue(office.startswith(sheet.OFFICE_LAP_NOTE))         # the office's item 15, character for character
        self.assertEqual(sheet.lap_note(), sheet.OFFICE_LAP_NOTE)          # BS 8110 (outside a Eurocode run)

    def test_eurocode2_anchorages_laps_and_links(self):
        from types import SimpleNamespace
        from oracle.studio.detailing import rules
        self.assertEqual((rules.anchorage(16, 25), rules.lap(16, 25), rules.link_kind()), (650, 650, "R"))   # BS
        with rules.code_context(SimpleNamespace(design_code="ec2", fck=25.0, fyk=500.0)):
            self.assertEqual(rules.link_kind(), "Y")
            self.assertEqual(rules.lap(16, 25), 975)                          # 1.5 lb,rqd, good bond
            self.assertGreater(rules.lap(16, 25, top_or_corner=True), 975)    # poor bond at the top
            self.assertGreaterEqual(rules.lap(8, 25), 200)                    # l0,min
        self.assertEqual((rules.lap(16, 25), rules.link_kind()), (650, "R"))  # BS again after the run

    def test_the_engineer_chooses_the_code(self):
        from fastapi.testclient import TestClient
        from oracle.studio import server
        fresh = tempfile.TemporaryDirectory()                              # no design results from other tests
        self.addCleanup(fresh.cleanup)
        tmp = Path(fresh.name)
        st = server.State()
        st.project = Project(self.sheet)                                  # a new project: no GA, no code
        with mock.patch.object(server, "PROJECT_DIR", tmp), mock.patch.object(project_mod, "PROJECT_DIR", tmp):
            c = TestClient(server.create_app(st))
            snap = c.get("/api/project").json()
            self.assertIsNone(snap["design_code"])                         # so the page asks
            self.assertEqual([x["key"] for x in snap["codes"]], ["bs8110", "ec2", "aci318"])
            snap = c.post("/api/design/code", json={"code": "ec2"}).json()
            self.assertEqual(snap["design_code"], "ec2")
            self.assertEqual(st.project.basis["fyk"], 500.0)
            self.assertEqual(c.post("/api/design/code", json={"code": "nonsense"}).status_code, 400)
            r = c.post("/api/export/calcs")
            self.assertEqual(r.status_code, 400)                            # no design yet / not ready for the code


if __name__ == "__main__":
    unittest.main()
