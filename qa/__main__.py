"""CLI:  python -m qa run plan.json [--out DIR] [--resume] [--allow-mutations] [--rerun N]
        python -m qa validate plan.json     |  python -m qa boundary '{"type":"integer","min":1,"max":10}'"""
import argparse
import json
import sys
from pathlib import Path

from .datagen import boundary_values
from .engine import MutationNotApproved, run_plan
from .investigate import investigate
from .models import TestPlan
from .report import write_reports


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="qa")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("plan"); r.add_argument("--out"); r.add_argument("--resume", action="store_true")
    r.add_argument("--allow-mutations", action="store_true", help="you approve POST/PUT/PATCH/DELETE steps in this plan")
    r.add_argument("--rerun", type=int, default=0, help="re-run each failure N times to check reproducibility")
    r.add_argument("--only", nargs="*")
    v = sub.add_parser("validate"); v.add_argument("plan")
    b = sub.add_parser("boundary"); b.add_argument("spec")
    a = ap.parse_args(argv)
    if a.cmd == "boundary":
        print(json.dumps(boundary_values(json.loads(a.spec)), indent=1)); return 0
    plan = TestPlan.model_validate_json(Path(a.plan).read_text())
    if a.cmd == "validate":
        print(f"ok: {len(plan.cases)} cases"); return 0
    if a.allow_mutations:
        plan.allow_mutations = True
    out = Path(a.out or Path("qa_runs") / (plan.name.replace(" ", "_")))
    try:
        run = run_plan(plan, out, resume=a.resume, only=a.only,
                       on_progress=lambda i, c: print(f"  {c.status.upper():7} {i}: {c.title}"))
    except MutationNotApproved as e:
        print(f"refused: {e}. Re-run with --allow-mutations if you approve.", file=sys.stderr); return 3
    rerun = (lambda ids: run_plan(plan, Path(out) / "_rerun", only=ids)) if a.rerun else None
    f = investigate(run, plan, rerun, a.rerun or 2)
    paths = write_reports(run, f, plan)
    print(f"{run.status.upper()}  {run.counts()}\nreport: {paths['report']}")
    return 0 if run.status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
