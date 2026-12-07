"""API step execution with HTTPX. Pure assertions; no AI."""
from __future__ import annotations

import re
import time
from typing import Any

import httpx

from .models import Assertion, Step

_PATH = re.compile(r"[^.\[\]]+|\[\d+\]")
MISSING = object()
BODY_LIMIT = 4000
SECRET_HEADERS = {"set-cookie", "authorization", "proxy-authorization", "x-api-key"}


def json_path(data: Any, path: str) -> Any:
    """'a.b[0].c' -> value, or MISSING."""
    cur = data
    for tok in _PATH.findall(path):
        if tok.startswith("["):
            i = int(tok[1:-1])
            if not isinstance(cur, list) or i >= len(cur):
                return MISSING
            cur = cur[i]
        else:
            if not isinstance(cur, dict) or tok not in cur:
                return MISSING
            cur = cur[tok]
    return cur


def check(a: Assertion, resp: httpx.Response, ms: int, body: Any) -> str | None:
    """Return None if the assertion holds, else a one-line reason."""
    t = a.type
    if t == "status":
        want = a.value
        ok = resp.status_code in want if isinstance(want, list) else resp.status_code == int(want)
        return None if ok else f"expected status {want}, got {resp.status_code}"
    if t == "max_ms":
        return None if ms <= int(a.value) else f"took {ms} ms, limit {a.value} ms"
    if t == "body_contains":
        return None if str(a.value) in resp.text else f"body does not contain {a.value!r}"
    if t == "body_not_contains":
        return None if str(a.value) not in resp.text else f"body unexpectedly contains {a.value!r}"
    if t == "header":
        got = resp.headers.get(a.target or "")
        if a.exists is False:
            return None if got is None else f"header {a.target} present ({got!r})"
        if got is None:
            return f"header {a.target} missing"
        if a.equals is not None and got != str(a.equals):
            return f"header {a.target}: expected {a.equals!r}, got {got!r}"
        if a.contains is not None and a.contains not in got:
            return f"header {a.target}={got!r} lacks {a.contains!r}"
        return None
    if t == "json_path":
        if body is MISSING:
            return "response is not JSON"
        got = json_path(body, a.target or "")
        if a.exists is False:
            return None if got is MISSING else f"{a.target} exists ({got!r})"
        if got is MISSING:
            return f"{a.target} not found in response"
        if a.equals is not None and got != a.equals:
            return f"{a.target}: expected {a.equals!r}, got {got!r}"
        if a.contains is not None and a.contains not in str(got):
            return f"{a.target}={got!r} lacks {a.contains!r}"
        return None
    return f"unknown assertion {t}"


def run_api_step(step: Step, url: str, headers: dict, json_body: Any, client: httpx.Client) -> dict:
    """Execute one request. Returns {ok, detail, ms, request, response, saved}. Never raises on HTTP errors."""
    t0 = time.perf_counter()
    req = {"method": step.method.upper(), "url": url}
    try:
        resp = client.request(step.method.upper(), url, headers=headers, json=json_body, timeout=step.timeout_ms / 1000)
    except httpx.HTTPError as e:
        return {"ok": False, "error": True, "detail": f"{type(e).__name__}: {e}", "ms": int((time.perf_counter() - t0) * 1000),
                "request": req, "response": None, "saved": {}}
    ms = int((time.perf_counter() - t0) * 1000)
    try:
        body = resp.json()
    except ValueError:
        body = MISSING
    problems = [p for a in step.expect if (p := check(a, resp, ms, body))]
    saved = {}
    if body is not MISSING:
        for name, path in step.save.items():
            v = json_path(body, path)
            if v is not MISSING:
                saved[name] = str(v)
    return {"ok": not problems, "error": False, "detail": "; ".join(problems) or f"{resp.status_code} in {ms} ms",
            "ms": ms, "request": req,
            "response": {"status": resp.status_code, "headers": {k: ("<redacted>" if k.lower() in SECRET_HEADERS else v) for k, v in list(resp.headers.items())[:20]}, "body": resp.text[:BODY_LIMIT]},
            "saved": saved}
