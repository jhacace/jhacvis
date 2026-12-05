"""Permission policy shared by the interactive REPL and unattended jobs.

Tiers (by tool short-name, matched as a PREFIX of the snake/camel-case verb, not a substring):
  READ     - side-effect free; always allowed
  INTERNAL - Jhacvis' own memory tools (scoped to ./memory); always allowed
  DRAFT    - creates private, reversible artifacts (drafts, docs); asks interactively, denied unattended
  OUTWARD  - visible to other people or hard to undo (send, post, delete, share...); always asks, loudly
  UNKNOWN  - anything unclassified; asks interactively, denied unattended (fail closed)

Every decision is appended to logs/audit.jsonl.
"""
import json
import re
import time
from pathlib import Path

LOG = Path(__file__).parent / "logs" / "audit.jsonl"

READ_BUILTIN = {"Read", "Glob", "Grep", "WebSearch", "WebFetch", "ToolSearch", "TodoWrite",
                "Agent", "Task", "TaskOutput", "TaskGet", "TaskList"}
READ_VERBS = ("get", "list", "read", "search", "fetch", "lookup", "whoami", "find", "query",
              "describe", "grep", "resolve", "recall", "suggest")
DRAFT_VERBS = ("create_draft", "createdraft", "update_draft", "updatedraft", "create_canvas",
               "send_message_draft", "label", "unlabel", "mark", "apply", "copy", "upload", "download")
OUTWARD_WORDS = ("send", "post", "reply", "forward", "delete", "trash", "share", "schedule", "transition",
                 "edit", "update", "write", "create", "add", "remove", "publish", "authenticate",
                 "reaction", "comment", "request_access", "respond")
# Verbs that look read-ish by prefix but carry side effects.
READ_VETO = ("writeback", "write_back", "run_ai", "run_metric")

INTERNAL = {"remember", "recall", "forget", "memory_index"}


def short(tool_name: str) -> str:
    return tool_name.split("__")[-1]


def _snake(s: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", s).lower()


def classify(tool_name: str) -> str:
    s = short(tool_name)
    sl = re.sub(r"^slack_", "", _snake(s))  # Slack tools are namespaced slack_<verb>_...
    if tool_name.startswith("mcp__jhacvis__") and sl in INTERNAL:
        return "INTERNAL"
    if tool_name.startswith("mcp__media__"):
        if sl.startswith("get_"):
            return "READ"
        if sl.startswith("control_"):
            return "DRAFT"        # changes what is playing: asks once per session; denied in unattended jobs
        return "UNKNOWN"
    if tool_name.startswith("mcp__mac__"):
        if sl.startswith("get_"):
            return "READ"
        if sl.startswith("do_"):
            return "OUTWARD"      # controls the machine: always asks
        return "UNKNOWN"          # see_screen & anything new: asks, denied unattended
    if s in READ_BUILTIN:
        return "READ"
    if s in ("Bash", "Edit", "Write", "NotebookEdit"):
        return "OUTWARD"
    if any(v in sl for v in READ_VETO):
        return "OUTWARD"
    if sl.startswith(READ_VERBS):
        return "READ"
    if any(sl.startswith(_snake(v)) for v in DRAFT_VERBS):
        return "DRAFT"
    if any(w in sl for w in OUTWARD_WORDS):
        return "OUTWARD"
    return "UNKNOWN"


def audit(tool_name: str, tier: str, decision: str, tool_input: dict, who: str) -> None:
    try:
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps({
                "t": time.strftime("%Y-%m-%dT%H:%M:%S"), "who": who, "tool": tool_name,
                "tier": tier, "decision": decision, "input": str(tool_input)[:300],
            }) + "\n")
    except OSError:
        pass
