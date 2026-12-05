"""Mac presence tools for Jhacvis (mcp__mac__*), as an in-process MCP server.

Safety is by NAME, enforced in policy.py:
  get_*      read-only, no screen content (frontmost app, browser tab url/title)  -> READ
  see_screen screenshot; sends your screen to the model                            -> asks every time
  do_*       controls the machine (open app/url, type, key presses)               -> asks every time
Nothing here is registered in the unattended jobs. Text visible on screen is untrusted data.
"""
import re
import subprocess
import time
from pathlib import Path

from claude_agent_sdk import create_sdk_mcp_server, tool

SHOTS = Path(__file__).parent / "state" / "shots"

KEYCODES = {"return": 36, "enter": 76, "tab": 48, "space": 49, "delete": 51, "escape": 53, "esc": 53,
            "left": 123, "right": 124, "down": 125, "up": 126}
MODS = {"cmd": "command down", "command": "command down", "ctrl": "control down", "control": "control down",
        "alt": "option down", "option": "option down", "shift": "shift down"}


def as_str(s: str) -> str:
    """Quote text as an AppleScript string literal (escapes backslash and quote; strips control chars)."""
    s = re.sub(r"[\x00-\x08\x0b-\x1f]", "", s)
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse_key(spec: str) -> tuple[str, list[str]]:
    """'cmd+shift+t' -> ('t', ['command down', 'shift down']); 'return' -> ('return', [])."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError("empty key")
    *mods, key = parts
    bad = [m for m in mods if m not in MODS]
    if bad:
        raise ValueError(f"unknown modifier {bad}")
    if key not in KEYCODES and len(key) != 1:
        raise ValueError(f"unknown key {key!r}")
    return key, [MODS[m] for m in mods]


def osa(script: str, timeout: int = 15) -> str:
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "osascript failed")
    return r.stdout.strip()


def _ok(t: str) -> dict:
    return {"content": [{"type": "text", "text": t}]}


def _err(t: str) -> dict:
    return {"content": [{"type": "text", "text": f"error: {t}"}], "is_error": True}


def _running(app: str) -> bool:
    return subprocess.run(["pgrep", "-x", app], capture_output=True).returncode == 0


@tool("get_frontmost_app", "Name of the app the user is currently using.", {})
async def get_frontmost_app(_: dict) -> dict:
    try:
        return _ok(osa('tell application "System Events" to get name of first application process '
                       'whose frontmost is true'))
    except Exception as e:
        return _err(str(e))


@tool("get_browser_tab", "URL and title of the active tab in Chrome or Safari (whichever is running).", {})
async def get_browser_tab(_: dict) -> dict:
    try:
        if _running("Google Chrome"):
            return _ok(osa('tell application "Google Chrome" to return (URL of active tab of front window) '
                           '& linefeed & (title of active tab of front window)'))
        if _running("Safari"):
            return _ok(osa('tell application "Safari" to return (URL of current tab of front window) '
                           '& linefeed & (name of current tab of front window)'))
        return _ok("no supported browser is running")
    except Exception as e:
        return _err(str(e))


@tool("see_screen", "Take a screenshot of the main display and return the image file path "
      "(open it with Read to look at it). Anything visible is shared with the model.", {})
async def see_screen(_: dict) -> dict:
    SHOTS.mkdir(parents=True, exist_ok=True)
    for old in sorted(SHOTS.glob("*.jpg"))[:-5]:  # keep only the last few
        old.unlink(missing_ok=True)
    path = SHOTS / f"{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    r = subprocess.run(["screencapture", "-x", "-t", "jpg", str(path)], capture_output=True, text=True)
    if r.returncode != 0 or not path.exists():
        return _err("screenshot failed; grant Screen Recording permission to the app running Jhacvis")
    return _ok(str(path))


@tool("do_open_url", "Open a URL (http/https only) in the default browser.", {"url": str})
async def do_open_url(args: dict) -> dict:
    url = args["url"].strip()
    if not re.match(r"^https?://", url, re.I):
        return _err("only http(s) URLs")
    subprocess.run(["open", url])
    return _ok(f"opened {url}")


@tool("do_open_app", "Launch or focus an application by name (e.g. 'Slack').", {"name": str})
async def do_open_app(args: dict) -> dict:
    r = subprocess.run(["open", "-a", args["name"]], capture_output=True, text=True)
    return _ok(f"opened {args['name']}") if r.returncode == 0 else _err(r.stderr.strip())


@tool("do_type", "Type text into whatever app currently has keyboard focus.", {"text": str})
async def do_type(args: dict) -> dict:
    try:
        osa(f'tell application "System Events" to keystroke {as_str(args["text"])}')
        return _ok(f"typed {len(args['text'])} characters")
    except Exception as e:
        return _err(f"{e} (grant Accessibility permission to the app running Jhacvis)")


@tool("do_key", "Press a key or shortcut in the focused app, e.g. 'return', 'cmd+t', 'cmd+shift+4'.",
      {"keys": str})
async def do_key(args: dict) -> dict:
    try:
        key, mods = parse_key(args["keys"])
    except ValueError as e:
        return _err(str(e))
    using = f" using {{{', '.join(mods)}}}" if mods else ""
    act = f"key code {KEYCODES[key]}" if key in KEYCODES else f"keystroke {as_str(key)}"
    try:
        osa(f'tell application "System Events" to {act}{using}')
        return _ok(f"pressed {args['keys']}")
    except Exception as e:
        return _err(f"{e} (grant Accessibility permission to the app running Jhacvis)")


server = create_sdk_mcp_server(
    name="mac", version="1.0.0",
    tools=[get_frontmost_app, get_browser_tab, see_screen, do_open_url, do_open_app, do_type, do_key])
