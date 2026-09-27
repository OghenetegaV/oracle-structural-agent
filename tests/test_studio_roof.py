"""Tests for Oracle Studio's roof framing rules (tests/test_studio_roof.py)

Protects:
    The office's roof procedure (oracle.studio.roof): perimeter beams all round the roof and the perimeter
    columns of the floor below carried up; the walls perpendicular to the water flow as the supports; a beam
    with support columns wherever those supports are more than 6 m apart, on an existing grid line in the gap
    or on a new intermediate line (with every level's GA remapped across it, and the line kept with the
    project); support columns only where the floor below can carry them, in walls where possible. The roof's
    load path in the STAAD model (each support line carries half the gap to its neighbours). Claude's part
    (reading the flow into zones) through a fake client, both in a new GA and on its own; the engineer's
    corrections through the web API; and the plain message when the Anthropic account is out of credit.

Test type:
    Integration: the synthetic two-storey drawing of tests.test_studio.

Dependencies:
    oracle.studio.roof, staad, ai, server; tests.test_studio.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oracle.studio import ai, project as project_mod, roof
from oracle.studio.ga import seg_key
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from oracle.studio.staad import DesignBasis, build_model
from tests.test_studio import FakeClient, build_drawing, frame
from tests.tiers import tier


@tier("integration")
class RoofRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = build_drawing(Path(cls.tmp.name) / "two storey.dxf")
        cls.sheet = open_sheet(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self) -> Project:
        p = Project(self.sheet)                                  # first floor framing, then the roof
        frame(p.levels[0].ga, p.grid)
        return p

    def test_perimeter_beams_and_the_perimeter_columns_carried_up(self):
        p = self.project()
        rep = roof.frame_roof(p, [{"from": "C/1", "to": "A/3", "flow": "left-right"}])
        ga = p.levels[1].ga
        g = p.grid
        self.assertEqual(rep["perimeter_beams"], 8)              # 2 segments on each side of the 2 x 2 bay roof
        for a, b in (((0, 0), (1, 0)), ((2, 1), (2, 2)), ((0, 2), (1, 2))):
            self.assertIn(seg_key(g, a, b), ga.beams)
        self.assertNotIn(seg_key(g, (1, 0), (1, 1)), ga.beams)  # the interior line on grid 2 is a wall, not a beam
        self.assertEqual(set(ga.columns), {"A/1", "A/2", "A/3", "B/1", "B/3", "C/1", "C/2", "C/3"})
        self.assertNotIn("B/2", ga.columns)                      # interior: not on the perimeter
        self.assertEqual(rep["intermediate"], [])                # supports 1, 2 (wall), 3: 5 m apart
        self.assertEqual(p.analysis()[1]["counts"]["errors"], 0)

    def test_supports_more_than_6_m_apart_get_a_beam_and_columns(self):
        p = self.project()
        rep = roof.frame_roof(p, [{"from": "C/1", "to": "A/3", "flow": "up-down"}])
        g = p.grid
        # flowing up-down, the supports are the horizontal lines C and A (8 m apart): a beam on B between them
        self.assertEqual([(i["line"], i["span"]) for i in rep["intermediate"]], [("B", 8000)])
        ga = p.levels[1].ga
        for i in range(2):
            self.assertIn(seg_key(g, (i, 1), (i + 1, 1)), ga.beams)
        self.assertIn("B/2", ga.columns)                         # in the wall on grid 2, over a first-floor column
        self.assertIn("in a wall", ga.columns["B/2"]["reason"])

    def test_a_new_grid_line_when_the_gap_has_none(self):
        p = self.project()
        facts = p.facts(p.levels[1].plan)
        with mock.patch.object(p, "facts", return_value=type(facts)({}, {}, facts.walls, [], [])):
            rep = roof.frame_roof(p, [{"from": "C/1", "to": "A/3", "flow": "left-right"}])
        # no walls at all: supports are grid 1 and grid 3 (perimeter) 10 m apart, and grid 2 (existing) is in between
        self.assertEqual(rep["new_grid_lines"], [])
        self.assertEqual(rep["intermediate"][0]["line"], "2")
        # 7.4 m with no line between: a new one
        q = self.project()
        x = q.grid.v[0].pos + 2500
        k = roof._insert_line(q, "V", x)
        self.assertEqual((k, q.grid.v[k].label), (1, "1a"))
        self.assertEqual(q.extra_axes, [{"orient": "V", "pos": x, "label": "1a"}])

    def test_a_new_line_remaps_every_level_and_survives_a_reload(self):
        p = self.project()
        before = p.analysis()[0]
        area = lambda r, g: sum((g.v[i + 1].pos - g.v[i].pos) * (g.h[j + 1].pos - g.h[j].pos) for s in r["slabs"] for i, j in s["bays"])  # noqa: E731
        a0 = area(before, p.grid)
        roof._insert_line(p, "V", p.grid.v[0].pos + 2500)
        after = p.analysis()[0]
        self.assertEqual(area(after, p.grid), a0)
        self.assertEqual(sorted(b["span"] for b in before["beams"]), sorted(b["span"] for b in after["beams"]))
        self.assertIn(seg_key(p.grid, (0, 0), (1, 0)), p.levels[0].ga.beams)   # 1 to 1a
        self.assertIn(p.grid.bay_name(1, 0), p.levels[0].ga.slabs)               # 1a to 2
        with mock.patch.object(project_mod, "PROJECT_DIR", Path(self.tmp.name) / "projects"):
            p.save(p.default_path())
            q = Project.open(self.path)
        self.assertEqual([a.label for a in q.grid.v], ["1", "1a", "2", "3"])
        self.assertEqual(q.levels[0].ga.beams.keys(), p.levels[0].ga.beams.keys())

    def test_columns_only_where_the_floor_below_can_carry_them(self):
        p = self.project()
        ga0 = p.levels[0].ga
        ga0.beams = {k: v for k, v in ga0.beams.items() if "B/2" not in k.split("~")}
        ga0.columns.pop("B/2")
        roof.frame_roof(p, [{"from": "C/1", "to": "A/3", "flow": "up-down"}])
        self.assertNotIn("B/2", p.levels[1].ga.columns)           # nothing under B/2 any more

    def test_the_roof_load_goes_down_the_supports(self):
        p = self.project()
        zones = [{"from": "C/1", "to": "A/3", "flow": "left-right"}]
        p.roof = {"zones": zones}
        roof.frame_roof(p, zones)
        b = DesignBasis()
        m = build_model(p, b)
        total = 0.0
        for mid, loads in m["dead"].items():
            mem = m["members"][mid - 1]
            (x1, _, z1), (x2, _, z2) = m["nodes"][mem["n1"] - 1], m["nodes"][mem["n2"] - 1]
            total += sum(w for w, why in loads if why.startswith("roof on")) * (abs(x2 - x1) + abs(z2 - z1))
        self.assertAlmostEqual(total, b.roof_dead * 10 * 8, delta=0.5)   # the whole roof, once
        wall_line = [why for loads in m["dead"].values() for _, why in loads if why.startswith("roof on a wall")]
        self.assertTrue(wall_line)                                          # the wall on grid 2 passes its share down

    def test_claude_reads_the_flow_and_oracle_frames_the_roof(self):
        p = Project(self.sheet)
        lv = [l.ga.plan_id for l in p.levels]
        answer = {"summary": "A frame.", "roof": {"zones": [{"from": "C/1", "to": "A/3", "flow": "up-down",
                                                             "why": "arrows point north and south"}], "note": "one pitch"},
                  "levels": [{"level": lv[0], "note": "", "columns": [{"at": r, "why": ""} for r in
                              ("A/1", "A/2", "A/3", "B/1", "B/2", "B/3", "C/1", "C/2", "C/3")],
                              "beams": [{"from": "A/1", "to": "A/3", "why": ""}, {"from": "B/1", "to": "B/3", "why": ""},
                                        {"from": "C/1", "to": "C/3", "why": ""}, {"from": "A/1", "to": "C/1", "why": ""},
                                        {"from": "A/2", "to": "C/2", "why": ""}, {"from": "A/3", "to": "C/3", "why": ""}],
                              "slabs": [{"from": "A/1", "to": "C/3", "why": ""}]},
                             {"level": lv[1], "note": "", "columns": [], "beams": [], "slabs": []}]}
        client = FakeClient(answer)
        ai.generate(p, client=client)
        schema = client.calls[0]["output_config"]["format"]["schema"]
        self.assertIn("roof", schema["required"])
        self.assertIn("return empty lists for it", client.calls[0]["messages"][0]["content"][-1]["text"])
        self.assertEqual(p.roof["zones"][0]["flow"], "up-down")
        self.assertIn("B/2", p.levels[1].ga.columns)             # the intermediate beam on B and its columns
        self.assertIn("Roof:", p.summary)
        self.assertIn("8.0 m apart", p.summary)

    def test_reading_the_roof_on_its_own(self):
        p = self.project()
        out = ai.read_roof(p, client=FakeClient({"roof": {"zones": [{"from": "C/1", "to": "A/3", "flow": "left-right",
                                                                     "why": "ridge along B"}], "note": "one pitch"}}))
        self.assertIn("left-right", out["summary"])
        self.assertTrue(p.levels[1].ga.beams)

    def test_an_account_out_of_credit_is_said_plainly(self):
        import anthropic
        import httpx2 as httpx

        class Broke:
            class beta:
                class messages:
                    @staticmethod
                    def stream(**kw):
                        req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
                        raise anthropic.BadRequestError("Your credit balance is too low to access the Anthropic API.",
                                                        response=httpx.Response(400, request=req), body=None)
        with self.assertRaises(ai.AIUnavailable) as cm:
            ai.call("s", [{"type": "text", "text": "x"}], {"type": "object"}, client=Broke())
        self.assertIn("out of credit", str(cm.exception))

    def test_the_engineer_can_correct_the_flow_through_the_api(self):
        from fastapi.testclient import TestClient
        from oracle.studio import server
        import time
        root = Path(self.tmp.name) / "api"
        root.mkdir(exist_ok=True)
        with mock.patch.object(project_mod, "PROJECT_DIR", root / "projects"), \
                mock.patch.object(server, "PROJECT_DIR", root / "projects"):
            client = TestClient(server.create_app())
            job = client.post("/api/open", json={"path": str(self.path)}).json()
            for _ in range(200):
                if client.get(f"/api/job/{job['job']}").json()["state"] != "running":
                    break
                time.sleep(0.05)
            p = client.app.state.studio.project
            frame(p.levels[0].ga, p.grid)
            bad = client.post("/api/roof/frame", json={"zones": [{"from": "Z/9", "to": "A/3", "flow": "up-down"}]})
            self.assertEqual(bad.status_code, 400)
            out = client.post("/api/roof/frame", json={"zones": [{"from": "C/1", "to": "A/3", "flow": "up-down"}]}).json()
            self.assertEqual(out["roof"]["source"], "engineer")
            self.assertEqual(out["roof_level"], p.levels[1].ga.plan_id)
            self.assertIn("8.0 m apart", out["text"])
            self.assertTrue(out["can_undo"])


if __name__ == "__main__":
    unittest.main()
