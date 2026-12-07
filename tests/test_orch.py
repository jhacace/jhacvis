"""Orchestrator tests. Run: .venv/bin/python -m unittest tests.test_orch -v"""
import json, pathlib, sys, tempfile, threading, unittest
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from orch import orchestrator as O
from orch.agents import AGENTS, PermissionDenied, ToolBox
from orch.store import Store
from tests.test_qa import serve


class FakeLLM:
    name = "fake"
    def complete(self, system, prompt, schema=None):
        return json.dumps({"cases": [{"id": "x", "title": "ai happy", "kind": "positive", "steps": [
            {"action": "request", "url": "/api/items", "expect": [{"type": "status", "value": 200}]}]},
            {"id": "y", "title": "bad", "steps": [{"action": "request", "url": "/nope"}]}]})   # invalid: no expect


class OrchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.srv, cls.base = serve()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()

    def orch(self, provider=lambda: None):
        d = pathlib.Path(tempfile.mkdtemp())
        return O.Orchestrator(Store(d / "o.db"), provider, d / "runs")

    def plan(self, **kw):
        return {"name": "p", "base_url": self.base, "cases": [
            {"id": "ok", "title": "ok", "requirement": "R1", "steps": [{"action": "request", "url": "/api/items", "expect": [{"type": "status", "value": 200}]}]},
            {"id": "bad", "title": "bad", "requirement": "R2", "steps": [{"action": "request", "url": "/boom", "expect": [{"type": "status", "value": 200}]}]}], **kw}

    def test_routing(self):
        self.assertEqual(O.classify("what's the weather").mode, "A")
        self.assertEqual(O.classify("run the regression tests").workflow, "qa_run")
        self.assertEqual(O.classify("generate test scenarios for login").workflow, "qa_from_requirement")
        self.assertEqual(O.classify("why did the checkout test fail, reproduce it").workflow, "qa_investigate")

    def test_full_workflow(self):
        o = self.orch(); tid = o.submit("qa_run", {"plan": self.plan()})
        self.assertEqual(o.run_task(tid), "succeeded")
        t = o.detail(tid); r = json.loads(t["result"])
        self.assertEqual(r["run_status"], "failed")
        self.assertIn("1/2 passed", r["headline"]); self.assertTrue(pathlib.Path(r["report"]).exists())
        self.assertEqual([s["name"] for s in t["steps"]], ["execute", "investigate", "report"])

    def test_priority_order(self):
        o = self.orch(); a = o.submit("qa_run", {"plan": self.plan()}, priority=9); b = o.submit("qa_run", {"plan": self.plan()}, priority=1)
        self.assertEqual(o.store.next_queued()["id"], b)

    def test_mutation_approval_flow(self):
        o = self.orch()
        p = {"name": "m", "base_url": self.base, "cases": [{"id": "m", "title": "post", "steps": [
            {"action": "request", "method": "POST", "url": "/x", "json": {"a": 1}, "expect": [{"type": "status", "value": 201}]}]}]}
        tid = o.submit("qa_run", {"plan": p})
        self.assertEqual(o.run_task(tid), "awaiting_approval")
        self.assertEqual(o.run_task(tid), "awaiting_approval")            # still paused, nothing ran
        self.assertEqual(o.store.steps(tid), [])
        self.assertTrue(o.approve(tid, "approved")); self.assertFalse(o.approve(tid, "approved"))   # one decision only
        self.assertEqual(o.run_task(tid), "succeeded")
        self.assertEqual(json.loads(o.store.get(tid)["result"])["run_status"], "passed")

    def test_denied_cancels_without_running(self):
        o = self.orch()
        p = {"name": "m", "base_url": self.base, "cases": [{"id": "m", "title": "post", "steps": [
            {"action": "request", "method": "DELETE", "url": "/x", "expect": [{"type": "status", "value": 201}]}]}]}
        tid = o.submit("qa_run", {"plan": p}); o.run_task(tid); o.approve(tid, "denied")
        self.assertEqual(o.run_task(tid), "cancelled"); self.assertEqual(o.store.steps(tid), [])

    def test_cancel_is_final(self):
        o = self.orch(); tid = o.submit("qa_run", {"plan": self.plan()})
        self.assertTrue(o.cancel(tid)); self.assertEqual(o.run_task(tid), "cancelled")
        o.store.set_status(tid, "succeeded"); self.assertEqual(o.store.get(tid)["status"], "cancelled")

    def test_crash_recovery_and_resume_keeps_steps(self):
        o = self.orch(); tid = o.submit("qa_run", {"plan": self.plan()})
        o.store.set_status(tid, "running")
        self.assertEqual(o.recover(), [tid]); self.assertEqual(o.store.get(tid)["status"], "interrupted")
        self.assertTrue(o.resume(tid)); self.assertEqual(o.run_task(tid), "succeeded")

    def test_failed_step_is_resumable(self):
        o = self.orch(); tid = o.submit("qa_run", {"plan": {"name": "x", "cases": [{"id": "a", "title": "t", "steps": []}]}})   # invalid plan -> executor input fails
        self.assertEqual(o.run_task(tid), "failed"); self.assertTrue(o.resume(tid))

    def test_planner_without_model_is_deterministic(self):
        o = self.orch()
        tid = o.submit("qa_from_requirement", {"name": "age", "requirement": "age 1..10", "requirement_id": "R9", "base_url": self.base,
                       "endpoint": {"url": "/x", "valid_status": 201, "invalid_status": 400, "sample": {}},
                       "fields": [{"name": "age", "type": "integer", "min": 1, "max": 10}]})
        self.assertEqual(o.run_task(tid), "awaiting_approval")            # plan review gate
        o.approve(tid, "approved"); self.assertEqual(o.run_task(tid), "awaiting_approval")   # then mutation gate (POST)
        o.approve(tid, "approved"); self.assertEqual(o.run_task(tid), "succeeded")
        plan = json.loads(o.store.steps(tid)[0]["output"])
        self.assertEqual(plan["generated_by"], "deterministic"); self.assertIn("R9", plan["traceability"])

    def test_planner_with_model_validates_ai_cases(self):
        out = AGENTS["qa_planner"].run(AGENTS["qa_planner"].input_model(name="n", requirement="r", base_url=self.base,
              endpoint={"url": "/x"}, fields=[{"name": "f", "type": "enum", "values": ["a"]}]),
              ToolBox(["llm"], {"llm": FakeLLM}, lambda *a: None))
        ids = [c.id for c in out.plan.cases]
        self.assertIn("REQ-ai-1", ids); self.assertEqual(sum("ai-generated" in c.tags for c in out.plan.cases), 1)  # invalid one dropped
        self.assertTrue(any("discarded" in n for n in out.notes))

    def test_toolbox_denies_unlisted_tools(self):
        logs = []
        tb = ToolBox(AGENTS["qa_reporter"].allowed_tools, {"qa.run": lambda: 1, "evidence.load": lambda d: d}, lambda l, m: logs.append((l, m)))
        with self.assertRaises(PermissionDenied): tb("qa.run")        # reporter may not run tests
        self.assertEqual(tb("evidence.load", "d"), "d"); self.assertEqual(logs[0][0], "warn")

    def test_unknown_workflow(self):
        with self.assertRaises(ValueError): self.orch().submit("nope", {})


if __name__ == "__main__":
    unittest.main()
