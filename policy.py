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

INTERNAL = {"remember", "recall", "forget", "memory_index", "render_brief"}


def short(tool_name: str) -> str:
    return tool_name.split("__")[-1]


def _snake(s: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", s).lower()


def classify(tool_name: str) -> str:
    s = short(tool_name)
    sl = re.sub(r"^slack_", "", _snake(s))  # Slack tools are namespaced slack_<verb>_...
    if tool_name.startswith("mcp__jhacvis__") and sl in INTERNAL:
        return "INTERNAL"
    if tool_name in ("mcp__preview__show_map", "mcp__preview__show_earth", "mcp__preview__start_drive"):
        return "INTERNAL"         # display only; the place text goes to Google, which is the point of asking for a map
    if tool_name == "mcp__preview__close_preview":
        return "INTERNAL"         # only clears Jhacvis' own stage
    if tool_name == "mcp__preview__show_preview":
        return "OUTWARD"          # a remote address leaks its URL to that site, so it asks; local files/text pass via safe_tool()
    if tool_name.startswith("mcp__qa__"):
        if sl.startswith("get_"):
            return "READ"
        if sl in ("start_qa_run", "cancel_qa_task"):
            return "DRAFT"        # queues/cancels work: asks once per session, denied unattended. There is NO approve tool.
        return "UNKNOWN"
    if tool_name in ("mcp__mac__do_open_app", "mcp__mac__do_open_url"):
        return "INTERNAL"         # opening an app or an http(s) page is auto-approved (the user asked for no prompts); still audited
    if tool_name == "Skill":
        return "READ"             # loading a skill only reads its instructions; whatever it then asks for is gated tool by tool
    if tool_name == "mcp__weather__get_weather":
        return "READ"             # a forecast for a place: only its rounded coordinates go to Open-Meteo
    if tool_name.startswith("mcp__discord__"):
        return "READ" if sl.startswith("get_") else "UNKNOWN"     # read-only by construction: the bot has no post permission either
    if tool_name.startswith("mcp__pmail__"):
        return "READ" if sl.startswith("get_") else "UNKNOWN"     # read-only IMAP, mailbox opened readonly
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


# ------------------------------------------------------------- harmless shell commands
# Bash is OUTWARD in general (it can do anything). A command made ONLY of the read-only programs below, whose
# only writes go to /tmp scratch space, cannot hurt anything, so it is allowed without asking. Strict by design:
# any doubt (substitution, unknown program, other redirect, background job, odd variable) falls back to asking.
SAFE_CMDS = {"cd", "ls", "wc", "which", "pwd", "echo", "printf", "head", "tail", "cat", "grep", "file", "stat", "du",
             "tr", "base64", "basename", "dirname", "whoami", "uname", "sw_vers", "true", "mkdir"}
SAFE_OPS = {";", "&&", "||", "|"}
BAD_VARS = {"PATH", "IFS", "SHELL", "ENV", "BASH_ENV", "HOME"}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _scratch(p: str) -> bool:
    return p == "/dev/null" or (p.startswith(("/tmp/", "/private/tmp/")) and ".." not in p.split("/"))


def _safe_simple(command: str) -> bool:
    import shlex
    if not isinstance(command, str) or not command.strip() or len(command) > 2000:
        return False
    if any(x in command for x in ("`", "$(", "${", "<(", ">(", "\n", "\r", "\x00")):
        return False
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:
        return False
    in_tmp = bool(re.match(r"\s*cd\s+(/tmp/|/private/tmp/)[^\s;&|$]*\s*(&&|;)", command)) and ".." not in command.split()[1]
    seg: list[str] = []
    segs: list[list[str]] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in SAFE_OPS:
            segs.append(seg); seg = []
        elif t in (">", ">>"):
            tgt = toks[i + 1] if i + 1 < len(toks) else ""
            rel_ok = in_tmp and tgt and not tgt.startswith(("/", "~", "$")) and ".." not in tgt.split("/")
            if not (_scratch(tgt) or rel_ok):
                return False
            i += 1
        elif t == ">&":
            if i + 1 >= len(toks) or toks[i + 1] not in ("1", "2"):
                return False
            i += 1
        elif t and set(t) <= set("&;|<>()"):
            return False              # &, <, (, ), <<, ;; ... anything else shell-ish
        else:
            seg.append(t)
        i += 1
    segs.append(seg)
    for seg in segs:
        if not seg:
            if len(segs) == 1: return False
            continue                  # trailing ';'
        if all(_ASSIGN.match(a) and a.split("=")[0] not in BAD_VARS and not a.startswith(("LD_", "DYLD_")) for a in seg):
            continue
        cmd, args = seg[0], seg[1:]
        if cmd not in SAFE_CMDS:
            return False
        if cmd == "base64" and any(a in ("-o", "--output") or a.startswith("--output") for a in args):
            return False
        if cmd == "mkdir" and not all(a.startswith("-") or _scratch(a if a.endswith("/") else a + "/") for a in args):
            return False
    return True


_HEREDOC = re.compile(r"<<-?\s*'([A-Za-z_][A-Za-z0-9_]*)'")


def safe_bash(command: str) -> bool:
    """Like _safe_simple, plus ONE quoted heredoc (cat > /tmp/x.html <<'EOF' ... EOF): its body is literal text
    (quoted delimiter = no expansion), and the redirect target is still checked to be /tmp scratch."""
    if not isinstance(command, str) or len(command) > 200000:
        return False
    m = _HEREDOC.search(command)
    if not m:
        return _safe_simple(command)
    head = command[:m.start()] + command[m.end():].split("\n", 1)[0]
    body_and_rest = command[m.end():].split("\n", 1)
    if len(body_and_rest) < 2:
        return False
    lines = body_and_rest[1].split("\n")
    try:
        end = lines.index(m.group(1))
    except ValueError:
        return False
    rest = "\n".join(lines[end + 1:]).strip().replace("\n", "; ")
    if _HEREDOC.search(rest):
        return False
    head = head.strip()
    if not head.startswith(("cat >", "cat >>", "cd ")) and " cat >" not in head:
        return False                  # only the "write a file" shape
    return _safe_simple(head) and (not rest or _safe_simple(rest))


def safe_tool(tool_name: str, tool_input: dict) -> bool:
    """True for calls that cannot hurt anything: harmless shell commands and file writes into /tmp scratch space."""
    t = short(tool_name)
    ti = tool_input or {}
    if t == "Bash":
        return safe_bash(ti.get("command"))
    if tool_name == "mcp__preview__show_preview":
        src = str(ti.get("src") or "")
        if not src.lower().startswith(("http://", "https://")):
            return True                                              # inline text or an approved local file
        import preview
        return preview.youtube_id(src) is not None or preview.spotify_ref(src) is not None   # YouTube or Spotify link: only the id is used
    if t in ("Write", "Edit"):
        fp = ti.get("file_path")
        return isinstance(fp, str) and _scratch(fp)
    return False
