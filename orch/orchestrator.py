"""Central orchestrator: intent -> workflow -> agents, with persistence, priorities, approvals, cancel and resume."""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel

from qa import TestPlan, run_plan
from qa.engine import load_run
from qa.report import write_reports

from . import llm
from .agents import AGENTS, ExecutorIn, InvestigatorIn, PlannerIn, ReporterIn, ToolBox
from .store import TERMINAL, Store

RUNS = Path(__file__).parent.parent / "state" / "qa_runs"


# ------------------------------------------------------------------ intent
@dataclass
class Intent:
    mode: str            # "A" personal assistant | "B" QA engineer
    workflow: str | None
    why: str


_QA = re.compile(r"\b(test plan|regression|test cases?|test scenarios?|qa\b|playwright|selenium|automation test|run (the )?tests?|"
                 r"bug report|reproduce|repro steps|acceptance criteria|boundary|negative test|api test|jira ticket)\b", re.I)


def classify(text: str) -> Intent:
    """Deterministic router (works offline). Mode A requests are served by the live chat, so workflow is None."""
    t = text.strip()
    if not _QA.search(t):
        return Intent("A", None, "no QA vocabulary")
    if re.search(r"\b(reproduce|repro|why did .* fail|investigate)\b", t, re.I):
        return Intent("B", "qa_investigate", "investigation wording")
    if re.search(r"\b(run|execute)\b.*\b(plan|tests?|regression)\b", t, re.I):
        return Intent("B", "qa_run", "run wording")
    if re.search(r"\b(generate|write|design|create|plan)\b", t, re.I):
        return Intent("B", "qa_from_requirement", "planning wording")
    return Intent("B", None, "QA topic, workflow unclear: ask which")


# ------------------------------------------------------------------ workflows
@dataclass
class StepDef:
    name: str
    agent: str
    build: Callable[[dict], BaseModel]
    approval: Callable[[dict], str | None] = lambda ctx: None
    when: Callable[[dict], bool] = lambda ctx: True


def _mut_question(plan: TestPlan) -> str | None:
    if not plan.needs_mutation_approval:
        return None
    n = sum(1 for c in plan.cases for s in c.steps if s.mutating)
    hosts = ", ".join(sorted({s.url.split('/')[2] if '://' in (s.url or '') else (plan.base_url or 'base_url') for c in plan.cases for s in c.steps if s.mutating}))
    return f"This plan sends {n} state-changing request(s) (POST/PUT/PATCH/DELETE) to {hosts}. Allow it?"


def _plan_from_ctx(ctx: dict) -> TestPlan:
    if "plan_step" in ctx["out"]:
        return TestPlan.model_validate(ctx["out"]["plan_step"]["plan"])
    p = ctx["input"]["plan"]
    return TestPlan.model_validate(p if isinstance(p, dict) else __import__("json").loads(Path(p).read_text()))


def _run_dir(ctx: dict) -> str:
    return str(RUNS / ctx["task_id"])


def _approved(ctx: dict, name: str) -> bool:
    return ctx["approved"].get(name) == "approved"


EXEC = StepDef("execute", "qa_executor",
               lambda c: ExecutorIn(plan=_plan_from_ctx(c), out_dir=_run_dir(c), mutations_approved=_approved(c, "execute")),
               approval=lambda c: _mut_question(_plan_from_ctx(c)))
INVEST = StepDef("investigate", "qa_investigator", lambda c: InvestigatorIn(plan=_plan_from_ctx(c), out_dir=_run_dir(c)),
                 when=lambda c: c["out"]["execute"]["status"] != "passed")
REPORT = StepDef("report", "qa_reporter",
                 lambda c: ReporterIn(plan=_plan_from_ctx(c), out_dir=_run_dir(c),
                                      findings=(c["out"].get("investigate") or {}).get("findings", [])))

WORKFLOWS: dict[str, list[StepDef]] = {
    "qa_run": [EXEC, INVEST, REPORT],
    "qa_from_requirement": [
        StepDef("plan_step", "qa_planner", lambda c: PlannerIn.model_validate(c["input"]),
                approval=lambda c: "Review the generated test plan before it is executed. Approve to run it."),
        EXEC, INVEST, REPORT],
}


