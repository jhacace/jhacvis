"""Deterministic boundary and negative test data from a field spec (no AI needed)."""
from __future__ import annotations

from typing import Any


def boundary_values(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """spec: {"type": "string"|"integer"|"number"|"email"|"enum", min/max (length for strings, value for numbers),
    "required": bool, "values": [...] for enum}.
    Returns [{"value": ..., "valid": bool, "why": str}] covering boundaries, empties and wrong types."""
    t = spec.get("type", "string")
    lo, hi = spec.get("min"), spec.get("max")
    out: list[dict[str, Any]] = []

    def add(v, valid, why):
        out.append({"value": v, "valid": valid, "why": why})

    if t == "string" or t == "email":
        if t == "email":
            for v, ok, w in (("a@b.co", True, "minimal valid email"), ("plainaddress", False, "no @"),
                             ("a@", False, "no domain"), ("@b.co", False, "no local part"), ("a b@c.co", False, "space")):
                add(v, ok, w)
        if lo is not None:
            add("x" * lo, lo >= 0, f"exactly min length {lo}")
            if lo > 0:
                add("x" * (lo - 1), False, f"min length - 1")
        if hi is not None:
            add("x" * hi, True, f"exactly max length {hi}")
            add("x" * (hi + 1), False, "max length + 1")
        add("", not spec.get("required", False) and (lo or 0) == 0, "empty string")
        add(None, not spec.get("required", False), "null")
        add("  ", False if spec.get("required") else True, "whitespace only")
        add("<script>alert(1)</script>", True, "markup must be stored/escaped, never executed")
        add("'; DROP TABLE x;--", True, "SQL metacharacters must be handled safely")
        add("名前🙂", True, "non-ASCII / emoji")
        add(12345, False, "wrong type (number)")
    elif t in ("integer", "number"):
        step = 1 if t == "integer" else 0.01
        if lo is not None:
            add(lo, True, "exactly min"); add(lo - step, False, "min - 1 step")
        if hi is not None:
            add(hi, True, "exactly max"); add(hi + step, False, "max + 1 step")
        add(0, (lo is None or lo <= 0) and (hi is None or hi >= 0), "zero")
        add(-1, lo is None or lo <= -1, "negative")
        add(None, not spec.get("required", False), "null")
        add("abc", False, "wrong type (text)")
        if t == "integer":
            add(1.5, False, "fractional value for an integer")
    elif t == "enum":
        for v in spec.get("values", []):
            add(v, True, "listed value")
        add("__not_in_list__", False, "value outside the enum")
        add(None, not spec.get("required", False), "null")
    else:
        raise ValueError(f"unknown field type {t!r}")
    return out
