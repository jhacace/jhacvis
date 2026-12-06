"""Typed long-term memory for Jhacvis, exposed as in-process MCP tools (mcp__jhacvis__*).

Files live in ./memory as `<slug>.md` with frontmatter (name/description/type); MEMORY.md is the index.
Writes are confined to that directory, so these tools need no approval prompt.
"""
import os
import re
import shutil
import time
from pathlib import Path

from claude_agent_sdk import create_sdk_mcp_server, tool

MEMORY_DIR = Path(__file__).parent / "memory"
INDEX = MEMORY_DIR / "MEMORY.md"
TYPES = ("user", "feedback", "project", "reference")


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "note"


def _read_index() -> list[str]:
    if not INDEX.exists():
        return []
    return [l for l in INDEX.read_text().splitlines() if l.startswith("- [")]


def _write_index(lines: list[str]) -> None:
    MEMORY_DIR.mkdir(exist_ok=True)
    INDEX.write_text("# Memory index\n\n" + "\n".join(lines) + ("\n" if lines else ""))


def index_text() -> str:
    lines = _read_index()
    return "\n".join(lines) if lines else "(empty: nothing learned yet)"


def _ok(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


@tool("remember",
      "Save a durable fact. type: user (who they are/preferences), feedback (how they want you to "
      "work, with why), project (ongoing work/decisions), reference (where to find things). "
      "Re-using a name updates that memory instead of duplicating.",
      {"name": str, "description": str, "type": str, "body": str})
async def remember(args: dict) -> dict:
    t = args.get("type", "")
    if t not in TYPES:
        return _ok(f"error: type must be one of {TYPES}")
    slug = _slug(args["name"])
    MEMORY_DIR.mkdir(exist_ok=True)
    (MEMORY_DIR / f"{slug}.md").write_text(
        f"---\nname: {slug}\ndescription: {args['description'].strip()}\ntype: {t}\n---\n\n{args['body'].strip()}\n")
    lines = [l for l in _read_index() if f"]({slug}.md)" not in l]
    lines.append(f"- [{args['name'].strip()}]({slug}.md) - {args['description'].strip()}")
    _write_index(lines)
    return _ok(f"saved {slug}")


@tool("recall", "Search memory bodies and descriptions for a keyword/phrase; returns matching memories in full.",
      {"query": str})
async def recall(args: dict) -> dict:
    q = args["query"].lower()
    hits_files = [f for f in sorted(MEMORY_DIR.glob("*.md"))
                  if f.name != "MEMORY.md" and q in f.read_text().lower()]
    for f in hits_files[:8]:
        os.utime(f)  # a recalled memory counts as used, so it stays fresh for pruning
    return _ok("\n\n---\n\n".join(f.read_text() for f in hits_files[:8]) if hits_files else "no matching memories")


@tool("forget", "Delete a memory by name (use when it is wrong or the user asks).", {"name": str})
async def forget(args: dict) -> dict:
    slug = _slug(args["name"])
    f = MEMORY_DIR / f"{slug}.md"
    if not f.exists():
        return _ok(f"no memory named {slug}")
    f.unlink()
    _write_index([l for l in _read_index() if f"]({slug}.md)" not in l])
    return _ok(f"forgot {slug}")


# --- pruning: user-driven only (not exposed as a tool, so injected text can't trigger it) ---
ARCHIVE = "archive"
DEFAULT_STALE_DAYS = 90


def stale(days: int = DEFAULT_STALE_DAYS) -> list[tuple[str, int]]:
    """(slug, age_in_days) for memories untouched (written or recalled) for >= days, oldest first."""
    now = time.time()
    out = [(f.stem, int((now - f.stat().st_mtime) // 86400)) for f in MEMORY_DIR.glob("*.md")
           if f.name != "MEMORY.md"]
    return sorted([x for x in out if x[1] >= days], key=lambda x: -x[1])


def archive(slugs: list[str]) -> list[str]:
    """Move memories to memory/archive/ and drop them from the index. Reversible via restore()."""
    done = []
    (MEMORY_DIR / ARCHIVE).mkdir(exist_ok=True)
    for slug in slugs:
        f = MEMORY_DIR / f"{_slug(slug)}.md"
        if f.exists():
            shutil.move(str(f), MEMORY_DIR / ARCHIVE / f.name)
            done.append(f.stem)
    if done:
        _write_index([l for l in _read_index() if not any(f"]({s}.md)" in l for s in done)])
    return done


def restore(slug: str) -> bool:
    src = MEMORY_DIR / ARCHIVE / f"{_slug(slug)}.md"
    if not src.exists():
        return False
    desc = next((l.split("description:", 1)[1].strip() for l in src.read_text().splitlines()
                 if l.startswith("description:")), "")
    shutil.move(str(src), MEMORY_DIR / src.name)
    _write_index(_read_index() + [f"- [{src.stem}]({src.name}) - {desc}"])
    return True


def reconcile() -> dict:
    """Fix index drift: drop index lines with no file, add files with no index line."""
    files = {f.stem: f for f in MEMORY_DIR.glob("*.md") if f.name != "MEMORY.md"}
    lines = _read_index()
    kept = [l for l in lines if (m := re.search(r"\]\(([^)]+)\.md\)", l)) and m.group(1) in files]
    indexed = {re.search(r"\]\(([^)]+)\.md\)", l).group(1) for l in kept}
    added = []
    for slug, f in sorted(files.items()):
        if slug not in indexed:
            desc = next((l.split("description:", 1)[1].strip() for l in f.read_text().splitlines()
                         if l.startswith("description:")), "")
            kept.append(f"- [{slug}]({slug}.md) - {desc}")
            added.append(slug)
    if kept != lines:
        _write_index(kept)
    return {"dropped": len(lines) - (len(kept) - len(added)), "added": added}


@tool("render_brief",
      "Save the finished morning brief and build its styled page (shown in Today and at /brief). Pass the brief as "
      "markdown: first line a bold one-line headline, then **Section** headings (Calendar, Slack, Jira, ...) with "
      "bullets, optional '**Unavailable:** ...', and end with '**Top 3 for today**' as a numbered list. "
      "Never build HTML yourself and never use Bash or Write for the brief.",
      {"markdown": str})
async def render_brief(args: dict) -> dict:
    import brief_render
    text = str(args.get("markdown", "")).strip()
    if len(text) < 20:
        return _ok("error: pass the full brief as markdown")
    brief_render.save(text)
    return _ok("brief saved; the styled page is at /brief and in the Today panel")


server = create_sdk_mcp_server(name="jhacvis", version="1.0.0", tools=[remember, recall, forget, render_brief])
