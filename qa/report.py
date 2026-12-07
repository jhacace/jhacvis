"""Regression report and bug-report drafts from a RunResult (+ findings). Drafts only: nothing is filed anywhere."""
from __future__ import annotations

from pathlib import Path

from .investigate import Finding
from .models import CaseResult, RunResult, TestPlan

SEV = {"server-error": "High", "network": "High", "console-error": "Medium", "assertion": "Medium", "selector": "Medium",
       "client-error": "Medium", "timeout": "Medium", "flaky": "Low", "environment": "n/a (environment)"}


def _steps_text(plan: TestPlan | None, c: CaseResult) -> list[str]:
    case = next((x for x in plan.cases if x.id == c.id), None) if plan else None
    lines = []
    for s in (case.steps if case else []):
        what = f"{s.method} {s.url}" if s.action == "request" else f"{s.action} {s.selector or s.url or ''} {s.value or ''}".strip()
        lines.append(what + (f"  ({s.note})" if s.note else ""))
        res = next((r for r in c.steps if r.index == len(lines) - 1), None)
        if res and res.status != "passed":
            break
    return lines or [f"{r.action}: {r.detail}" for r in c.steps]


def regression_report(run: RunResult, findings: list[Finding] | None = None, plan: TestPlan | None = None) -> str:
    cnt = run.counts()
    rate = f"{100 * cnt['passed'] / cnt['total']:.0f}%" if cnt["total"] else "n/a"
    dur = sum(c.ms for c in run.cases) / 1000
    fmap = {f.case_id: f for f in (findings or [])}
    L = [f"# Regression report: {run.plan_name}", "",
         f"- Run `{run.run_id}` | {run.started} -> {run.finished or 'running'} | status **{run.status.upper()}**",
         f"- Cases: {cnt['total']} | passed {cnt['passed']} | failed {cnt['failed']} | error {cnt['error']} | pass rate {rate} | {dur:.1f}s",
         f"- Evidence folder: `{run.out_dir}`", ""]
    if run.note:
        L += [f"> {run.note}", ""]
    L += ["## Results", "", "| Case | Requirement | Kind | Result | Time |", "|---|---|---|---|---|"]
    for c in run.cases:
        L.append(f"| {c.id}: {c.title} | {c.requirement or '-'} | {c.kind} | {c.status.upper()} | {c.ms} ms |")
    bad = [c for c in run.cases if c.status in ("failed", "error")]
    if bad:
        L += ["", "## Failures", ""]
        for c in bad:
            f = fmap.get(c.id)
            first = next((s for s in c.steps if s.status != "passed"), None)
            L += [f"### {c.id}: {c.title}", f"- Failed at step {first.index + 1 if first else '?'}: {first.detail if first else ''}"]
            if f:
                L += [f"- Category: {f.category} (confidence {f.confidence}): {f.likely_cause}"]
                if f.reproduction: L.append(f"- Reproduction: {f.reproduction}")
                L += [f"- Signal: {s}" for s in f.signals]
            L += [f"- Evidence: `{e}`" for e in c.evidence] + [""]
    # traceability
    reqs: dict[str, list[CaseResult]] = {}
    for c in run.cases:
        reqs.setdefault(c.requirement or "(untraced)", []).append(c)
    if len(reqs) > 1 or "(untraced)" not in reqs:
        L += ["## Requirement coverage", "", "| Requirement | Cases | Passed | Status |", "|---|---|---|---|"]
        for r, cs in reqs.items():
            p = sum(1 for c in cs if c.status == "passed")
            L.append(f"| {r} | {len(cs)} | {p} | {'OK' if p == len(cs) else 'AT RISK'} |")
        L.append("")
    L += ["## Recommended next steps", ""]
    if not bad:
        L.append("- All cases passed. Safe to proceed; consider adding boundary and negative cases for untested requirements.")
    else:
        cats = {f.category for f in (findings or [])}
        if "environment" in cats: L.append("- Fix environment/connectivity first; those failures say nothing about the product.")
        if "server-error" in cats: L.append("- Investigate 5xx failures with backend logs: likely real defects, file as bugs.")
        if "flaky" in cats: L.append("- Quarantine or stabilise flaky cases (waits, test data) before trusting the suite.")
        L.append("- Review the bug drafts below; confirm each is a product defect before filing.")
    return "\n".join(L) + "\n"


def bug_drafts(run: RunResult, findings: list[Finding], plan: TestPlan | None = None) -> str:
    out = []
    byid = {c.id: c for c in run.cases}
    for f in findings:
        if f.category == "environment":
            continue
        c = byid[f.case_id]
        first = next((s for s in c.steps if s.status != "passed"), None)
        out += [f"## [DRAFT] {c.title}: {first.detail[:90] if first else f.likely_cause[:90]}", "",
                f"**Severity (suggested):** {SEV.get(f.category, 'Medium')}   **Requirement:** {c.requirement or '-'}   **Run:** {run.run_id}", "",
                "**Steps to reproduce**"] + [f"{i}. {t}" for i, t in enumerate(_steps_text(plan, c), 1)]
        out += ["", f"**Actual:** {first.detail if first else 'see evidence'}",
                f"**Likely cause:** {f.likely_cause} ({f.confidence} confidence)",
                f"**Reproducibility:** {f.reproduction or 'not re-run'}"]
        if f.signals: out += ["**Signals:**"] + [f"- {s}" for s in f.signals]
        out += ["**Evidence:**"] + ([f"- `{run.out_dir}/{e}`" for e in c.evidence] or ["- none captured"]) + ["", "---", ""]
    return "\n".join(out) if out else "No product-defect candidates.\n"


def write_reports(run: RunResult, findings: list[Finding], plan: TestPlan | None = None) -> dict[str, str]:
    d = Path(run.out_dir)
    (d / "report.md").write_text(regression_report(run, findings, plan))
    (d / "bug_drafts.md").write_text(bug_drafts(run, findings, plan))
    (d / "findings.json").write_text("[" + ",".join(f.model_dump_json() for f in findings) + "]")
    return {"report": str(d / "report.md"), "bugs": str(d / "bug_drafts.md"), "findings": str(d / "findings.json")}
