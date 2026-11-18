"""Tests for Oracle Studio (tests/test_studio.py)

Protects:
    The Studio pipeline end to end on a synthetic two-storey drawing: plans found and pre-selected, the
    structural grid read with its bubble labels, plans lined up on one building grid, wall coverage and
    stairs measured; the GA rules (beam members split at supports, unsupported ends and beams meeting
    without a column are errors, long spans and big slab panels are warnings, slab bays merge into panels
    across edges with no beam, preliminary sizes grow with span and load, walls above with no beam are
    reported as runs, columns with nothing below are flagged); the AI layer with a fake Claude (a layout
    is applied through the grid edits, bad beams are reported not invented, revisions apply only edits,
    a question changes nothing, a refusal is an error); and the local web API (open, plans, edits, undo,
    exports) through FastAPI's test client, with every file written to a temporary folder.

Test type:
    Unit (the GA rules, on a hand-built grid) and integration (a DXF built in memory, the server).

Dependencies:
    oracle.studio, ezdxf, fastapi.testclient.
"""

import csv
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import ezdxf

from oracle.studio import ai, project as project_mod
from oracle.studio.ga import LevelGA, analyse_level
from oracle.studio.grid import Axis, Grid, PlanFacts
from oracle.studio.project import Project
from oracle.studio.sheet import open_sheet
from tests.tiers import tier

PLAN_GAP = 40000.0


def build_drawing(path: Path, with_grid: bool = True) -> Path:
    """Ground and first floor plans, 10 x 8 m on grids 1-3 / A-C, side by side. The first floor has a wall
    along grid 2 that the ground floor does not; the ground floor has a stair in bay B-C/1-2."""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for name in ("A-WALL", "S-GRID", "S-GRID-IDEN", "S-STRS", "A-ANNO-TEXT", "G-ANNO-TITL"):
        doc.layers.add(name)
    for k, title in enumerate(("GROUND FLOOR PLAN", "FIRST FLOOR PLAN")):
        ox = k * PLAN_GAP
        for x0, y0, x1, y1 in ((0, 0, 10000, 0), (10000, 0, 10000, 8000), (10000, 8000, 0, 8000), (0, 8000, 0, 0)):
            for off in (-112.5, 112.5):
                if x0 == x1:
                    msp.add_line((x0 + off + ox, y0), (x1 + off + ox, y1), dxfattribs={"layer": "A-WALL"})
                else:
                    msp.add_line((x0 + ox, y0 + off), (x1 + ox, y1 + off), dxfattribs={"layer": "A-WALL"})
        if k == 1:
            for off in (-112.5, 112.5):
                msp.add_line((5000 + off + ox, 0), (5000 + off + ox, 8000), dxfattribs={"layer": "A-WALL"})
        else:
            for n in range(8):
                msp.add_line((500 + ox, 300 + n * 300), (2500 + ox, 300 + n * 300), dxfattribs={"layer": "S-STRS"})
            msp.add_lwpolyline([(500 + ox, 300), (2500 + ox, 300), (2500 + ox, 2600), (500 + ox, 2600)], close=True,
                               dxfattribs={"layer": "S-STRS"})
        if with_grid:
            for x, label in ((0, "1"), (5000, "2"), (10000, "3")):
                msp.add_line((x + ox, -1500), (x + ox, 9500), dxfattribs={"layer": "S-GRID"})
                for cy in (10300, -2300):
                    msp.add_circle((x + ox, cy), 800, dxfattribs={"layer": "S-GRID-IDEN"})
                    msp.add_text(label, height=500, dxfattribs={"layer": "S-GRID-IDEN"}).set_placement((x - 150 + ox, cy - 250))
            for y, label in ((8000, "A"), (4000, "B"), (0, "C")):
                msp.add_line((-1500 + ox, y), (11500 + ox, y), dxfattribs={"layer": "S-GRID"})
                for cx in (12300, -2300):
                    msp.add_circle((cx + ox, y), 800, dxfattribs={"layer": "S-GRID-IDEN"})
                    msp.add_text(label, height=500, dxfattribs={"layer": "S-GRID-IDEN"}).set_placement((cx - 150 + ox, y - 250))
        msp.add_text("BEDROOM", height=250, dxfattribs={"layer": "A-ANNO-TEXT"}).set_placement((6500 + ox, 5500))
        msp.add_text(title, height=700, dxfattribs={"layer": "G-ANNO-TITL"}).set_placement((1000 + ox, -4500))
    doc.saveas(path)
    return path