# ------------------------------------------------------------------ orchestrator
class Orchestrator:
    def __init__(self, store: Store | None = None, provider: Callable[[], Any] = llm.get_provider, runs_dir: Path = RUNS):
        self.store, self.provider, self.runs = store or Store(), provider, Path(runs_dir)
        global RUNS
        RUNS = self.runs
        self.recover()

    # -- public API
    def submit(self, workflow: str, inp: dict, priority: int = 5, title: str | None = None) -> str:
        if workflow not in WORKFLOWS:
            raise ValueError(f"unknown workflow {workflow!r}; have {sorted(WORKFLOWS)}")
        return self.store.create(title or workflow, "B", workflow, inp, priority)

    def cancel(self, tid: str) -> bool:
        t = self.store.get(tid)
        if not t or t["status"] in TERMINAL:
            return False
        self.store.set_status(tid, "cancelled", error="cancelled by user")
        self.store.event(tid, "info", "orchestrator", "cancelled")
        return True

    def approve(self, tid: str, decision: str, by: str = "user") -> bool:
        """decision: approved | denied. Only a human endpoint should call this; agents have no such tool."""
        t = self.store.get(tid)
        if not t or t["status"] != "awaiting_approval" or decision not in ("approved", "denied"):
            return False
        idx = next((a["idx"] for a in self.store.q("SELECT idx FROM approvals WHERE task_id=? AND decision IS NULL", tid)), None)
        if idx is None or not self.store.decide(tid, idx, decision, by):
            return False
        self.store.event(tid, "info", "orchestrator", f"approval {decision} by {by}")
        self.store.set_status(tid, "queued")
        return True

    def resume(self, tid: str) -> bool:
        t = self.store.get(tid)
        if not t or t["status"] not in ("interrupted", "failed"):
            return False
        self.store.x("UPDATE tasks SET status='queued', error=NULL, updated=? WHERE id=?", time.time(), tid)
        self.store.event(tid, "info", "orchestrator", "resumed: finished steps are kept")
        return True

    def recover(self) -> list[str]:
        """After a crash/restart, anything left 'running' was interrupted. Never auto-resumes (could repeat side effects)."""
        ids = [t["id"] for t in self.store.list("running")]
        for tid in ids:
            self.store.set_status(tid, "interrupted", error="process stopped while running")
            self.store.event(tid, "warn", "orchestrator", "interrupted by restart; resume to continue")
        return ids

    def detail(self, tid: str) -> dict | None:
        t = self.store.get(tid)
        if not t:
            return None
        return {**t, "steps": self.store.steps(tid), "events": self.store.events(tid),
                "approval": next(iter(self.store.q("SELECT * FROM approvals WHERE task_id=? AND decision IS NULL", tid)), None)}

    # -- execution
    def _tools(self, tid: str, agent: str) -> ToolBox:
        spec = AGENTS[agent]
        cancelled = lambda: (self.store.get(tid) or {}).get("status") == "cancelled"

        def qa_run(plan, out_dir, only=None):
            return run_plan(plan, out_dir, only=only, should_cancel=cancelled,
                            on_progress=lambda i, c: self.store.event(tid, "info", agent, f"case {i}: {c.status}"))
        impl = {"qa.run": qa_run, "evidence.load": lambda d: load_run(Path(d)),
                "evidence.write_reports": write_reports, "llm": self.provider}
        return ToolBox(spec.allowed_tools, impl, lambda lvl, msg: self.store.event(tid, lvl, agent, msg))

    def run_task(self, tid: str) -> str:
        """Run (or continue) one task synchronously; returns its resulting status. Safe to call again after pause/crash."""
        t = self.store.get(tid)
        if not t or t["status"] in TERMINAL:
            return t["status"] if t else "missing"
        wf = WORKFLOWS[t["workflow"]]
        self.store.set_status(tid, "running")
        done = {s["name"]: s for s in self.store.steps(tid) if s["status"] == "succeeded"}
        import json
        ctx = {"task_id": tid, "input": json.loads(t["input"]), "out": {n: json.loads(s["output"]) for n, s in done.items()},
               "approved": {}}
        for idx, sd in enumerate(wf):
            if (self.store.get(tid) or {})["status"] == "cancelled":
                return "cancelled"
            if sd.name in done:
                continue
            try:
                if not sd.when(ctx):
                    self.store.step_start(tid, idx, sd.name, sd.agent, {})
                    self.store.step_end(tid, idx, "succeeded", {"skipped": True})
                    ctx["out"][sd.name] = {"skipped": True}
                    continue
                q = sd.approval(ctx)
                if q:
                    a = self.store.approval(tid, idx)
                    if a is None:
                        self.store.ask_approval(tid, idx, q, {"step": sd.name})
                        self.store.set_status(tid, "awaiting_approval")
                        self.store.event(tid, "info", "orchestrator", f"waiting for approval: {q}")
                        return "awaiting_approval"
                    if a["decision"] is None:
                        self.store.set_status(tid, "awaiting_approval")
                        return "awaiting_approval"
                    if a["decision"] == "denied":
                        self.store.set_status(tid, "cancelled", error=f"approval denied at {sd.name}")
                        return "cancelled"
                    ctx["approved"][sd.name] = "approved"
                spec = AGENTS[sd.agent]
                inp = sd.build(ctx)
                self.store.step_start(tid, idx, sd.name, sd.agent, json.loads(inp.model_dump_json()))
                self.store.event(tid, "info", sd.agent, f"step {sd.name} started")
                out = spec.run(inp, self._tools(tid, sd.agent))
                spec.output_model.model_validate(out.model_dump())      # contract check on the way out
                payload = json.loads(out.model_dump_json())
                self.store.step_end(tid, idx, "succeeded", payload)
                ctx["out"][sd.name] = payload
                self.store.event(tid, "info", sd.agent, f"step {sd.name} done")
            except Exception as e:
                msg = f"{type(e).__name__}: {e}"[:400]
                self.store.step_end(tid, idx, "failed", None, msg)
                self.store.event(tid, "error", sd.agent, f"step {sd.name} failed: {msg}")
                self.store.set_status(tid, "failed", error=msg)
                return "failed"
            if (self.store.get(tid) or {})["status"] == "cancelled":
                return "cancelled"
        rep = ctx["out"].get("report", {})
        ex = ctx["out"].get("execute", {})
        self.store.set_status(tid, "succeeded", result={"headline": rep.get("headline", ""), "report": rep.get("report_path", ""),
                                                        "bug_drafts": rep.get("bug_drafts_path", ""), "run_status": ex.get("status", "")})
        self.store.event(tid, "info", "orchestrator", f"finished: {rep.get('headline', '')}")
        return "succeeded"

    async def worker(self, poll: float = 1.0) -> None:
        """Background loop: highest priority first, one task at a time (browsers are heavy)."""
        while True:
            nxt = self.store.next_queued()
            if nxt:
                await asyncio.to_thread(self.run_task, nxt["id"])
            else:
                await asyncio.sleep(poll)
