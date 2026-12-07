"""Jhacvis QA engine: deterministic API + browser test execution with assertions and evidence.

Standalone: `python -m qa run plan.json` needs nothing from the rest of Jhacvis. No AI is involved in execution;
a model may WRITE a plan or READ results, but pass/fail is decided only by the assertions in the plan.
"""
from .models import Assertion, CaseResult, RunResult, Step, TestCase, TestPlan  # noqa: F401
from .engine import run_plan  # noqa: F401
