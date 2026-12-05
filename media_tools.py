"""Navigation helpers for Jhacvis (mcp__media__*), as an in-process MCP server.

Waze has no public API for traffic, ETAs or navigation state, and nothing can control or mirror the Waze app.
What it does offer is a deep link: opening it on a phone or iPad starts navigation in the Waze app installed on
THAT device. So Jhacvis builds links and never touches the Waze app itself:
  get_*  read-only, no side effects (it only builds a URL)  -> READ in policy.py, no approval needed
"""
from urllib.parse import quote

from claude_agent_sdk import create_sdk_mcp_server, tool

WAZE = "https://waze.com/ul"
MAX_DEST = 200
FAVORITES = ("home", "work")


def waze_link(destination: str) -> str:
    """Tap-to-navigate link for a place name or address."""
    d = " ".join(str(destination).split())[:MAX_DEST]
    if not d:
        raise ValueError("empty destination")
    return f"{WAZE}?q={quote(d, safe='')}&navigate=yes"


def waze_favorite_link(place: str) -> str:
    """Navigate to the Home or Work saved inside the user's own Waze app (no address needed)."""
    p = str(place).strip().lower()
    if p not in FAVORITES:
        raise ValueError(f"place must be one of {FAVORITES}")
    return f"{WAZE}?favorite={p}&navigate=yes"


def _ok(t: str) -> dict:
    return {"content": [{"type": "text", "text": t}]}


def _err(t: str) -> dict:
    return {"content": [{"type": "text", "text": f"error: {t}"}], "is_error": True}


@tool("get_waze_link",
      "Build a tap-to-navigate Waze link for a place or address. Show it to the user as a markdown link, e.g. "
      "[Navigate in Waze](url). Tapping it on their phone or iPad opens the Waze app installed on that device. "
      "You cannot read traffic or ETAs from Waze, and you cannot start navigation yourself.",
      {"destination": str})
async def get_waze_link(args: dict) -> dict:
    try:
        return _ok(waze_link(args.get("destination", "")))
    except ValueError as e:
        return _err(str(e))


@tool("get_waze_favorite_link",
      "Build a Waze link that navigates to the user's own saved Home or Work inside their Waze app. "
      "Show it as a markdown link. place must be 'home' or 'work'.",
      {"place": str})
async def get_waze_favorite_link(args: dict) -> dict:
    try:
        return _ok(waze_favorite_link(args.get("place", "")))
    except ValueError as e:
        return _err(str(e))


server = create_sdk_mcp_server(name="media", version="1.0.0", tools=[get_waze_link, get_waze_favorite_link])
