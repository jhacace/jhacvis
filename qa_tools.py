"""QA mode tools for the Claude chat (mcp__qa__*). Claude can queue and inspect QA work; it can NEVER approve it:
approvals exist only as human-only HTTP endpoints / CLI, so a model cannot approve its own state-changing test run."""
from __future__ import annotations

import json

from claude_agent_sdk import create_sdk_mcp_server, tool

_orch = None


def orch():
    global _orch
    if _orch is None:
        from orch.orchestrator import Orchestrator
        _orch = Orchestrator()
    return _orch


def _ok(t): return {"content": [{"type": "text", "text": t}]}
def _err(t): return {"content": [{"type": "text", "text": f"error: {t}"}], "is_error": True}


def _brief(t: dict) -> str:
    return f"{t['id']} [{t['status']}] p{t['priority']} {t['workflow']}: {t['title']}" + (f" ({t['error']})" if t.get("error") else "")


@tool("get_qa_tasks", "List recent QA tasks with their status (queued, running, awaiting_approval, succeeded, failed...).", {})
async def get_qa_tasks(args: dict) -> dict:
    return _ok("\n".join(_brief(t) for t in orch().store.list(limit=15)) or "no QA tasks yet")


@tool("get_qa_task", "Details of one QA task: steps, recent events, result paths. Show reports with show_preview.", {"id": str})
async def get_qa_task(args: dict) -> dict:
    d = orch().detail(str(args.get("id", "")))
    if not d:
        return _err("no such task")
    return _ok(json.dumps({k: d[k] for k in ("id", "status", "workflow", "error", "result")} |
                          {"steps": [(s["name"], s["status"]) for s in d["steps"]],
                           "events": [e["msg"] for e in d["events"][-10:]],
                           "needs_approval": d["approval"]["question"] if d["approval"] else None}, default=str))


@tool("get_qa_route", "Classify a request: is it personal-assistant (mode A) or QA (mode B), and which QA workflow fits.", {"text": str})
async def get_qa_route(args: dict) -> dict:
    from orch.orchestrator import classify
    i = classify(str(args.get("text", "")))
    return _ok(f"mode {i.mode}, workflow {i.workflow}, because: {i.why}")


@tool("start_qa_run",
      "Queue a deterministic QA run. plan_json is a TestPlan (name, base_url, cases[steps with expect assertions]). "
      "State-changing requests pause for the user's approval; you cannot approve. Returns the task id.",
      {"plan_json": str, "priority": int})
async def start_qa_run(args: dict) -> dict:
    try:
        plan = json.loads(args.get("plan_json", ""))
        from qa import TestPlan
        TestPlan.model_validate(plan)
        tid = orch().submit("qa_run", {"plan": plan}, int(args.get("priority", 5) or 5), plan.get("name"))
        return _ok(f"queued task {tid}")
    except Exception as e:
        return _err(f"{type(e).__name__}: {str(e)[:300]}")


@tool("cancel_qa_task", "Cancel a queued, running or waiting QA task by id.", {"id": str})
async def cancel_qa_task(args: dict) -> dict:
    return _ok("cancelled" if orch().cancel(str(args.get("id", ""))) else "nothing to cancel")


server = create_sdk_mcp_server(name="qa", version="1.0.0",
                               tools=[get_qa_tasks, get_qa_task, get_qa_route, start_qa_run, cancel_qa_task])
