"""QA engine tests. Run: .venv/bin/python -m unittest tests.test_qa -v   (browser tests skip if Chromium is absent)"""
import json
import pathlib
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from qa import TestPlan, run_plan
from qa.api_runner import json_path, MISSING
from qa.datagen import boundary_values
from qa.engine import MutationNotApproved, load_run
from qa.investigate import investigate
from qa.models import Step
from qa.report import bug_drafts, regression_report

PAGE = b"""<html><body><h1 id=t>Hello</h1><input id=n><button id=b onclick="document.getElementById('o').innerText='Hi '+document.getElementById('n').value">Go</button>
<div id=o></div><button id=bad onclick="fetch('/boom');console.error('kaboom')">Bad</button></body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body, ctype="application/json"):
        self.send_response(code); self.send_header("Content-Type", ctype); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        if self.path == "/": self._send(200, PAGE, "text/html")
        elif self.path == "/api/items": self._send(200, json.dumps({"items": [{"id": 7, "name": "a"}], "n": 1}).encode())
        elif self.path == "/boom": self._send(500, b'{"error":"db down"}')
        else: self._send(404, b'{"error":"nope"}')

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); body = json.loads(self.rfile.read(n) or b"{}")
        self._send(201, json.dumps({"id": 99, "echo": body}).encode())


def serve():
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_address[1]}"


def browser_ok() -> bool:
    try:
        from qa.browser_runner import Browser
        Browser(True).close(); return True
    except Exception:
        return False


def plan(base, cases, **kw):
    return TestPlan.model_validate({"name": "t", "base_url": base, "cases": cases, **kw})


def req(url, status=200, **kw):
    return {"action": "request", "url": url, "expect": [{"type": "status", "value": status}], **kw}


class ModelTests(unittest.TestCase):
    def test_step_validation(self):
        with self.assertRaises(ValueError): Step(action="nope")
        with self.assertRaises(ValueError): Step(action="request", url="/x")          # no assertion
        with self.assertRaises(ValueError): Step(action="click")                      # no selector
        with self.assertRaises(ValueError): TestPlan(name="x", cases=[{"id": "a", "title": "t", "steps": [{"action": "goto", "url": "/"}]}] * 2)

    def test_json_path(self):
        d = {"a": {"b": [{"c": 5}]}}
        self.assertEqual(json_path(d, "a.b[0].c"), 5)
        self.assertIs(json_path(d, "a.b[1]"), MISSING)
        self.assertIs(json_path(d, "a.x"), MISSING)


class DatagenTests(unittest.TestCase):
    def test_integer_bounds(self):
        v = {(x["value"]): x["valid"] for x in boundary_values({"type": "integer", "min": 1, "max": 10})}
        self.assertTrue(v[1] and v[10]); self.assertFalse(v[0] if 0 in v and False else v[11]); self.assertFalse(v[0])
    def test_string_bounds(self):
        v = {len(x["value"]): x["valid"] for x in boundary_values({"type": "string", "min": 2, "max": 5}) if isinstance(x["value"], str) and set(x["value"]) == {"x"}}
        self.assertEqual((v[2], v[1], v[5], v[6]), (True, False, True, False))
    def test_bad_type(self):
        with self.assertRaises(ValueError): boundary_values({"type": "blob"})


class ApiEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.srv, cls.base = serve()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()

    def run_(self, cases, **kw):
        d = pathlib.Path(tempfile.mkdtemp())
        p = plan(self.base, cases, **kw)
        return p, run_plan(p, d, **{k: v for k, v in kw.items() if k in ("resume",)}), d

    def test_pass_and_save_chain(self):
        _, run, _ = self.run_([{"id": "A", "title": "chain", "steps": [
            {"action": "request", "url": "/api/items", "save": {"first": "items[0].id"},
             "expect": [{"type": "status", "value": 200}, {"type": "json_path", "target": "n", "equals": 1}]},
            {"action": "request", "method": "POST", "url": "/x", "json": {"id": "{{first}}"},
             "expect": [{"type": "json_path", "target": "echo.id", "equals": "7"}]}]}], allow_mutations=True)
        self.assertEqual(run.status, "passed", run.cases[0].steps)

    def test_failure_has_evidence_and_stops(self):
        p, run, d = self.run_([{"id": "F", "title": "wrong", "steps": [req("/boom", 200), req("/api/items")]}])
        c = run.cases[0]
        self.assertEqual((run.status, c.status, len(c.steps)), ("failed", "failed", 1))
        self.assertTrue((d / c.evidence[0]).exists())

    def test_unreachable_is_error_not_crash(self):
        _, run, _ = self.run_([{"id": "E", "title": "down", "steps": [req("http://127.0.0.1:1/x")]}], allowed_hosts=["127.0.0.1"])
        self.assertEqual(run.cases[0].status, "error")

    def test_host_allowlist(self):
        _, run, _ = self.run_([{"id": "H", "title": "x", "steps": [req("http://example.com/")]}])
        self.assertIn("host not allowed", run.cases[0].steps[0].detail)

    def test_mutation_requires_approval(self):
        p = plan(self.base, [{"id": "M", "title": "x", "steps": [req("/x", 201, method="POST")]}])
        with self.assertRaises(MutationNotApproved): run_plan(p, tempfile.mkdtemp())

    def test_resume_skips_finished_cases_and_cancel(self):
        d = pathlib.Path(tempfile.mkdtemp())
        p = plan(self.base, [{"id": "1", "title": "a", "steps": [req("/api/items")]}, {"id": "2", "title": "b", "steps": [req("/api/items")]}])
        n = []
        r = run_plan(p, d, should_cancel=lambda: len(n) >= 1, on_progress=lambda *a: n.append(1))
        self.assertEqual((r.status, len(r.cases)), ("cancelled", 1))
        r2 = run_plan(p, d, resume=True, on_progress=lambda *a: n.append(1))
        self.assertEqual((r2.status, len(r2.cases), len(n)), ("passed", 2, 2))  # case 1 not re-run
        self.assertEqual(len(load_run(d).cases), 2)

    def test_investigate_and_report(self):
        p, run, d = self.run_([{"id": "S", "title": "server", "requirement": "REQ-1", "steps": [req("/boom", 200)]},
                               {"id": "G", "title": "good", "requirement": "REQ-2", "steps": [req("/api/items")]}])
        f = investigate(run, p, rerun=lambda ids: run_plan(p, d / "_r", only=ids), attempts=2)
        self.assertEqual(len(f), 1); self.assertEqual(f[0].case_id, "S")
        self.assertEqual(f[0].category, "server-error"); self.assertTrue(f[0].reproduced)
        rep = regression_report(run, f, p)
        self.assertIn("REQ-1 | 1 | 0 | AT RISK", rep); self.assertIn("REQ-2 | 1 | 1 | OK", rep)
        self.assertIn("[DRAFT]", bug_drafts(run, f, p))

    def test_environment_failures_are_not_bug_drafts(self):
        p, run, _ = self.run_([{"id": "E", "title": "down", "steps": [req("http://127.0.0.1:1/x")]}], allowed_hosts=["127.0.0.1"])
        f = investigate(run, p)
        self.assertEqual(f[0].category, "environment"); self.assertIn("No product-defect", bug_drafts(run, f, p))


@unittest.skipUnless(browser_ok(), "Chromium not installed")
class BrowserEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.srv, cls.base = serve()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()

    def go(self, steps):
        d = pathlib.Path(tempfile.mkdtemp())
        return run_plan(plan(self.base, [{"id": "U", "title": "ui", "steps": steps}]), d), d

    def test_ui_flow_passes_with_trace(self):
        run, d = self.go([{"action": "goto", "url": "/"}, {"action": "expect_text", "selector": "#t", "value": "Hello"},
                          {"action": "fill", "selector": "#n", "value": "Ace"}, {"action": "click", "selector": "#b"},
                          {"action": "expect_text", "selector": "#o", "value": "Hi Ace"}, {"action": "expect_count", "selector": "button", "count": 2}])
        self.assertEqual(run.status, "passed", [s.detail for s in run.cases[0].steps])
        self.assertTrue((d / "evidence/U/trace.zip").exists())

    def test_ui_failure_screenshot_and_signals(self):
        run, d = self.go([{"action": "goto", "url": "/"}, {"action": "click", "selector": "#bad"},
                          {"action": "expect_text", "selector": "#t", "value": "Nope", "timeout_ms": 800}])
        c = run.cases[0]
        self.assertEqual(c.status, "failed")
        self.assertTrue(any("FAILED.png" in e for e in c.evidence))
        self.assertTrue(any("kaboom" in m for m in c.console_errors)); self.assertTrue(any("500" in n for n in c.network_failures))
        f = investigate(run)[0]
        self.assertTrue(f.signals)

    def test_missing_selector_times_out_as_failure(self):
        run, _ = self.go([{"action": "goto", "url": "/"}, {"action": "click", "selector": "#ghost", "timeout_ms": 500}])
        self.assertEqual(run.cases[0].status, "failed")

    def test_blocked_host_in_page(self):
        run, _ = self.go([{"action": "goto", "url": "http://example.com/"}])
        self.assertIn("host not allowed", run.cases[0].steps[0].detail)


if __name__ == "__main__":
    unittest.main()
