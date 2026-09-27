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
        self.assertIn(pad.h, (300, 350, 400, 450, 500))
        self.assertIn((pad.dia, pad.spacing), [(d, s) for d in (10, 12) for s in (125, 150, 175, 200)])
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
        self.assertEqual([d["number"] for d in m["drawings"]], ["S-101", "S-301", "S-201", "S-401", "S-501"])
        out = details.details_dir(self.p)
        for d in m["drawings"]:
            self.assertTrue((out / d["dxf"]).exists(), d["dxf"])
            self.assertGreaterEqual(d["sheets"], 1)
            with open(out / d["csv"], encoding="utf-8") as f:
                rows = list(csv.reader(f))
            self.assertEqual(sum(1 for r in rows[1:] if len(r) > 1 and r[1]), d["bars"])     # one row per mark
            self.assertTrue(any(r and r[0] == "Total mass" for r in rows))
        for key in ("foundations", "columns", "beams", "slabs"):
            d = next(x for x in m["drawings"] if x["key"] == key)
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
        slabs = next(x for x in self.manifest["drawings"] if x["key"] == "slabs")
        self.assertEqual(len(slabs["panels"]), len(panels) * sum(1 for r in self.p.analysis() if r["slabs"]))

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
        doc = ezdxf.readfile(out / next(d["dxf"] for d in self.manifest["drawings"] if d["key"] == "beams"))
        msp = doc.modelspace()
        layers = {e.dxf.layer for e in msp}
        for layer in ("Front Elevation Line", "Rebar Line", "Link Line", "Leader Line", "Rebar Label", "Top Rebar Label",
                      "Link Label", "Dimension Line", "Axis Line(Dir 2)", "Axis Circle(Dir 2)", "Section Label", "beam name",
                      "Quantity Table Line", "S-DETL-TTLB"):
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

    def test_the_title_block_carries_the_projects_details(self):
        import ezdxf
        from oracle.studio.detailing.foundation import detail_foundations
        self.p.info = {"title": "300 Capacity Hostel", "location": "Ibadan, Oyo State", "drawn_by": "O. Victoria",
                       "drawn_date": "27/09/2026", "checked_by": "A. Engineer", "approved_by": ""}
        try:
            out = detail_foundations(self.p, self.results, DesignBasis(), self.dir / "tb")
        finally:
            self.p.info = {}
        texts = {e.dxf.text for e in ezdxf.readfile(out["dxf"]).modelspace().query("TEXT")}
        for t in ("300 CAPACITY HOSTEL", "IBADAN, OYO STATE", "O. VICTORIA", "DATE  27/09/2026", "A. ENGINEER",
                  "COMPANY LOGO", "CLIENT LOGO", "PROJECT CODE", "DRAWN BY", "CHECKED BY", "APPROVED BY"):
            self.assertIn(t, texts)

    def test_the_slab_drawing_follows_the_house_style(self):
        import re
        import ezdxf
        from oracle.studio.detailing.slab import stock_lengths
        out = details.details_dir(self.p)
        doc = ezdxf.readfile(out / next(d["dxf"] for d in self.manifest["drawings"] if d["key"] == "slabs"))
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
        self.assertLessEqual(piece, 12000)
        self.assertGreaterEqual(n * piece - 2 * 480, 30000)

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
        beams = next(d for d in m["drawings"] if d["key"] == "beams")
        self.assertEqual(client.get(f"/api/details/file/{beams['dxf']}").status_code, 200)
        self.assertIn("Member", client.get(f"/api/details/file/{beams['csv']}").text)
        self.assertEqual(client.get("/api/details/file/..%2F..%2Fsecret.txt").status_code, 404)
        self.assertEqual(client.get("/api/details/zip").content[:2], b"PK")
        self.assertEqual(client.get("/api/details/sheet/stairs/99").status_code, 404)
        r = client.put("/api/project/info", json={"title": "Hostel", "drawn_date": "27/09/2026", "unknown": "x"}).json()
        self.assertEqual((r["info"]["title"], r["info"]["drawn_date"], r["info"]["location"]), ("Hostel", "27/09/2026", ""))
        self.assertNotIn("unknown", r["info"])
        self.assertEqual(client.get("/api/project/info").json()["info"]["title"], "Hostel")
        self.assertEqual(client.put("/api/project/info", json={"title": "x" * 200}).status_code, 400)
        self.p.info = {}
