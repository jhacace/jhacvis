"""Deterministic plan runner with evidence, resumable checkpoints and cooperative cancellation."""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin, urlparse

import httpx

from .api_runner import run_api_step
from .models import CaseResult, RunResult, StepResult, TestCase, TestPlan

LOCAL = {"localhost", "127.0.0.1", "::1"}
_VAR = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")


class MutationNotApproved(Exception):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s)[:60] or "x"


def _sub(v, vars: dict):
    if isinstance(v, str):
        return _VAR.sub(lambda m: str(vars.get(m.group(1), m.group(0))), v)
    if isinstance(v, dict):
        return {k: _sub(x, vars) for k, x in v.items()}
    if isinstance(v, list):
        return [_sub(x, vars) for x in v]
    return v


def allowed_hosts(plan: TestPlan) -> set[str]:
    hosts = {h.lower() for h in plan.allowed_hosts} | LOCAL
    if plan.base_url:
        hosts.add((urlparse(plan.base_url).hostname or "").lower())
    return hosts


def _save(run: RunResult, path: Path) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(run.model_dump_json(indent=1))
    tmp.replace(path)


def load_run(out_dir: Path) -> RunResult | None:
    f = Path(out_dir) / "run.json"
    return RunResult.model_validate_json(f.read_text()) if f.exists() else None


def run_plan(plan: TestPlan, out_dir: str | Path, *, resume: bool = False, only: list[str] | None = None,
             should_cancel: Callable[[], bool] = lambda: False,
             on_progress: Callable[[str, CaseResult], None] | None = None) -> RunResult:
    """Run every case in order. resume=True skips cases already finished in out_dir/run.json."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if plan.needs_mutation_approval and not plan.allow_mutations:
        raise MutationNotApproved("plan has POST/PUT/PATCH/DELETE steps but allow_mutations is false")

    run = (load_run(out) if resume else None) or RunResult(
        run_id=uuid.uuid4().hex[:10], plan_name=plan.name, started=_now(), out_dir=str(out))
    run.status, run.finished = "running", None
    done = {c.id for c in run.cases}
    hosts = allowed_hosts(plan)
    host_ok = lambda u: (urlparse(u).hostname or "").lower() in hosts or urlparse(u).scheme in ("data", "about", "blob")
    vars = dict(plan.variables)
    browser = None
    client = httpx.Client(follow_redirects=True)
    try:
        for case in plan.cases:
            if only and case.id not in only:
                continue
            if case.id in done:
                continue
            if should_cancel():
                run.status, run.note = "cancelled", "cancelled between cases"
                break
            if any(s.is_ui for s in case.steps) and browser is None:
                from .browser_runner import Browser, BrowserUnavailable
                try:
                    browser = Browser(plan.headless, host_ok)
                except BrowserUnavailable as e:
                    res = CaseResult(id=case.id, title=case.title, requirement=case.requirement, kind=case.kind, status="error",
                                     steps=[StepResult(index=0, action="browser", status="error", detail=str(e))])
                    run.cases.append(res); _save(run, out / "run.json")
                    continue
            res = _run_case(case, plan, vars, hosts, host_ok, client, browser, out)
            run.cases.append(res)
            _save(run, out / "run.json")  # checkpoint: an interrupted run resumes after this case
            if on_progress:
                on_progress(case.id, res)
        else:
            c = run.counts()
            run.status = "passed" if c["failed"] == 0 and c["error"] == 0 else "failed"
    finally:
        if browser:
            browser.close()
        client.close()
        run.finished = _now()
        _save(run, out / "run.json")
    return run


def _run_case(case: TestCase, plan: TestPlan, vars: dict, hosts: set[str], host_ok, client, browser, out: Path) -> CaseResult:
    t0 = time.perf_counter()
    cdir = out / "evidence" / _slug(case.id)
    results: list[StepResult] = []
    status = "passed"
    ui = any(s.is_ui for s in case.steps)
    if ui:
        browser.open_case()
    for i, step in enumerate(case.steps):
        url = _sub(step.url, vars) if step.url else None
        if url and plan.base_url and not urlparse(url).scheme:
            url = urljoin(plan.base_url.rstrip("/") + "/", url.lstrip("/"))
        if step.action == "request":
            if (urlparse(url).hostname or "").lower() not in hosts:
                results.append(StepResult(index=i, action=step.action, status="failed", detail=f"host not allowed by plan: {url}"))
                status = "failed"; break
            r = run_api_step(step, url, _sub(step.headers, vars), _sub(step.json_body, vars), client)
            vars.update(r["saved"])
            sr = StepResult(index=i, action=step.action, status="passed" if r["ok"] else ("error" if r["error"] else "failed"),
                            detail=r["detail"], ms=r["ms"], request=r["request"], response=r["response"])
            if not r["ok"]:  # keep the full exchange as evidence
                ev = cdir / f"step{i}_response.json"
                ev.parent.mkdir(parents=True, exist_ok=True)
                ev.write_text(json.dumps({"request": r["request"], "response": r["response"]}, indent=1))
                sr.evidence.append(str(ev.relative_to(out)))
        else:
            shot = cdir / f"step{i}_{step.action}.png"
            r = browser.run(step, url, _sub(step.value, vars) if step.value is not None else None, shot)
            sr = StepResult(index=i, action=step.action, status="passed" if r["ok"] else "failed", detail=r["detail"], ms=r["ms"],
                            evidence=[str(Path(e).relative_to(out)) for e in r["evidence"]])
            if not r["ok"] and browser.screenshot(cdir / f"step{i}_FAILED.png"):
                sr.evidence.append(str((cdir / f"step{i}_FAILED.png").relative_to(out)))
        results.append(sr)
        if sr.status != "passed":
            status = sr.status
            break  # later steps depend on this one
    cr = CaseResult(id=case.id, title=case.title, requirement=case.requirement, kind=case.kind, status=status, steps=results)
    if ui:
        trace = cdir / "trace.zip"
        browser.close_case(trace)
        cr.console_errors, cr.network_failures = browser.console[:50], browser.netfail[:50]
        if trace.exists():
            cr.evidence.append(str(trace.relative_to(out)))
    cr.evidence += [e for s in results for e in s.evidence]
    cr.ms = int((time.perf_counter() - t0) * 1000)
    return cr