def hand_grid(xs=(0, 5000, 10000), ys=(0, 4000, 8000), vl=("1", "2", "3"), hl=("C", "B", "A")) -> Grid:
    return Grid([Axis(l, "V", x, min(ys), max(ys)) for x, l in zip(xs, vl)],
                [Axis(l, "H", y, min(xs), max(xs)) for y, l in zip(ys, hl)], "drawn", "H")


def no_facts() -> PlanFacts:
    return PlanFacts({}, {}, [], [], [])


def frame(ga: LevelGA, g: Grid) -> None:
    """Columns at every intersection, beams on every grid segment, slab in every bay."""
    for i in range(len(g.v)):
        for j in range(len(g.h)):
            ga.toggle_column(g, g.ref(i, j), source="ai")
    for i in range(len(g.v)):
        ga.set_beam(g, g.ref(i, 0), g.ref(i, len(g.h) - 1), True)
    for j in range(len(g.h)):
        ga.set_beam(g, g.ref(0, j), g.ref(len(g.v) - 1, j), True)
    ga.fill_slabs(g, g.ref(0, 0), g.ref(len(g.v) - 1, len(g.h) - 1))


# --- the GA rules ------------------------------------------------------------------------------------------------

@tier("unit")
class GARules(unittest.TestCase):
    def setUp(self):
        self.g = hand_grid()
        self.ga = LevelGA("P1", "First floor", "1")

    def analyse(self, below=None, above=None, facts=None, loads=None):
        numbering = {r: n for n, r in enumerate(sorted(self.ga.columns), start=1)}
        return analyse_level(self.ga, self.g, facts or no_facts(), above, below, loads or {}, numbering)

    def test_a_full_frame_has_one_member_per_bay_and_no_errors(self):
        frame(self.ga, self.g)
        r = self.analyse()
        self.assertEqual(r["counts"]["columns"], 9)
        self.assertEqual(r["counts"]["beams"], 12)                  # 3 lines x 2 spans, both ways
        self.assertEqual(r["counts"]["slabs"], 4)                   # every bay edge has a beam
        self.assertEqual(r["counts"]["errors"], 0)
        spans = sorted({b["span"] for b in r["beams"]})
        self.assertEqual(spans, [4000, 5000])
        self.assertTrue(all(b["continuous"] for b in r["beams"]))

    def test_a_beam_run_splits_only_at_supports(self):
        self.ga.toggle_column(self.g, "A/1")
        self.ga.toggle_column(self.g, "A/3")
        self.ga.set_beam(self.g, "A/1", "A/3", True)
        r = self.analyse()
        self.assertEqual([(b["from"], b["to"], b["span"]) for b in r["beams"]], [("A/1", "A/3", 10000)])

    def test_a_beam_ending_in_air_is_an_error(self):
        self.ga.toggle_column(self.g, "A/1")
        self.ga.set_beam(self.g, "A/1", "A/2", True)
        r = self.analyse()
        self.assertTrue(any(i["severity"] == "error" and "A/2" in i["message"] and "no column" in i["message"] for i in r["issues"]))

    def test_beams_meeting_at_a_corner_with_no_column_is_an_error(self):
        for ref in ("A/1", "C/3"):
            self.ga.toggle_column(self.g, ref)
        self.ga.set_beam(self.g, "A/1", "A/3", True)
        self.ga.set_beam(self.g, "A/3", "C/3", True)
        r = self.analyse()
        self.assertTrue(any("meet at A/3" in i["message"] for i in r["issues"]))

    def test_a_beam_carried_by_a_beam_passing_through_is_supported(self):
        frame(self.ga, self.g)
        self.ga.toggle_column(self.g, "B/2")                        # remove the middle column
        r = self.analyse()
        self.assertEqual(r["counts"]["errors"], 0)

    def test_long_spans_are_flagged(self):
        g = hand_grid(xs=(0, 8000, 19000))
        self.g = g
        for ref in ("A/1", "A/2", "A/3"):
            self.ga.toggle_column(g, ref)
        self.ga.set_beam(g, "A/1", "A/3", True)
        r = self.analyse()
        by_span = {b["span"]: b for b in r["beams"]}
        self.assertTrue(any(i["severity"] == "warning" and i["element"] == by_span[8000]["id"] for i in r["issues"]))
        self.assertTrue(any(i["severity"] == "error" and i["element"] == by_span[11000]["id"] for i in r["issues"]))

    def test_slab_bays_join_into_one_panel_where_no_beam_divides_them(self):
        frame(self.ga, self.g)
        self.ga.set_beam(self.g, "B/1", "B/3", False)
        r = self.analyse()
        self.assertEqual(r["counts"]["slabs"], 2)
        panel = r["slabs"][0]
        self.assertEqual((panel["lx"], panel["ly"]), (5000, 8000))
        self.assertEqual(panel["type"], "two-way")

    def test_a_slab_edge_with_no_beam_is_a_free_edge(self):
        self.ga.set_slab(self.g, self.g.bay_name(0, 0), True)
        r = self.analyse()
        self.assertEqual(len(r["slabs"][0]["free_edges"]), 4)
        self.assertTrue(any("no beam under them" in i["message"] for i in r["issues"]))

    def test_every_member_starts_at_the_standard_initial_size(self):
        frame(self.ga, self.g)
        r = self.analyse()
        self.assertEqual({tuple(c["section"]) for c in r["columns"]}, {(225, 225)})
        self.assertEqual({tuple(b["section"]) for b in r["beams"]}, {(225, 450)})
        self.assertEqual({s["thickness"] for s in r["slabs"]}, {150})
        self.assertEqual({c["sized"] for c in r["columns"] + r["beams"]}, {"initial"})
        roof = LevelGA("P2", "Roof", "R")
        frame(roof, self.g)
        rr = analyse_level(roof, self.g, no_facts(), None, None, {}, {})
        self.assertEqual({tuple(b["section"]) for b in rr["beams"]}, {(225, 300)})

    def test_a_size_says_who_set_it(self):
        frame(self.ga, self.g)
        self.ga.set_size("col:B/2", [300, 300], "design")
        self.ga.set_size("col:A/1", [300, 600], "engineer")
        r = self.analyse()
        by_ref = {c["ref"]: c for c in r["columns"]}
        self.assertEqual((by_ref["B/2"]["section"], by_ref["B/2"]["sized"]), ([300, 300], "design"))
        self.assertEqual((by_ref["A/1"]["section"], by_ref["A/1"]["sized"]), ([300, 600], "engineer"))
        self.ga.set_size("col:A/1", None, "engineer")
        self.assertEqual(self.analyse()["columns"][0]["sized"], "initial")
        again = LevelGA.from_dict(self.ga.to_dict())
        self.assertEqual(again.sized("col:B/2"), "design")

    def test_column_loads_come_from_the_slab_bays_and_the_levels_above(self):
        frame(self.ga, self.g)
        r = self.analyse()
        loads = {c["ref"]: c["load_kn"] for c in r["columns"]}
        self.assertGreater(loads["B/2"], loads["A/1"])              # an interior column carries four bays
        r2 = self.analyse(loads={"B/2": 500.0})
        self.assertEqual({c["ref"]: c["load_kn"] for c in r2["columns"]}["B/2"], loads["B/2"] + 500)

    def test_a_column_with_nothing_below_needs_a_transfer(self):
        frame(self.ga, self.g)
        r = self.analyse(below={"A/1"})
        self.assertTrue(any("no column below" in i["message"] and "B/2" in i["message"] for i in r["issues"]))
        self.assertFalse(next(c for c in r["columns"] if c["ref"] == "B/2")["stacked"])

    def test_walls_above_with_no_beam_are_reported_as_one_run_per_line(self):
        self.ga.toggle_column(self.g, "A/1")
        above = PlanFacts({(1, 0): 1.0, (1, 1): 1.0}, {}, [], [], [])
        r = self.analyse(above=above)
        runs = [i["message"] for i in r["issues"] if "wall above" in i["message"]]
        self.assertEqual(len(runs), 1)
        self.assertIn("C/2–A/2", runs[0])

    def test_saving_the_api_key_replaces_only_that_line(self):
        from oracle.studio.settings import save_api_key
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("OTHER=1\nANTHROPIC_API_KEY=old\nANTHROPIC_API_KEY=older\n", encoding="utf-8")
            save_api_key(" sk-ant-new ", env)
            self.assertEqual(env.read_text(encoding="utf-8"), "OTHER=1\nANTHROPIC_API_KEY=sk-ant-new\n")

    def test_beams_run_only_along_grid_lines(self):
        with self.assertRaises(ValueError):
            self.ga.set_beam(self.g, "A/1", "B/2", True)
        with self.assertRaises(ValueError):
            self.ga.toggle_column(self.g, "Z/9")


