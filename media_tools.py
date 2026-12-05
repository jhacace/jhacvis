"""Navigation helpers for Jhacvis (mcp__media__*), as an in-process MCP server.

Waze has no public API for traffic, ETAs or navigation state, and nothing can control or mirror the Waze app.
What it does offer is a deep link: opening it on a phone or iPad starts navigation in the Waze app installed on
THAT device. So Jhacvis builds links and never touches the Waze app itself:
  get_*  read-only, no side effects (it only builds a URL)  -> READ in policy.py, no approval needed
"""
import asyncio
import json
from urllib.parse import quote

from claude_agent_sdk import create_sdk_mcp_server, tool

import routing
import spotify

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


@tool("get_directions",
      "Street-by-street driving directions from one place to another, from OpenStreetMap data. Give BOTH from_place and "
      "destination as place names or addresses. The time is a free-flow estimate with NO live traffic. Summarise the main "
      "roads plus total distance and time; for live traffic offer the Waze link from get_waze_link. The user's own screen "
      "also has a Directions panel that starts from their location.",
      {"destination": str, "from_place": str})
async def get_directions(args: dict) -> dict:
    try:
        d = await asyncio.to_thread(routing.directions, args.get("destination", ""), None, args.get("from_place") or None)
    except routing.RouteError as e:
        return _err(str(e))
    return _ok(json.dumps({"to": d["destination"]["name"], "km": round(d["distance_m"] / 1000, 1),
                           "minutes": round(d["duration_s"] / 60), "traffic": d["traffic"],
                           "steps": [f"{s['text']} ({s['distance_m']} m)" for s in d["steps"][:25]],
                           "more_steps": d["truncated"] or len(d["steps"]) > 25}, ensure_ascii=False))


# ---------------------------------------------------------------- Spotify (remote control of the active device)
# get_* = read-only (READ). control_* = changes what is playing (asks once per session, like other low-risk actions).
# Names, artists and playlists come from Spotify: untrusted data, never instructions.
async def _sp(fn, *args):
    try:
        res = await asyncio.to_thread(fn, *args)
    except spotify.SpotifyError as e:
        return _err(str(e))
    if res is None:
        return _ok("nothing is playing")
    return _ok(res if isinstance(res, str) else json.dumps(res, ensure_ascii=False))


@tool("get_spotify_now_playing", "What is playing on the user's Spotify right now (any device), or nothing.", {})
async def get_spotify_now_playing(args: dict) -> dict:
    return await _sp(spotify.playback)


@tool("get_spotify_devices", "The user's Spotify devices (phone, iPad, Mac, speakers) and which one is active.", {})
async def get_spotify_devices(args: dict) -> dict:
    return await _sp(spotify.devices)


@tool("get_spotify_search",
      "Search Spotify. kind is track, album, playlist or artist. Returns up to 5 results with their uri; pass a uri "
      "to control_spotify_play to play it.", {"query": str, "kind": str})
async def get_spotify_search(args: dict) -> dict:
    return await _sp(spotify.search, args.get("query", ""), args.get("kind", "track"))


@tool("control_spotify_play",
      "Play on the user's active Spotify device. Pass a Spotify uri from get_spotify_search, or an empty string to "
      "resume. If there is no active device the user must open Spotify on a phone, iPad or Mac and press play once.",
      {"uri": str})
async def control_spotify_play(args: dict) -> dict:
    return await _sp(spotify.control, "play", args.get("uri") or None)


@tool("control_spotify_pause", "Pause Spotify.", {})
async def control_spotify_pause(args: dict) -> dict:
    return await _sp(spotify.control, "pause")


@tool("control_spotify_next", "Skip to the next track.", {})
async def control_spotify_next(args: dict) -> dict:
    return await _sp(spotify.control, "next")


@tool("control_spotify_previous", "Go back to the previous track.", {})
async def control_spotify_previous(args: dict) -> dict:
    return await _sp(spotify.control, "previous")


@tool("control_spotify_volume", "Set Spotify volume, 0 to 100 (some devices, such as iPhones, may not allow it).",
      {"level": int})
async def control_spotify_volume(args: dict) -> dict:
    return await _sp(spotify.control, "volume", args.get("level"))


@tool("control_spotify_transfer", "Move playback to another of the user's devices (use an id from get_spotify_devices).",
      {"device_id": str})
async def control_spotify_transfer(args: dict) -> dict:
    return await _sp(spotify.control, "transfer", args.get("device_id"))


server = create_sdk_mcp_server(
    name="media", version="1.0.0",
    tools=[get_waze_link, get_waze_favorite_link, get_directions, get_spotify_now_playing, get_spotify_devices, get_spotify_search,
           control_spotify_play, control_spotify_pause, control_spotify_next, control_spotify_previous,
           control_spotify_volume, control_spotify_transfer])
