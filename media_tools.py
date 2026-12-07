"""Navigation helpers for Jhacvis (mcp__media__*), as an in-process MCP server.

Google Maps has no API for Jhacvis to read live traffic or control the app. What it does offer is a deep link: opening it
on a phone or iPad starts navigation in the Google Maps app installed on THAT device, with live traffic. So Jhacvis builds
links and never touches the Maps app itself:
  get_*  read-only, no side effects (it only builds a URL)  -> READ in policy.py, no approval needed
"""
import asyncio
import json
from urllib.parse import quote

from claude_agent_sdk import create_sdk_mcp_server, tool

import routing
import spotify

MAPS = "https://www.google.com/maps/dir/?api=1"
MAX_DEST = 200
MODES = ("driving", "walking", "bicycling", "transit")
FAVORITES = ("home", "work")


def maps_link(destination: str, mode: str = "driving") -> str:
    """Tap-to-navigate Google Maps link for a place or address. On a phone or iPad it opens the Google Maps app, which
    starts from the device's own location and shows live traffic."""
    d = " ".join(str(destination).split())[:MAX_DEST]
    if not d:
        raise ValueError("empty destination")
    m = str(mode).lower()
    if m not in MODES:
        m = "driving"
    return f"{MAPS}&destination={quote(d, safe='')}&travelmode={m}"


def maps_favorite_link(place: str) -> str:
    """Navigate to the user's saved Home or Work (Google Maps resolves the labels from the signed-in account)."""
    p = str(place).strip().lower()
    if p not in FAVORITES:
        raise ValueError(f"place must be one of {FAVORITES}")
    return f"{MAPS}&destination={p.capitalize()}&travelmode=driving"


def _ok(t: str) -> dict:
    return {"content": [{"type": "text", "text": t}]}


def _err(t: str) -> dict:
    return {"content": [{"type": "text", "text": f"error: {t}"}], "is_error": True}


@tool("get_maps_link",
      "Build a tap-to-navigate Google Maps link for a place or address. Show it to the user as a markdown link, e.g. "
      "[Navigate in Google Maps](url). Tapping it on their phone or iPad opens the Google Maps app on that device, with live "
      "traffic. mode: driving, walking, bicycling or transit. You cannot read traffic or ETAs yourself. To show the map on the "
      "main screen use show_map instead.",
      {"destination": str, "mode": str})
async def get_maps_link(args: dict) -> dict:
    try:
        return _ok(maps_link(args.get("destination", ""), args.get("mode", "driving")))
    except ValueError as e:
        return _err(str(e))


@tool("get_maps_favorite_link",
      "Build a Google Maps link that navigates to the user's saved Home or Work. Show it as a markdown link. "
      "place must be 'home' or 'work'.",
      {"place": str})
async def get_maps_favorite_link(args: dict) -> dict:
    try:
        return _ok(maps_favorite_link(args.get("place", "")))
    except ValueError as e:
        return _err(str(e))


@tool("get_place",
      "Search for a place by name or address (OpenStreetMap, with smart spelling: BGC, Center/Centre, a leading 'The'). Returns up to "
      "3 candidates with coordinates so you can confirm what the user means ('Did you mean The Finance Centre, 9th Avenue, BGC?'). "
      "Optional near: 'lat,lon' of the user's device to prefer places in their area. To start driving use start_drive.",
      {"query": str, "near": str})
async def get_place(args: dict) -> dict:
    bias = None
    try:
        la, lo = [float(x) for x in str(args.get("near", "")).split(",")[:2]]
        bias = (la, lo) if -90 <= la <= 90 and -180 <= lo <= 180 else None
    except ValueError:
        pass
    try:
        found = await asyncio.to_thread(routing.search_places, args.get("query", ""), 3, bias)
    except routing.RouteError as e:
        return _err(str(e))
    if not found:
        return _ok("no match: try adding the city or a nearby landmark")
    return _ok(json.dumps(found, ensure_ascii=False))


@tool("get_directions",
      "Street-by-street driving directions from one place to another, from OpenStreetMap data. Give BOTH from_place and "
      "destination as place names or addresses. The time is a free-flow estimate with NO live traffic. Summarise the main "
      "roads plus total distance and time; for live traffic offer the Google Maps link from get_maps_link. The user's own screen "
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
    tools=[get_maps_link, get_maps_favorite_link, get_place, get_directions, get_spotify_now_playing, get_spotify_devices, get_spotify_search,
           control_spotify_play, control_spotify_pause, control_spotify_next, control_spotify_previous,
           control_spotify_volume, control_spotify_transfer])
