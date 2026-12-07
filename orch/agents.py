"""Agent contracts: every agent has a role, typed input/output (Pydantic), an explicit tool allow-list, and a run
function that can only reach tools through its ToolBox. Agents never call each other; only the orchestrator moves
data between them, as validated models."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from qa import TestPlan, run_plan
from qa.datagen import boundary_values
from qa.engine import load_run
from qa.investigate import Finding, investigate
from qa.models import RunResult
from qa.report import regression_report, write_reports

from . import llm


class PermissionDenied(Exception):
    pass


class ToolBox:
    """The only door from an agent to the outside world. Calls outside the allow-list are refused and logged."""
    def __init__(self, allowed: list[str], impl: dict[str, Callable], log: Callable[[str, str], None]):
        self._allowed, self._impl, self._log = set(allowed), impl, log

    def __call__(self, name: str, *a, **kw):
        if name not in self._allowed or name not in self._impl:
            self._log("warn", f"tool denied: {name}")
            raise PermissionDenied(f"tool {name!r} is not permitted for this agent")
        self._log("info", f"tool: {name}")
        return self._impl[name](*a, **kw)


class AgentSpec(BaseModel):
    model_config = {"arbitrary_types_allowed": True}
    name: str
    role: str
    responsibilities: list[str]
    allowed_tools: list[str]
    input_model: type[BaseModel] | None = None
    output_model: type[BaseModel] | None = None
    run: Callable[[Any, ToolBox], BaseModel] | None = None   # None = served by the live Claude chat (see `handled_by`)
    handled_by: str = ""


# ------------------------------------------------------------------ QA contracts
class FieldSpec(BaseModel):
    name: str
    type: Literal["string", "integer", "number", "email", "enum"] = "string"
    min: float | None = None
    max: float | None = None
    required: bool = False
    values: list[Any] = Field(default_factory=list)


class Endpoint(BaseModel):
    method: Literal["POST", "PUT", "PATCH", "GET"] = "POST"
    url: str
    valid_status: int = 200
    invalid_status: int = 400
    sample: dict[str, Any] = Field(default_factory=dict)    # a known-valid body to vary one field at a time


class PlannerIn(BaseModel):
    name: str
    requirement: str
    requirement_id: str = ""
    base_url: str = ""
    endpoint: Endpoint | None = None
    fields: list[FieldSpec] = Field(default_factory=list)


class PlannerOut(BaseModel):
    plan: TestPlan
    traceability: dict[str, list[str]]       # requirement -> case ids
    generated_by: str                        # "deterministic" or "deterministic+<model>"
    notes: list[str] = Field(default_factory=list)


class ExecutorIn(BaseModel):
    plan: TestPlan
    out_dir: str
    mutations_approved: bool = False


class ExecutorOut(BaseModel):
    out_dir: str
    status: str
    counts: dict[str, int]


class InvestigatorIn(BaseModel):
    plan: TestPlan
    out_dir: str
    attempts: int = 2


class InvestigatorOut(BaseModel):
    findings: list[Finding]
    summary: str = ""


class ReporterIn(BaseModel):
    plan: TestPlan
    out_dir: str
    findings: list[Finding] = Field(default_factory=list)


class ReporterOut(BaseModel):
    report_path: str
    bug_drafts_path: str
    headline: str


class _LLMScenarios(BaseModel):
    cases: list[dict]


# ------------------------------------------------------------------ QA agents
def planner(inp: PlannerIn, tools: ToolBox) -> PlannerOut:
    cases, notes = [], []
    rid = inp.requirement_id or "REQ"
    ep = inp.endpoint
    if ep:
        for f in inp.fields:
            spec = {"type": f.type, "required": f.required, "values": f.values}
            if f.min is not None: spec["min"] = int(f.min) if f.type != "number" else f.min
            if f.max is not None: spec["max"] = int(f.max) if f.type != "number" else f.max
            for i, b in enumerate(boundary_values(spec)):
                body = {**ep.sample, f.name: b["value"]}
                want = ep.valid_status if b["valid"] else ep.invalid_status
                kind = "negative" if not b["valid"] else "boundary"
                step = {"action": "request", "method": ep.method, "url": ep.url, "json": body, "note": b["why"],
                        "expect": [{"type": "status", "value": want}]}
                cases.append({"id": f"{rid}-{f.name}-{i + 1}", "title": f"{f.name}: {b['why']} -> expect {want}",
                              "requirement": rid, "kind": kind, "tags": ["generated", "boundary"], "steps": [step]})
    mode = "deterministic"
    p = _try_provider(tools)
    if p:
        try:
            out = llm.complete_json(p, _LLMScenarios,
                "You are a senior QA engineer. Reply with JSON {\"cases\": [...]} where each case has id, title, requirement, kind "
                "(positive|negative|boundary|regression) and steps. Steps use action 'request' (method,url,json,expect=[{type:'status',value:N}]) "
                "or UI actions goto/click/fill/expect_text/expect_visible with selector/value. Every request step MUST have expect assertions.",
                f"Requirement {rid}: {inp.requirement}\nBase URL: {inp.base_url}\nCover happy path, negative paths and edge cases not already covered by "
                f"generated boundary cases ({len(cases)} exist). Max 8 cases.")
            ok = 0
            for c in out.cases[:8]:
                try:
                    c.setdefault("requirement", rid)
                    c["id"] = f"{rid}-ai-{ok + 1}"
                    c.setdefault("tags", []).append("ai-generated")
                    TestPlan.model_validate({"name": "x", "cases": [c]})   # validate before accepting
                    cases.append(c); ok += 1
                except ValueError as e:
                    notes.append(f"discarded one AI case: {str(e).splitlines()[0][:100]}")
            mode = f"deterministic+{p.name}"
        except llm.LLMUnavailable as e:
            notes.append(f"model unavailable, deterministic cases only ({e})")
    else:
        notes.append("no model available: generated boundary/negative cases only; functional scenarios need a model or hand-written cases")
    if not cases:
        raise ValueError("nothing to generate: give an endpoint with fields, or make a model available")
    plan = TestPlan.model_validate({"name": inp.name, "base_url": inp.base_url, "cases": cases})
    trace: dict[str, list[str]] = {}
    for c in plan.cases:
        trace.setdefault(c.requirement or rid, []).append(c.id)
    return PlannerOut(plan=plan, traceability=trace, generated_by=mode, notes=notes)


def executor(inp: ExecutorIn, tools: ToolBox) -> ExecutorOut:
    plan = inp.plan.model_copy(update={"allow_mutations": inp.mutations_approved})
    run = tools("qa.run", plan, inp.out_dir)
    return ExecutorOut(out_dir=run.out_dir, status=run.status, counts=run.counts())


def investigator(inp: InvestigatorIn, tools: ToolBox) -> InvestigatorOut:
    run = tools("evidence.load", inp.out_dir)
    plan = inp.plan.model_copy(update={"allow_mutations": True})   # only reached after the executor's approval gate
    found = investigate(run, plan, rerun=lambda ids: tools("qa.run", plan, str(Path(inp.out_dir) / "_rerun"), ids), attempts=inp.attempts)
    summary = ""
    p = _try_provider(tools, "llm") if found else None
    if p:
        try:
            summary = p.complete("You are a QA investigator. In 3 short sentences summarise the likely common root cause. Do not invent facts.",
                                 "\n".join(f"{f.case_id}: {f.category}: {f.likely_cause}; {'; '.join(f.signals)}" for f in found))
        except llm.LLMUnavailable:
            summary = ""
    return InvestigatorOut(findings=found, summary=summary.strip())


def reporter(inp: ReporterIn, tools: ToolBox) -> ReporterOut:
    run = tools("evidence.load", inp.out_dir)
    paths = tools("evidence.write_reports", run, inp.findings, inp.plan)
    c = run.counts()
    return ReporterOut(report_path=paths["report"], bug_drafts_path=paths["bugs"],
                       headline=f"{run.plan_name}: {run.status.upper()} ({c['passed']}/{c['total']} passed, {c['failed']} failed, {c['error']} error)")


def _try_provider(tools: ToolBox, tool: str = "llm"):
    try:
        return tools(tool)
    except PermissionDenied:
        return None


# ------------------------------------------------------------------ registry
AGENTS: dict[str, AgentSpec] = {a.name: a for a in [
    AgentSpec(name="assistant", role="Personal assistant: conversation, daily help, file analysis, personal tasks.",
              responsibilities=["general conversation", "daily assistance", "file analysis", "personal task management",
                                "information retrieval", "context-aware recommendations"],
              allowed_tools=["llm", "memory.read", "files.read_approved"], handled_by="live Claude chat (jhacvis.py / webui.py) with memory_tools and policy.py"),
    AgentSpec(name="research", role="Research: web research, source evaluation, comparison, cited summaries.",
              responsibilities=["web research", "source evaluation", "information comparison", "technical research",
                                "research summaries", "citation collection"],
              allowed_tools=["web.search", "web.fetch", "llm"], handled_by="live Claude 'researcher' subagent (agents.py)"),
    AgentSpec(name="qa_planner", role="Turns requirements into test scenarios, boundary/negative data and traceability.",
              responsibilities=["requirement analysis", "test scenario generation", "regression planning", "boundary testing",
                                "negative testing", "test data preparation", "requirement-to-test traceability"],
              allowed_tools=["llm"], input_model=PlannerIn, output_model=PlannerOut, run=planner),
    AgentSpec(name="qa_executor", role="Runs plans deterministically (browser + API) and records evidence.",
              responsibilities=["browser automation", "API test execution", "test data management", "assertion validation",
                                "evidence collection", "test result recording"],
              allowed_tools=["qa.run"], input_model=ExecutorIn, output_model=ExecutorOut, run=executor),
    AgentSpec(name="qa_investigator", role="Explains failures from evidence and tries to reproduce them.",
              responsibilities=["failure investigation", "error analysis", "reproduction attempts", "console log analysis",
                                "network error analysis", "potential root-cause identification"],
              allowed_tools=["qa.run", "evidence.load", "llm"], input_model=InvestigatorIn, output_model=InvestigatorOut, run=investigator),
    AgentSpec(name="qa_reporter", role="Regression summaries, failure reports and bug-report drafts (never files them).",
              responsibilities=["regression summaries", "failure reports", "bug report drafts", "evidence references",
                                "test execution statistics", "recommended next steps"],
              allowed_tools=["evidence.load", "evidence.write_reports"], input_model=ReporterIn, output_model=ReporterOut, run=reporter),
]}
