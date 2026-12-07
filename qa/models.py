"""Data contracts for plans and results (Pydantic). Used by the engine, the agents and the CLI."""
from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, model_validator

API_ACTIONS = {"request"}
UI_ACTIONS = {"goto", "click", "fill", "press", "select", "wait_visible", "expect_visible", "expect_hidden",
              "expect_text", "expect_url", "expect_count", "screenshot"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class Assertion(BaseModel):
    """One check on an API response. type: status | json_path | body_contains | body_not_contains | header | max_ms."""
    type: Literal["status", "json_path", "body_contains", "body_not_contains", "header", "max_ms"]
    target: str | None = None            # json path ("data.items[0].id") or header name
    equals: Any = None                   # exact value
    contains: str | None = None
    exists: bool | None = None           # json_path only: must (not) be present
    value: Any = None                    # status code, ms limit, or substring, depending on type


class Step(BaseModel):
    action: str
    # API
    method: str = "GET"
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    json_body: Any = Field(default=None, alias="json")
    expect: list[Assertion] = Field(default_factory=list)
    save: dict[str, str] = Field(default_factory=dict)   # variable name -> json path in the response
    # UI
    selector: str | None = None
    value: str | None = None
    count: int | None = None
    timeout_ms: int = 10_000
    note: str = ""

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _check(self):
        if self.action not in API_ACTIONS | UI_ACTIONS:
            raise ValueError(f"unknown action {self.action!r}")
        if self.action == "request" and not self.url:
            raise ValueError("request needs a url")
        if self.action == "request" and not self.expect:
            raise ValueError("a request step must assert something (add expect)")
        if self.action == "goto" and not self.url:
            raise ValueError("goto needs a url")
        if self.action in {"click", "fill", "select", "wait_visible", "expect_visible", "expect_hidden",
                           "expect_text", "expect_count"} and not self.selector:
            raise ValueError(f"{self.action} needs a selector")
        if self.action in {"fill", "select", "press", "expect_text", "expect_url"} and self.value is None:
            raise ValueError(f"{self.action} needs a value")
        if self.action == "expect_count" and self.count is None:
            raise ValueError("expect_count needs count")
        return self

    @property
    def is_ui(self) -> bool:
        return self.action in UI_ACTIONS

    @property
    def mutating(self) -> bool:
        return self.action == "request" and self.method.upper() not in SAFE_METHODS


class TestCase(BaseModel):
    __test__ = False  # not a pytest class
    id: str
    title: str
    requirement: str = ""                # requirement / ticket key this case traces to
    tags: list[str] = Field(default_factory=list)
    kind: Literal["positive", "negative", "boundary", "regression"] = "positive"
    steps: list[Step]

    @model_validator(mode="after")
    def _nonempty(self):
        if not self.steps:
            raise ValueError("a case needs at least one step")
        return self


class TestPlan(BaseModel):
    __test__ = False
    name: str
    base_url: str = ""
    variables: dict[str, str] = Field(default_factory=dict)
    allowed_hosts: list[str] = Field(default_factory=list)   # empty = only base_url's host (+ localhost)
    allow_mutations: bool = False        # POST/PUT/PATCH/DELETE need this AND a human approval upstream
    headless: bool = True
    cases: list[TestCase]

    @model_validator(mode="after")
    def _unique(self):
        ids = [c.id for c in self.cases]
        if len(ids) != len(set(ids)):
            raise ValueError("case ids must be unique")
        return self

    @property
    def needs_mutation_approval(self) -> bool:
        return any(s.mutating for c in self.cases for s in c.steps)


class StepResult(BaseModel):
    index: int
    action: str
    status: Literal["passed", "failed", "error"]
    detail: str = ""
    ms: int = 0
    evidence: list[str] = Field(default_factory=list)     # paths relative to the run dir
    request: dict[str, Any] | None = None
    response: dict[str, Any] | None = None


class CaseResult(BaseModel):
    id: str
    title: str
    requirement: str = ""
    kind: str = "positive"
    status: Literal["passed", "failed", "error", "skipped"]
    steps: list[StepResult] = Field(default_factory=list)
    console_errors: list[str] = Field(default_factory=list)
    network_failures: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    ms: int = 0


class RunResult(BaseModel):
    run_id: str
    plan_name: str
    started: str
    finished: str | None = None
    status: Literal["running", "passed", "failed", "cancelled", "error"] = "running"
    cases: list[CaseResult] = Field(default_factory=list)
    out_dir: str = ""
    note: str = ""

    def counts(self) -> dict[str, int]:
        c = {"passed": 0, "failed": 0, "error": 0, "skipped": 0}
        for r in self.cases:
            c[r.status] += 1
        c["total"] = len(self.cases)
        return c
