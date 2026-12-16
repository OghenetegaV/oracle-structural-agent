"""Oracle Agent and the hosted Studio: the agent's loop with a scripted fake Claude, its tools on a real project, and
the web version's visitor sessions, access code and limits. No API key, network or STAAD needed."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from oracle.studio import project as project_mod
from oracle.studio.agent import AgentRun, TOOLS, Toolbox, ToolError
from oracle.studio.project import Project
from tests.test_studio import build_drawing
from tests.tiers import tier


# --- a fake Claude that plays a script of turns ---------------------------------------------------------------------

def tool_use(name, args, n):
    return SimpleNamespace(type="tool_use", id=f"tu_{n}", name=name, input=args)


def text(t):
    return SimpleNamespace(type="text", text=t)


class FakeStream:
    def __init__(self, content):
        stop = "tool_use" if any(b.type == "tool_use" for b in content) else "end_turn"
        self.message = SimpleNamespace(content=content, stop_reason=stop,
                                       usage=SimpleNamespace(input_tokens=1000, output_tokens=200,
                                                             cache_creation_input_tokens=0, cache_read_input_tokens=5000))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        yield SimpleNamespace(type="content_block_start", content_block=SimpleNamespace(type="thinking"))
        yield SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="thinking_delta", thinking="Reading the plans."))
        for b in self.message.content:
            if b.type == "text":
                yield SimpleNamespace(type="content_block_start", content_block=SimpleNamespace(type="text"))
                yield SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="text_delta", text=b.text))

    def get_final_message(self):
        return self.message


class ScriptClient:
    """Each call to stream() plays the next turn of the script and records what it was sent."""

    def __init__(self, turns):
        self.turns, self.calls = list(turns), []
        outer = self

        class Messages:
            def stream(self, **kwargs):
                outer.calls.append(kwargs)
                return FakeStream(outer.turns.pop(0))
        self.beta = SimpleNamespace(messages=Messages())


def wait_for(run, states, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if run.state in states:
            return
        time.sleep(0.02)
    raise AssertionError(f"run is {run.state}, wanted {states}")


@tier("integration")
class AgentLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        patch = mock.patch.object(project_mod, "PROJECT_DIR", root / "projects")
        patch.start()
        self.addCleanup(patch.stop)
        self.p = Project.open(build_drawing(root / "two storey.dxf"))
        import threading
        self.lock = threading.RLock()

    def test_tools_are_strict_and_named(self):
        names = [t["name"] for t in TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for t in TOOLS:
            self.assertTrue(t["strict"])
            self.assertFalse(t["input_schema"]["additionalProperties"])
            self.assertEqual(set(t["input_schema"]["required"]), set(t["input_schema"]["properties"]))

    def test_a_run_asks_the_engineer_and_reports(self):
        client = ScriptClient([
            [tool_use("project_overview", {}, 1)],
            [tool_use("ask_engineer", {"question": "Which design code?", "why": "The brief does not say.",
                                       "options": [{"label": "Eurocode 2", "detail": "UK NA"},
                                                   {"label": "BS 8110", "detail": ""}]}, 2)],
            [tool_use("set_design_code", {"code": "ec2"}, 3), tool_use("get_checks", {"level": None}, 4)],
            [text("## Summary\nA two-storey frame, Eurocode 2.")],
        ])
        run = AgentRun(self.p, self.lock, "Design it.", client=client, save_dir=self.p.home)
        run.start()
        wait_for(run, ("waiting", "done", "error"))
        self.assertEqual(run.state, "waiting", run.error)
        self.assertEqual(run.snapshot()["question"]["question"], "Which design code?")
        run.answer("Eurocode 2")
        wait_for(run, ("done", "error"))
        self.assertEqual(run.state, "done", run.error)
        self.assertEqual(self.p.basis["design_code"], "ec2")
        self.assertIn("Eurocode 2", run.report)
        kinds = [e["t"] for e in run.events]
        self.assertIn("thinking", kinds)
        self.assertEqual([e["name"] for e in run.events if e["t"] == "tool"], ["project_overview", "set_design_code", "get_checks"])
        self.assertTrue(all(e["status"] == "done" for e in run.events if e["t"] == "tool"))
        # the conversation is append-only and the second request carries the first turn's content back unchanged
        self.assertIs(client.calls[1]["messages"][1]["content"], run.messages[1]["content"])
        self.assertEqual(client.calls[0]["model"], "claude-opus-5-5")
        self.assertEqual(client.calls[0]["cache_control"], {"type": "ephemeral"})
        answer = run.messages[4]["content"][0]
        self.assertEqual((answer["type"], answer["content"]), ("tool_result", "Eurocode 2"))
        self.assertGreater(run.cost, 0)
        saved = json.loads((self.p.home / "two storey.agent.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["state"], "done")
        self.assertTrue((self.p.home / "exports" / "two storey - agent report.md").exists())

    def test_defaults_mode_takes_the_recommendation(self):
        client = ScriptClient([
            [tool_use("ask_engineer", {"question": "Foundation?", "why": "x",
                                       "options": [{"label": "Pads", "detail": ""}, {"label": "Raft", "detail": ""}]}, 1)],
            [text("Done.")],
        ])
        run = AgentRun(self.p, self.lock, "", autonomy="defaults", client=client)
        run.start()
        wait_for(run, ("done", "error"))
        self.assertEqual(run.state, "done", run.error)
        q = next(e for e in run.events if e["t"] == "question")
        self.assertEqual((q["answer"], q["default"]), ("Pads", True))
        self.assertEqual(run.messages[2]["content"][0]["content"], "(default) Pads")

    def test_a_tool_error_goes_back_to_claude(self):
        client = ScriptClient([
            [tool_use("run_design", {}, 1)],              # no design code yet: refused, the run carries on
            [text("I need the code first.")],
        ])
        run = AgentRun(self.p, self.lock, "", client=client)
        run.start()
        wait_for(run, ("done", "error"))
        self.assertEqual(run.state, "done", run.error)
        res = run.messages[2]["content"][0]
        self.assertTrue(res["is_error"])
        ev = next(e for e in run.events if e["t"] == "tool")
        self.assertEqual(ev["status"], "error")

    def test_the_spending_cap_stops_a_run(self):
        client = ScriptClient([[tool_use("project_overview", {}, n)] for n in range(10)])
        with mock.patch.dict("os.environ", {"ORACLE_RUN_CAP_USD": "0.01"}):
            run = AgentRun(self.p, self.lock, "", client=client)
            run.start()
            wait_for(run, ("done", "error"))
        self.assertEqual(run.state, "error")
        self.assertIn("spending cap", run.error)

    def test_stop_while_waiting(self):
        client = ScriptClient([[tool_use("ask_engineer", {"question": "Q?", "why": "", "options": [{"label": "A", "detail": ""}]}, 1)]])
        run = AgentRun(self.p, self.lock, "", client=client)
        run.start()
        wait_for(run, ("waiting",))
        run.stop()
        wait_for(run, ("stopped",))

    def test_edit_tools_change_the_ga_on_the_grid(self):
        box = Toolbox(self.p, self.lock, ask=lambda *a: "", progress=lambda *a: None)
        lv = self.p.levels[0]
        box.run("edit_ga", {"level": lv.ga.plan_id, "op": "add_column", "at": "A/1", "to": None})
        self.assertIn("A/1", lv.ga.columns)
        with self.assertRaises(ToolError):
            box.run("edit_ga", {"level": lv.ga.plan_id, "op": "add_column", "at": "Z/99", "to": None})
        with self.assertRaises(ToolError):
            box.run("look_at_level", {"level": "no such level"})
        img = box.run("look_at_level", {"level": lv.ga.name})
        self.assertEqual(img[1]["type"], "image")
        overview = json.loads(box.run("project_overview", {}))
        self.assertEqual(len(overview["levels"]), 2)


@tier("integration")
class HostedStudio(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from oracle.studio import hosting, server
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        samples = root / "samples"
        samples.mkdir()
        build_drawing(samples / "Sample house.dxf")
        env = {"ORACLE_WORK_DIR": str(root / "work"), "ORACLE_ACCESS_CODE": "letmein", "ORACLE_INSECURE_COOKIES": "1"}
        for p in (mock.patch.dict("os.environ", env), mock.patch.object(hosting, "SAMPLES", samples)):
            p.start()
            self.addCleanup(p.stop)
        self.root = root
        self.app = server.create_app(hosted=True)
        self.a, self.b = TestClient(self.app), TestClient(self.app)

    def enter(self, c):
        self.assertEqual(c.post("/api/access", json={"code": "letmein"}).status_code, 200)

    def wait(self, c, job):
        for _ in range(300):
            j = c.get(f"/api/job/{job['job']}").json()
            if j["state"] != "running":
                return j
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_the_access_code_is_needed(self):
        self.assertEqual(self.a.get("/api/status").status_code, 401)
        self.assertIn("Access code", self.a.get("/").text)
        with mock.patch("time.sleep"):
            self.assertEqual(self.a.post("/api/access", json={"code": "nope"}).status_code, 403)
        self.enter(self.a)
        st = self.a.get("/api/status").json()
        self.assertTrue(st["hosted"])
        self.assertEqual([s["name"] for s in st["samples"]], ["Sample house.dxf"])
        page = self.a.get("/").text                                 # Studio, with the agent in its Assistant panel
        self.assertIn('data-mode="agent"', page)
        self.assertIn("/web/agent-panel.js", page)
        self.assertEqual(self.a.get("/web/agent-panel.js").status_code, 200)
        old = self.a.get("/agent", follow_redirects=False)            # the old agent page's address lands in Studio
        self.assertEqual((old.status_code, old.headers["location"]), (307, "/#ga"))
        self.assertFalse(list((self.root / "work").glob("*")) == [], "the entered visitor has a folder")

    def test_cookies_are_https_only_only_over_https(self):
        from fastapi.testclient import TestClient
        with mock.patch.dict("os.environ", {"ORACLE_INSECURE_COOKIES": ""}):
            r = self.a.post("/api/access", json={"code": "letmein"})              # plain http: a phone on the Wi-Fi
            self.assertNotIn("secure", r.headers["set-cookie"].lower())
            r = TestClient(self.app, base_url="https://testserver").post("/api/access", json={"code": "letmein"})
            self.assertIn("secure", r.headers["set-cookie"].lower())            # online, behind https

    def test_visitors_are_kept_apart(self):
        self.enter(self.a)
        self.enter(self.b)
        j = self.wait(self.a, self.a.post("/api/open", json={"sample": "Sample house.dxf"}).json())
        self.assertEqual(j["state"], "done", j.get("error"))
        self.assertEqual(self.a.get("/api/status").json()["open"]["file"], "Sample house.dxf")
        self.assertIsNone(self.b.get("/api/status").json()["open"])          # b sees nothing of a's
        self.assertEqual(self.b.get("/api/status").json()["drawings"], [])
        folders = [f for f in (self.root / "work").iterdir() if f.is_dir()]
        self.assertEqual(len(folders), 2)
        saved = list((self.root / "work").glob("*/projects/Sample house.studio.json"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(self.a.get(f"/api/agent/level/{self.a.get('/api/project').json()['levels'][0]['plan_id']}.png").status_code, 200)

    def test_dxf_only_and_desktop_endpoints_refused(self):
        self.enter(self.a)
        r = self.a.post("/api/upload?name=plan.dwg", content=b"x")
        self.assertEqual(r.status_code, 400)
        self.assertIn("DXF", r.json()["detail"])
        for path in ("/api/shutdown", "/api/restart"):
            self.assertEqual(self.a.post(path).status_code, 403)
        self.assertEqual(self.a.post("/api/key", json={"key": "x"}).status_code, 403)
        self.assertEqual(self.a.post("/api/open", json={"path": "../../etc/passwd"}).status_code, 400)

    def test_an_upload_opens_in_the_visitors_folder(self):
        self.enter(self.a)
        data = (self.root / "samples" / "Sample house.dxf").read_bytes()
        j = self.wait(self.a, self.a.post("/api/upload?name=My%20plans.dxf", content=data).json())
        self.assertEqual(j["state"], "done", j.get("error"))
        mine = list((self.root / "work").glob("*/uploads/My plans.dxf"))
        self.assertEqual(len(mine), 1)

    def test_the_agent_runs_through_the_api(self):
        self.enter(self.a)
        self.wait(self.a, self.a.post("/api/open", json={"sample": "Sample house.dxf"}).json())
        self.app.state.agent_client = ScriptClient([[tool_use("project_overview", {}, 1)], [text("Report.")]])
        with mock.patch("oracle.studio.ai.available", return_value=True):
            r = self.a.post("/api/agent/start", json={"brief": "Go", "autonomy": "ask"})
        self.assertEqual(r.status_code, 200, r.text)
        for _ in range(200):
            run = self.a.get("/api/agent").json()["run"]
            if run["state"] in ("done", "error"):
                break
            time.sleep(0.05)
        self.assertEqual(run["state"], "done", run.get("error"))
        self.assertEqual(run["report"], "Report.")
        v = run["version"]
        self.assertTrue(self.a.get(f"/api/agent?since={v}").json()["unchanged"])
        self.enter(self.b)
        self.assertIsNone(self.b.get("/api/agent").json()["run"])          # b sees nothing of a's run

    def test_the_free_demo_runs_without_a_key(self):
        self.enter(self.a)
        self.wait(self.a, self.a.post("/api/open", json={"sample": "Sample house.dxf"}).json())
        with mock.patch("oracle.studio.ai.available", return_value=False):
            self.assertEqual(self.a.post("/api/agent/start", json={"brief": ""}).status_code, 400)
            r = self.a.post("/api/agent/start", json={"brief": "", "autonomy": "ask", "demo": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["demo"])
        self.a.post("/api/agent/stop")
        for _ in range(200):
            run = self.a.get("/api/agent").json()["run"]
            if run["state"] in ("stopped", "done", "error"):
                break
            time.sleep(0.05)
        self.assertEqual(run["state"], "stopped", run.get("error"))
        self.assertEqual(run["cost_usd"], 0)

    def test_old_sessions_are_swept(self):
        self.enter(self.a)
        self.a.get("/api/status")
        sessions = self.app.state.sessions
        with mock.patch.dict("os.environ", {"ORACLE_KEEP_DAYS": "0"}):
            time.sleep(0.01)
            gone = sessions.sweep()
        self.assertEqual(len(gone), 1)
        self.assertEqual([f for f in (self.root / "work").iterdir() if f.is_dir()], [])


@tier("integration")
class FreeDemo(unittest.TestCase):
    """The scripted demo (oracle.studio.agent.demo) drives the real tools and Studio's engines, with no Claude."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for p in (mock.patch.object(project_mod, "PROJECT_DIR", root / "projects"),
                  mock.patch.dict("os.environ", {"ORACLE_ANALYSIS": "frame"}),
                  # the engines behind these two have their own tests; here they only need to answer
                  mock.patch.object(Toolbox, "t_make_drawings", lambda self: json.dumps(
                      {"drawings": [{"number": "S-010", "title": "General arrangement", "sheets": 1}]})),
                  mock.patch.object(Toolbox, "t_make_calc_sheets", lambda self: json.dumps(
                      {"sheets": 9, "status": "PRELIMINARY", "failed": 0}))):
            p.start()
            self.addCleanup(p.stop)
        self.p = Project.open(build_drawing(root / "two storey.dxf"))
        import threading
        self.lock = threading.RLock()

    def play(self, brief, answers):
        from oracle.studio.agent.demo import DemoClient
        run = AgentRun(self.p, self.lock, brief, client=DemoClient(pace=0), save_dir=self.p.home)
        run.start()
        asked = []
        end = time.time() + 240
        while run.state not in ("done", "error", "stopped") and time.time() < end:
            if run.state == "waiting":
                q = run.snapshot()["question"]
                asked.append(q["question"])
                run.answer(answers.get(q["question"].split(" ")[0], q["options"][0]["label"]))
            time.sleep(0.02)
        self.assertEqual(run.state, "done", run.error)
        return run, asked

    def test_the_demo_asks_designs_and_reports(self):
        run, asked = self.play("", {"Which": "BS 8110"})
        self.assertTrue(asked[0].startswith("Which design code"))
        self.assertTrue(asked[1].startswith("Here is the GA"))
        self.assertTrue(any(q.startswith("The stair") for q in asked))            # it fails as drawn: its schemes are offered
        self.assertEqual(self.p.basis["design_code"], "bs8110")
        self.assertEqual(run.cost, 0)
        self.assertTrue(run.snapshot()["demo"])
        self.assertTrue(run.report.startswith("> **Demo run (scripted, no AI).**"))
        self.assertIn("BS 8110", run.report)
        self.assertIn("The analysis is preliminary", run.report)
        tools = [e["name"] for e in run.events if e["t"] == "tool"]
        self.assertEqual(tools[:5], ["project_overview", "set_design_code", "propose_ga", "get_checks", "look_at_level"])
        self.assertEqual(tools[-2:], ["make_drawings", "make_calc_sheets"])
        self.assertTrue(all(e["status"] == "done" for e in run.events if e["t"] == "tool"))
        self.assertEqual(list(self.p.decisions["stair_schemes"].values()), ["across"])   # the recommended scheme

    def test_a_code_in_the_brief_is_not_asked_for(self):
        run, asked = self.play("Design to Eurocode 2. Storey height 3.0 m.", {})
        self.assertFalse(any(q.startswith("Which design code") for q in asked))
        self.assertEqual(self.p.basis["design_code"], "ec2")

    def test_no_grid_ends_with_an_explanation(self):
        from oracle.studio.agent.demo import next_turn
        msgs = [{"role": "user", "content": "The engineer's brief:\n\nx\n\ny"}]
        _thinking, blocks = next_turn(msgs)
        msgs += [{"role": "assistant", "content": blocks},
                 {"role": "user", "content": [{"type": "tool_result", "tool_use_id": blocks[0].id,
                                               "content": json.dumps({"grid": None})}]}]
        _thinking, blocks = next_turn(msgs)
        self.assertEqual(blocks[0].type, "text")
        self.assertIn("no structural grid", blocks[0].text)


if __name__ == "__main__":
    unittest.main()