# --- a real (synthetic) drawing -------------------------------------------------------------------------------

@tier("integration")
class StudioOnADrawing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = build_drawing(Path(cls.tmp.name) / "two storey.dxf")
        cls.sheet = open_sheet(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_both_floor_plans_are_found_ordered_and_selected(self):
        floors = [v for v in self.sheet.views if v.kind == "floor"]
        self.assertEqual([v.title for v in floors], ["GROUND FLOOR PLAN", "FIRST FLOOR PLAN"])
        self.assertTrue(all(v.include for v in floors))
        self.assertEqual(self.sheet.unit, "mm")

    def test_the_grid_and_its_bubble_labels_are_read(self):
        p = Project(self.sheet)
        g = p.grid
        self.assertEqual(g.source, "drawn")
        self.assertEqual([a.label for a in g.v], ["1", "2", "3"])
        self.assertEqual([a.label for a in g.h], ["C", "B", "A"])
        self.assertEqual([round(a.pos) for a in g.v][1] - round(g.v[0].pos), 5000)
        self.assertEqual(g.ref(0, 2), "A/1")

    def test_levels_are_framings_on_top_of_each_storey(self):
        p = Project(self.sheet)
        self.assertEqual([(lv.ga.name, lv.plan.title, lv.above.title if lv.above else None) for lv in p.levels],
                         [("First floor", "GROUND FLOOR PLAN", "FIRST FLOOR PLAN"), ("Roof", "FIRST FLOOR PLAN", None)])
        self.assertTrue(all(abs(dx) < 1 and abs(dy) < 1 for dx, dy in p.shifts.values()))

    def test_walls_and_stairs_are_measured_on_the_grid(self):
        p = Project(self.sheet)
        ground, first = p.levels[0].plan, p.levels[1].plan
        fg, ff = p.facts(ground), p.facts(first)
        self.assertEqual(fg.wall_v[(0, 0)], 1.0)                    # external wall on grid 1
        self.assertEqual(fg.wall_v[(1, 0)], 0.0)                    # nothing on grid 2 downstairs
        self.assertEqual(ff.wall_v[(1, 0)], 1.0)                    # a wall on grid 2 upstairs
        self.assertEqual(len(fg.stairs), 1)
        self.assertTrue(any(t == "BEDROOM" for _, _, t in fg.rooms))

    def test_the_first_floor_wall_needs_a_beam_under_it(self):
        p = Project(self.sheet)
        frame_edges_only(p.levels[0].ga, p.grid)
        r = p.analysis()[0]
        self.assertTrue(any("wall above along" in i["message"] and "/2" in i["message"] for i in r["issues"]))

    def test_undo_and_redo(self):
        p = Project(self.sheet)
        p.checkpoint()
        p.levels[0].ga.toggle_column(p.grid, "A/1")
        self.assertTrue(p.undo())
        self.assertNotIn("A/1", p.levels[0].ga.columns)
        self.assertTrue(p.redo())
        self.assertIn("A/1", p.levels[0].ga.columns)

    def test_a_grid_can_be_derived_from_the_wall_lines(self):
        from oracle.studio.grid import derive_grid
        first = next(v for v in self.sheet.plans if v.title == "FIRST FLOOR PLAN")
        g = derive_grid(self.sheet, first)
        self.assertEqual(g.source, "derived")
        self.assertEqual([a.label for a in g.v], ["1", "2", "3"])  # grid 2 is the first floor's internal wall
        self.assertEqual([round(g.v[k + 1].pos - g.v[k].pos) for k in range(2)], [5000, 5000])
        self.assertEqual([a.label for a in g.h], ["B", "A"])        # A at the top, as drawn

    def test_a_drawing_without_a_grid_still_gets_one(self):
        p = Project(open_sheet(build_drawing(Path(self.tmp.name) / "no grid.dxf", with_grid=False)))
        self.assertEqual(p.grid.source, "derived")
        self.assertGreaterEqual(min(len(p.grid.v), len(p.grid.h)), 2)
        self.assertTrue(any("derived" in n for n in p.grid.notes))

    def test_images_and_dxf_export(self):
        from oracle.studio.export import export_dxf
        p = Project(self.sheet)
        frame(p.levels[0].ga, p.grid)
        png = p.image(p.levels[0].plan.id)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        out = export_dxf(p, Path(self.tmp.name) / "ga.dxf")
        doc = ezdxf.readfile(out)
        layers = {e.dxf.layer for e in doc.modelspace()}
        self.assertTrue({"S-GRID", "S-COLS", "S-BEAM", "S-SLAB", "S-ARCH-UNDERLAY"} <= layers)
        dims = sorted(round(e.get_measurement()) for e in doc.modelspace() if e.dxftype() == "DIMENSION")
        per_level = [4000, 4000, 5000, 5000, 8000, 10000]                  # bay by bay and overall, both ways
        self.assertEqual(dims, sorted(per_level * len(p.levels)))

    def test_save_and_reopen_keeps_the_ga(self):
        with mock.patch.object(project_mod, "PROJECT_DIR", Path(self.tmp.name) / "projects"):
            p = Project.open(self.path)
            frame(p.levels[0].ga, p.grid)
            p.chat.append({"role": "engineer", "text": "hello"})
            p.save()
            q = Project.open(self.path)
            self.assertEqual(q.levels[0].ga.columns.keys(), p.levels[0].ga.columns.keys())
            self.assertEqual(q.chat[-1]["text"], "hello")


def frame_edges_only(ga: LevelGA, g: Grid) -> None:
    for i in range(len(g.v)):
        for j in range(len(g.h)):
            ga.toggle_column(g, g.ref(i, j))
    for j in range(len(g.h)):
        ga.set_beam(g, g.ref(0, j), g.ref(len(g.v) - 1, j), True)
    for i in (0, len(g.v) - 1):
        ga.set_beam(g, g.ref(i, 0), g.ref(i, len(g.h) - 1), True)


# --- the AI layer, with a fake Claude ---------------------------------------------------------------------------

class FakeStream:
    def __init__(self, answer, stop="end_turn"):
        self.message = SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=json.dumps(answer))])

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        yield SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="thinking_delta", thinking="Looking at the walls."))
        yield SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="text_delta", text="{}"))

    def get_final_message(self):
        return self.message


