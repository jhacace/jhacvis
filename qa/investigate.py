"""Failure investigation: deterministic evidence analysis + reproduction attempts. No AI needed (a model may add prose)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel, Field

from .models import CaseResult, RunResult, TestPlan


class Finding(BaseModel):
    case_id: str
    title: str
    category: str                     # assertion | timeout | selector | server-error | client-error | network | console-error | environment | flaky
    likely_cause: str
    confidence: Literal["low", "medium", "high"] = "medium"
    evidence: list[str] = Field(default_factory=list)
    signals: list[str] = Field(default_factory=list)
    reproduced: bool | None = None    # None = not attempted
    reproduction: str = ""
    failed_step: int | None = None


def _classify(c: CaseResult) -> tuple[str, str, str, list[str]]:
    """-> (category, likely cause, confidence, signals) from the first non-passing step plus page signals."""
    bad = next((s for s in c.steps if s.status != "passed"), None)
    sig: list[str] = []
    if c.console_errors:
        sig.append(f"{len(c.console_errors)} console error(s): {c.console_errors[0][:120]}")
    srv = [n for n in c.network_failures if re.search(r"-> 5\d\d$", n)]
    cli = [n for n in c.network_failures if re.search(r"-> 4\d\d$", n)]
    dead = [n for n in c.network_failures if "FAILED" in n]
    if srv: sig.append(f"{len(srv)} request(s) returned 5xx: {srv[0][:140]}")
    if cli: sig.append(f"{len(cli)} request(s) returned 4xx: {cli[0][:140]}")
    if dead: sig.append(f"{len(dead)} request(s) failed to complete: {dead[0][:140]}")
    d = (bad.detail if bad else "") or ""
    if bad is None:
        return "assertion", "case marked failed but no failing step was recorded", "low", sig
    if bad.status == "error" or re.search(r"ConnectError|ConnectTimeout|Connection refused|Name or service|nodename", d):
        return "environment", "the target could not be reached (service down, wrong URL or network)", "high", sig
    if bad.action == "request":
        m = re.search(r"got (\d{3})", d)
        code = int(m.group(1)) if m else (bad.response or {}).get("status", 0)
        if code >= 500:
            return "server-error", f"the server failed with HTTP {code}: likely a backend defect, check server logs for this request", "high", sig
        if code in (401, 403):
            return "client-error", f"HTTP {code}: credentials/permissions in the test or a regression in authorization", "medium", sig
        if code == 404:
            return "client-error", "HTTP 404: wrong path/id in the test, or the endpoint was removed or renamed", "medium", sig
        if "took" in d and "limit" in d:
            return "assertion", "performance threshold exceeded: slow response, may be load or a regression", "medium", sig
        return "assertion", f"response differs from expectation: {d[:160]}", "medium", sig
    if "Timeout" in d or "timeout" in d:
        if srv or dead:
            return "network", "UI waited for something that never came; a backing request failed", "high", sig
        if "waiting for" in d or "selector" in d.lower():
            return "selector", "element never appeared: selector changed, feature missing or page did not finish loading", "medium", sig
        return "timeout", "step timed out: slow page or missing element", "medium", sig
    if "host not allowed" in d:
        return "environment", "navigation was blocked by the plan's allowed hosts", "high", sig
    if bad.action.startswith("expect_"):
        why = "UI shows different content than expected"
        if srv or dead: why += "; failing network requests probably explain it"
        elif c.console_errors: why += "; a JavaScript error on the page may explain it"
        return "assertion", why, "medium", sig
    return "assertion", d[:160] or "step failed", "low", sig


def investigate(run: RunResult, plan: TestPlan | None = None, rerun: Callable[[list[str]], RunResult] | None = None,
                attempts: int = 2) -> list[Finding]:
    """Findings for every failed/error case. With `rerun` (a function that re-executes the given case ids), each
    failure is re-tried `attempts` times: always failing = reproduced, sometimes = flaky."""
    out: list[Finding] = []
    for c in run.cases:
        if c.status in ("passed", "skipped"):
            continue
        cat, cause, conf, sig = _classify(c)
        bad = next((s for s in c.steps if s.status != "passed"), None)
        f = Finding(case_id=c.id, title=c.title, category=cat, likely_cause=cause, confidence=conf,
                    evidence=c.evidence, signals=sig, failed_step=bad.index if bad else None)
        if rerun and cat != "environment":
            wins = 0
            for _ in range(attempts):
                again = rerun([c.id])
                r = next((x for x in again.cases if x.id == c.id), None)
                wins += 1 if r and r.status == "passed" else 0
            if wins == 0:
                f.reproduced, f.reproduction = True, f"failed {attempts}/{attempts} reruns: deterministic"
            elif wins == attempts:
                f.reproduced, f.reproduction, f.category = False, f"passed {attempts}/{attempts} reruns: could not reproduce", "flaky"
            else:
                f.reproduced, f.reproduction, f.category = True, f"passed {wins}/{attempts} reruns: intermittent", "flaky"
        out.append(f)
    return out