class FakeClient:
    def __init__(self, answer, stop="end_turn"):
        self.calls = []
        outer = self

        class Messages:
            def stream(self, **kwargs):
                outer.calls.append(kwargs)
                return FakeStream(answer, stop)
        self.beta = SimpleNamespace(messages=Messages())


@tier("integration")
class StudioAI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.sheet = open_sheet(build_drawing(Path(cls.tmp.name) / "two storey.dxf"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.p = Project(self.sheet)
        self.lv = [lv.ga.plan_id for lv in self.p.levels]

    def layout(self):
        return {"summary": "A 5 x 4 m frame on the grid.", "levels": [
            {"level": self.lv[0], "note": "",
             "columns": [{"at": r, "why": "wall corner"} for r in ("A/1", "A/2", "A/3", "C/1", "C/2", "C/3")],
             "beams": [{"from": "A/1", "to": "A/3", "why": "edge"}, {"from": "C/1", "to": "C/3", "why": "edge"},
                       {"from": "A/1", "to": "C/1", "why": "edge"}, {"from": "A/2", "to": "C/2", "why": "under wall"},
                       {"from": "A/3", "to": "C/3", "why": "edge"}, {"from": "A/1", "to": "B/2", "why": "diagonal"}],
             "slabs": [{"from": "A/1", "to": "C/3", "why": "whole floor"}]},
            {"level": self.lv[1], "note": "hipped roof: ring beams", "columns": [{"at": "A/1", "why": "stacks"}],
             "beams": [], "slabs": []}]}

    def test_the_request_shows_the_plans_and_restricts_references_to_the_grid(self):
        client = FakeClient(self.layout())
        ai.generate(self.p, "keep it simple", client=client)
        call = client.calls[0]
        blocks = call["messages"][0]["content"]
        self.assertEqual(sum(b["type"] == "image" for b in blocks), 2)
        schema = call["output_config"]["format"]["schema"]
        self.assertIn("A/1", schema["$defs"]["ref"]["enum"])
        self.assertEqual(len(schema["$defs"]["ref"]["enum"]), 9)
        self.assertEqual(call["model"], ai.MODEL)
        self.assertIn("keep it simple", blocks[-1]["text"])

    def test_a_layout_is_applied_and_a_bad_beam_is_reported_not_drawn(self):
        seen = []
        out = ai.generate(self.p, client=FakeClient(self.layout()), progress=lambda stage, d: seen.append(stage))
        ga = self.p.levels[0].ga
        self.assertEqual(len(ga.columns), 6)
        self.assertEqual(len(ga.slabs), 4)
        self.assertTrue(any("A/1–B/2" in n for n in out["notes"]))
        self.assertEqual(self.p.summary, "A 5 x 4 m frame on the grid.")
        self.assertIn("thinking", seen)
        self.assertEqual(self.p.analysis()[0]["counts"]["errors"], 0)
        self.assertTrue(all(m["source"] == "ai" for m in ga.columns.values()))

    def test_a_revision_applies_only_its_edits_and_can_be_undone(self):
        ai.generate(self.p, client=FakeClient(self.layout()))
        before = dict(self.p.levels[0].ga.columns)
        edit = {"changed": True, "reply": "Removed the column at A/2 and kept the beam through.", "edits": [
            {"level": self.lv[0], "action": "remove", "element": "column", "from": "A/2", "to": "A/2", "why": "asked"}]}
        out = ai.revise(self.p, "remove the column at A/2", client=FakeClient(edit))
        self.assertTrue(out["changed"])
        self.assertNotIn("A/2", self.p.levels[0].ga.columns)
        self.assertEqual(len(self.p.levels[0].ga.beams), 10)       # beams untouched
        self.p.undo()
        self.assertEqual(self.p.levels[0].ga.columns.keys(), before.keys())
        self.assertEqual([m["role"] for m in self.p.chat[-2:]], ["engineer", "ai"])

    def test_a_question_changes_nothing(self):
        ai.generate(self.p, client=FakeClient(self.layout()))
        state = json.dumps([lv.ga.to_dict() for lv in self.p.levels])
        out = ai.revise(self.p, "why A/1?", client=FakeClient({"changed": False, "reply": "It is a wall corner.", "edits": []}))
        self.assertFalse(out["changed"])
        self.assertEqual(json.dumps([lv.ga.to_dict() for lv in self.p.levels]), state)

    def test_a_refusal_or_a_cut_off_answer_is_an_error(self):
        with self.assertRaises(ai.AIError):
            ai.generate(self.p, client=FakeClient(self.layout(), stop="refusal"))
        with self.assertRaises(ai.AIError):
            ai.generate(self.p, client=FakeClient(self.layout(), stop="max_tokens"))
        self.assertEqual(self.p.levels[0].ga.columns, {})

    def test_without_a_key_claude_is_unavailable(self):
        with mock.patch.object(ai, "get_api_key", return_value=None):
            self.assertFalse(ai.available())
            with self.assertRaises(ai.AIUnavailable):
                ai.generate(self.p)


# --- the web API ---------------------------------------------------------------------------------------------------

@tier("integration")
class StudioServer(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from oracle.studio import server
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.drawing = build_drawing(root / "two storey.dxf")
        patches = [mock.patch.object(project_mod, "PROJECT_DIR", root / "projects"),
                   mock.patch.object(server, "PROJECT_DIR", root / "projects"),
                   mock.patch.object(server, "INPUT_DIR", root),
                   mock.patch.object(server, "UPLOAD_DIR", root / "uploads")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.client = TestClient(server.create_app())

    def wait(self, job):
        for _ in range(200):
            j = self.client.get(f"/api/job/{job['job']}").json()
            if j["state"] != "running":
                return j
            time.sleep(0.05)
        self.fail("job did not finish")

    def open(self):
        j = self.wait(self.client.post("/api/open", json={"path": str(self.drawing)}).json())
        self.assertEqual(j["state"], "done", j.get("error"))
        return self.client.get("/api/project").json()

    def test_status_lists_the_drawing(self):
        st = self.client.get("/api/status").json()
        self.assertEqual([d["name"] for d in st["drawings"]], ["two storey.dxf"])
        self.assertIsNone(st["open"])

    def test_a_plan_is_renamed_and_keeps_its_name_when_reopened(self):
        snap = self.open()
        v = next(v for v in snap["views"] if v["include"])
        r = self.client.put("/api/plans", json=[{"id": v["id"], "title": "Ground floor plan (rev B)"}])
        self.assertEqual(r.status_code, 200)
        w = next(x for x in r.json()["views"] if x["id"] == v["id"])
        self.assertEqual((w["title"], w["drawn_title"]), ("Ground floor plan (rev B)", v["title"]))
        self.assertEqual(self.client.put("/api/plans", json=[{"id": v["id"], "title": "  "}]).status_code, 400)
        snap = self.open()                                       # the saved project brings the name back
        w = next(x for x in snap["views"] if x["id"] == v["id"])
        self.assertEqual(w["title"], "Ground floor plan (rev B)")
        self.assertEqual(len(snap["levels"]), 2)

    def test_a_project_is_deleted(self):
        snap = self.open()
        level = snap["levels"][0]["plan_id"]
        self.client.post("/api/ga/edit", json={"level": level, "op": "column", "ref": "A/1"})
        st = self.client.get("/api/status").json()
        self.assertTrue(st["drawings"][0]["has_project"])
        self.assertEqual(self.client.post("/api/project/delete", json={"path": str(Path(self.tmp.name).parent / "x.dxf")}).status_code, 400)
        r = self.client.post("/api/project/delete", json={"path": str(self.drawing)}).json()
        self.assertTrue(r["closed"])
        self.assertIn("two storey.studio.json", r["deleted"])
        st = self.client.get("/api/status").json()
        self.assertIsNone(st["open"])
        self.assertFalse(st["drawings"][0]["has_project"])       # the drawing stays to start again
        self.assertEqual(self.client.get("/api/project").status_code, 409)
        self.client.post("/api/project/delete", json={"path": str(self.drawing), "drawing": True})
        self.assertEqual(self.client.get("/api/status").json()["drawings"], [])

    def test_open_edit_undo_and_export(self):
        snap = self.open()
        self.assertEqual(len(snap["levels"]), 2)
        self.assertFalse(snap["has_ga"])
        level = snap["levels"][0]["plan_id"]
        r = self.client.post("/api/ga/edit", json={"level": level, "op": "column", "ref": "A/1"}).json()
        self.assertEqual(r["ga"][0]["counts"]["columns"], 1)
        self.assertTrue(r["can_undo"])
        r = self.client.post("/api/ga/edit", json={"level": level, "op": "slab_rect", "from": "A/1", "to": "C/3"}).json()
        self.assertEqual(sum(len(s["bays"]) for s in r["ga"][0]["slabs"]), 4)
        r = self.client.post("/api/undo").json()
        self.assertEqual(r["ga"][0]["counts"]["slabs"], 0)
        r = self.client.post("/api/redo").json()
        self.assertEqual(r["ga"][0]["counts"]["slabs"], 1)
        bad = self.client.post("/api/ga/edit", json={"level": level, "op": "beam", "from": "A/1", "to": "B/2"})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("same grid line", bad.json()["detail"])
        self.assertEqual(self.client.get("/api/project").json()["ga"][0]["counts"]["slabs"], 1)
        dxf = self.client.get("/api/export/dxf")
        self.assertEqual(dxf.status_code, 200)
        self.assertIn(b"S-COLS", dxf.content)
        png = self.client.get(f"/api/export/png?plan={level}")
        self.assertEqual(png.content[:4], b"\x89PNG")
        rows = list(csv.reader(io.StringIO(self.client.get("/api/export/schedule.csv").text)))
        self.assertEqual(rows[0][:3], ["Level", "Element", "Type"])
        self.assertTrue(any(r[2] == "Column" and r[3] == "A/1" for r in rows[1:]))

    def test_adding_and_removing_a_grid_line(self):
        snap = self.open()
        first = snap["grid"]["v"][0]
        r = self.client.post("/api/grid", json={"op": "add", "from": first["label"], "offset": 1500}).json()
        added = r["added"]
        self.assertIn(added, [a["label"] for a in r["grid"]["v"]])
        self.assertEqual(r["extra_axes"][0]["label"], added)
        self.assertEqual(next(a for a in r["grid"]["v"] if a["label"] == added)["pos"], first["pos"] + 1500)
        bad = self.client.post("/api/grid", json={"op": "add", "from": first["label"], "offset": 1550})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.post("/api/grid", json={"op": "remove", "label": "nope"}).status_code, 400)
        r = self.client.post("/api/undo").json()
        self.assertNotIn(added, [a["label"] for a in r["grid"]["v"]])
        r = self.client.post("/api/redo").json()
        r = self.client.post("/api/grid", json={"op": "remove", "label": added}).json()
        self.assertEqual(r["extra_axes"], [])
        level = r["levels"][0]["plan_id"]
        self.client.post("/api/ga/edit", json={"level": level, "op": "column", "ref": "A/1"})
        bad = self.client.post("/api/ga/edit", json={"level": level, "op": "size", "key": "col:A/1", "section": [225, 600]})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("widen", bad.json()["detail"])
        ok = self.client.post("/api/ga/edit", json={"level": level, "op": "size", "key": "col:A/1", "section": [450, 225]})
        self.assertEqual(ok.status_code, 200)

    def test_choosing_plans_and_the_drawing_for_the_viewer(self):
        snap = self.open()
        first = next(v for v in snap["views"] if v["title"] == "FIRST FLOOR PLAN")
        r = self.client.put("/api/plans", json=[{"id": first["id"], "include": False}]).json()
        self.assertEqual([l["name"] for l in r["levels"]], ["Roof"])
        drawing = self.client.get(f"/api/plan/{r['levels'][0]['plan_id']}/drawing").json()
        self.assertTrue(drawing["groups"]["wall"])
        self.assertTrue(self.client.get("/api/sheet").json()["views"])

    def test_generate_reports_a_missing_key_as_a_job_error(self):
        self.open()
        with mock.patch.object(ai, "get_api_key", return_value=None):
            j = self.wait(self.client.post("/api/ga/generate", json={}).json())
        self.assertEqual(j["state"], "error")
        self.assertIn("API key", j["error"])

    def test_upload_keeps_only_the_file_name(self):
        data = self.drawing.read_bytes()
        j = self.wait(self.client.post("/api/upload?name=..%2F..%2Fevil.dxf", content=data).json())
        self.assertEqual(j["state"], "done", j.get("error"))
        self.assertTrue((Path(self.tmp.name) / "uploads" / "evil.dxf").exists())

    def test_a_malformed_key_is_refused_before_anything_is_saved(self):
        r = self.client.post("/api/key", json={"key": "hello"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("sk-ant-", r.json()["detail"])

    def test_the_server_reports_whether_its_code_is_current(self):
        from oracle.studio import server
        st = self.client.get("/api/status").json()
        self.assertEqual(st["build"], st["current"])
        with mock.patch.object(server, "code_build", return_value="changed"):
            st = self.client.get("/api/status").json()
        self.assertNotEqual(st["build"], st["current"])

    def test_shutdown_saves_and_stops(self):
        from oracle.studio import server
        self.open()
        with mock.patch.object(server.os, "_exit") as exit_, mock.patch.object(project_mod.Project, "save") as save:
            self.assertTrue(self.client.post("/api/shutdown").json()["stopping"])
            time.sleep(0.7)
        save.assert_called()
        exit_.assert_called_once_with(0)

    def test_the_launcher_reuses_a_current_studio_and_replaces_an_old_one(self):
        from oracle.studio import __main__ as launcher
        with mock.patch.object(launcher, "_existing", return_value=None):
            self.assertFalse(launcher._replace_old(8765, "abc"))
        with mock.patch.object(launcher, "_existing", return_value={"build": "abc"}):
            self.assertTrue(launcher._replace_old(8765, "abc"))
        with mock.patch.object(launcher, "_existing", return_value={"build": "old"}), \
                mock.patch.object(launcher.urllib.request, "urlopen") as urlopen, \
                mock.patch.object(launcher, "_port_free", return_value=True):
            self.assertFalse(launcher._replace_old(8765, "abc"))
        self.assertTrue(urlopen.call_args[0][0].full_url.endswith("/api/shutdown"))

    def test_the_page_is_served(self):
        page = self.client.get("/")
        self.assertIn("Oracle Studio", page.text)
        self.assertEqual(self.client.get("/web/app.js").status_code, 200)


if __name__ == "__main__":
    unittest.main()
