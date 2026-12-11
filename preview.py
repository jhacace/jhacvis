"""Preview surface backend: lets Jhacvis put anything on the stage (the orb panel) instead of the orb.

Kinds: image (https URL fetched safely by the server, or approved local file), video (YouTube, embedded from youtube-nocookie.com), link (https page: opens in the browser), file (approved local
image/html/pdf/markdown/text), text (inline markdown), qa (a QA approval request with Approve/Deny).
Local files are served only from the folders in ROOTS (never arbitrary paths); remote content is shown sandboxed
with no access to the Jhacvis page, cookies or tokens.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlparse

from claude_agent_sdk import create_sdk_mcp_server, tool

HOME = Path(__file__).parent
ROOTS = [HOME / "state" / "qa_runs", HOME / "state" / "previews", HOME / "briefs", HOME / "out", HOME / "public"]
EXT_KIND = {".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image",
            ".html": "html", ".htm": "html", ".pdf": "pdf", ".md": "md", ".txt": "md", ".log": "md", ".json": "md"}
MAX_TEXT = 20_000

_emit: Callable[[dict], None] | None = None


def set_emitter(fn: Callable[[dict], None]) -> None:
    global _emit
    _emit = fn


def safe_path(p: str) -> Path | None:
    """Resolve p (absolute, or relative to a root) to a real file inside ROOTS with an allowed extension, else None."""
    try:
        cand = Path(p).expanduser()
        cands = [cand] if cand.is_absolute() else [HOME / cand] + [r / cand for r in ROOTS]
        for c in cands:
            rp = c.resolve()
            if rp.is_file() and rp.suffix.lower() in EXT_KIND and any(rp.is_relative_to(r.resolve()) for r in ROOTS):
                return rp
    except (OSError, ValueError):
        pass
    return None


_YT_ID = __import__("re").compile(r"^[A-Za-z0-9_-]{11}$")


def youtube_id(url: str) -> str | None:
    """The 11-character video id of a YouTube link (watch, youtu.be, shorts, embed, live), else None. Only the id is used,
    so nothing else from the link (tracking, query strings) ever reaches the embed."""
    from urllib.parse import parse_qs
    try:
        u = urlparse(str(url).strip())
    except ValueError:
        return None
    if u.scheme != "https" or (u.hostname or "").lower() not in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtube-nocookie.com"):
        return None
    parts = [x for x in u.path.split("/") if x]
    cand = None
    if (u.hostname or "").lower() == "youtu.be":
        cand = parts[0] if parts else None
    elif parts[:1] == ["watch"]:
        cand = (parse_qs(u.query).get("v") or [None])[0]
    elif parts[:1] in (["shorts"], ["embed"], ["live"], ["v"]) and len(parts) > 1:
        cand = parts[1]
    return cand if cand and _YT_ID.match(cand) else None


def embeddable(vid: str) -> bool:
    """False only when YouTube says this video cannot be embedded (oEmbed 400/401/403/404). A network problem counts as playable."""
    import httpx
    try:
        r = httpx.get("https://www.youtube.com/oembed", params={"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"},
                      timeout=5, follow_redirects=False)
    except httpx.HTTPError:
        return True
    return r.status_code not in (400, 401, 403, 404)


_SP_ID = __import__("re").compile(r"^[A-Za-z0-9]{22}$")
_SP_KINDS = ("track", "album", "playlist", "episode", "show", "artist")


def spotify_ref(src: str) -> tuple[str, str] | None:
    """(kind, id) for a Spotify link (open.spotify.com/track/ID, with or without an /intl-xx/ part) or a spotify:track:ID uri."""
    src = str(src).strip()
    if src.lower().startswith("spotify:"):
        parts = src.split(":")
        return (parts[1], parts[2]) if len(parts) == 3 and parts[1] in _SP_KINDS and _SP_ID.match(parts[2]) else None
    try:
        u = urlparse(src)
    except ValueError:
        return None
    if u.scheme != "https" or (u.hostname or "").lower() != "open.spotify.com":
        return None
    parts = [x for x in u.path.split("/") if x]
    if parts and parts[0].startswith("intl-"):
        parts = parts[1:]
    return (parts[0], parts[1]) if len(parts) >= 2 and parts[0] in _SP_KINDS and _SP_ID.match(parts[1]) else None


def _public_host(host: str) -> bool:
    import ipaddress, socket
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for i in infos:
        ip = ipaddress.ip_address(i[4][0])
        if not ip.is_global:      # loopback, private, link-local, multicast, reserved...
            return False
    return bool(infos)


def fetch_remote_image(url: str, limit: int = 8_000_000) -> tuple[bytes, str]:
    import httpx
    u = urlparse(str(url))
    if u.scheme != "https" or not u.hostname or u.username or u.password or (u.port not in (None, 443)):
        raise ValueError("only plain https addresses can be previewed")
    if not _public_host(u.hostname):
        raise ValueError("that address is not a public website")
    try:
        with httpx.stream("GET", url, timeout=10, follow_redirects=False, headers={"User-Agent": "Jhacvis-preview"}) as r:
            ct = r.headers.get("content-type", "").split(";")[0].strip().lower()
            if r.status_code != 200 or ct not in ("image/png", "image/jpeg", "image/gif", "image/webp"):
                raise ValueError(f"not a previewable image (HTTP {r.status_code}, {ct or 'unknown type'})")
            buf = bytearray()
            for chunk in r.iter_bytes():
                buf += chunk
                if len(buf) > limit:
                    raise ValueError("image is too large to preview")
            return bytes(buf), ct
    except httpx.HTTPError as e:
        raise ValueError(f"could not fetch it ({type(e).__name__})") from None


def file_url(rp: Path) -> str:
    return "/api/preview/file?p=" + quote(str(rp), safe="")


def build_event(src: str = "", text: str = "", title: str = "", kind: str = "") -> dict:
    """Validate and normalise a preview request into an SSE event. Raises ValueError with a user-safe message."""
    title = " ".join(str(title).split())[:120]
    if text:
        return {"type": "preview", "kind": "text", "text": str(text)[:MAX_TEXT], "title": title or "Preview"}
    src = str(src).strip()
    if (sp := spotify_ref(src)):   # plays inside the Jhacvis window with Spotify's own embedded player: no other app needed
        return {"type": "preview", "kind": "spotify", "embed": f"https://open.spotify.com/embed/{sp[0]}/{sp[1]}?theme=0",
                "tall": sp[0] != "track" and sp[0] != "episode", "title": title or "Spotify"}
    if src.lower().startswith(("http://", "https://")):
        u = urlparse(src)
        if u.scheme != "https" or not u.hostname:
            raise ValueError("only https:// addresses can be previewed")
        if (vid := youtube_id(src)):
            return {"type": "preview", "kind": "video", "video": vid, "title": title or "YouTube video"}
        k = kind or ("image" if Path(u.path).suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp") else "link")
        if k == "image":      # loaded by the server through fetch_remote_image(), never straight from the page
            return {"type": "preview", "kind": "image", "url": "/api/preview/remote?u=" + quote(src, safe=""), "title": title or u.hostname}
        if k in ("link", "page"):   # web pages open in the browser: sites mostly refuse framing, and the page's CSP forbids it
            return {"type": "preview", "kind": "link", "href": src, "title": title or u.hostname}
        raise ValueError("a web address previews as image or link")
    rp = safe_path(src)
    if not rp:
        raise ValueError("that file is not in a previewable folder (QA runs, briefs, out, public) or has an unsupported type")
    k = EXT_KIND[rp.suffix.lower()]
    return {"type": "preview", "kind": k, "url": file_url(rp), "title": title or rp.name}


def show(**kw) -> dict:
    ev = build_event(**kw)
    if _emit:
        _emit(ev)
    return ev


_MODES = {"driving": ("d", "driving"), "walking": ("w", "walking"), "transit": ("r", "transit"), "bicycling": ("b", "bicycling")}


def _clean(x, n: int = 160) -> str:
    return " ".join(str(x or "").split())[:n]


def maps_event(place: str = "", origin: str = "", destination: str = "", view: str = "map", mode: str = "driving", title: str = "") -> dict:
    """Google Maps on the stage (the keyless embed; no API key needed). A place, or directions origin -> destination.
    The event also carries the link to open the same thing in the Google Maps app/site and in Google Earth."""
    place, origin, destination = _clean(place), _clean(origin), _clean(destination)
    flag, travel = _MODES.get(str(mode).lower(), _MODES["driving"])
    sat = "&t=k" if str(view).lower() in ("satellite", "earth", "aerial") else ""
    here = bool(destination and not origin)
    pinned = ""
    if destination:
        # No origin = "from where I am": the Mac can't know that, so the device that asked supplies its own position (see
        # the page's pvOpen). Until then the embed shows the destination itself.
        embed = (f"https://www.google.com/maps?q={quote(destination)}{sat}&output=embed" if here else
                 f"https://www.google.com/maps?saddr={quote(origin)}&daddr={quote(destination)}&dirflg={flag}{sat}&output=embed")
        ext = f"https://www.google.com/maps/dir/?api=1&destination={quote(destination)}&travelmode={travel}" + (f"&origin={quote(origin)}" if origin else "")
        label = f"{origin or 'You'} to {destination}"
        target = destination
    elif place:
        embed = f"https://www.google.com/maps?q={quote(place)}{sat}&output=embed"
        ext = f"https://www.google.com/maps/search/?api=1&query={quote(place)}"
        label, target = place, place
        pinned = place
    else:
        raise ValueError("give a place, or a destination (with an optional origin)")
    ev = {"type": "preview", "kind": "map", "url": embed, "href": ext, "earth": earth_url(target),
          "title": _clean(title, 120) or ("Directions: " if destination else "Map: ") + label}
    if pinned and not sat:
        ev["place"] = pinned           # lets pin_place() give it coordinates so the page can draw it on the free map
    if here:
        ev.update(here=True, dest=destination, flag=flag, sat=bool(sat), title=_clean(title, 120) or "Directions to " + destination)
    return ev


def pin_place(ev: dict) -> dict:
    """Give a place-only map event its coordinates (the pin in a Google link, written coordinates, or the free OpenStreetMap search)
    so the page draws it on the free map instead of Google's embed. Unchanged if the place cannot be found."""
    place = ev.get("place")
    if ev.get("kind") != "map" or not place:
        return ev
    try:
        import routing
        p = routing.locate(place)
    except Exception:                      # not found, offline, rate limited: the Google embed shows it as before
        return ev
    ev.update(lat=p["lat"], lon=p["lon"], name=_clean(p["name"], 160))
    return ev


def earth_event(place: str) -> dict:
    """Google Earth. Earth cannot be framed by any web page, so the Mac app shows it in a native view laid over the stage;
    every other device gets the in-app satellite map plus a button to open Earth itself."""
    ev = maps_event(place=place, view="satellite")
    ev["kind"] = "earth"
    ev["title"] = "Google Earth: " + _clean(place)
    return ev


def earth_url(place: str) -> str:
    return "https://earth.google.com/web/search/" + quote(_clean(place), safe="")


def _ok(t): return {"content": [{"type": "text", "text": t}]}
def _err(t): return {"content": [{"type": "text", "text": f"error: {t}"}], "is_error": True}


@tool("show_preview",
      "Show something to the user on the main stage (it replaces the orb until they close it). Give EITHER src: an https "
      "address of an image or web page, or a file path inside state/qa_runs, briefs, out or public (screenshots, reports, "
      "html, pdf, markdown); OR text: markdown to display. Optional title. Use it whenever seeing beats reading: "
      "screenshots, reports, charts, pages. YouTube and open.spotify.com links (or spotify:track:ID) play right on the stage.",
      {"src": str, "text": str, "title": str})
async def show_preview(args: dict) -> dict:
    vid = youtube_id(args.get("src", "")) if args.get("src") else None
    if vid and not await __import__("asyncio").to_thread(embeddable, vid):
        return _err("that YouTube video cannot play inside Jhacvis (the owner blocked embedding, or it is private or gone). "
                    "Search again and pick a different upload of the same song or video, such as an official audio, lyric video or live version.")
    try:
        ev = show(src=args.get("src", ""), text=args.get("text", ""), title=args.get("title", ""))
        return _ok(f"showing {ev['kind']} on the stage")
    except ValueError as e:
        return _err(str(e))


@tool("show_map",
      "Show Google Maps on the main stage. Give place (a name or address) for a map, or destination (and optionally origin) for "
      "directions; leave origin out for 'from where I am': the device the user is on supplies its own position, never the Mac's. Modes: with mode driving|walking|transit|bicycling. view: map or satellite. The stage has buttons to open it in Google "
      "Maps or Google Earth. You cannot read traffic or ETAs from it; say so if asked.",
      {"place": str, "origin": str, "destination": str, "view": str, "mode": str})
async def show_map(args: dict) -> dict:
    try:
        ev = maps_event(args.get("place", ""), args.get("origin", ""), args.get("destination", ""), args.get("view", "map"), args.get("mode", "driving"))
        ev = await asyncio.to_thread(pin_place, ev)
        if _emit:
            _emit(ev)
        return _ok(f"showing {ev['title']} on the stage")
    except ValueError as e:
        return _err(str(e))


@tool("show_earth",
      "Show Google Earth for a place on the main stage. In the Mac app it is the real 3D Earth; on the iPad or iPhone it is an "
      "aerial satellite map with a button to open Earth itself.",
      {"place": str})
async def show_earth(args: dict) -> dict:
    try:
        ev = earth_event(args.get("place", ""))
    except ValueError:
        return _err("give a place")
    if _emit:
        _emit(ev)
    return _ok("showing " + ev["title"] + " on the stage")


@tool("start_drive",
      "Start a drive on the device the user is using: it searches for the destination, plans the route from where the device is, "
      "shows the map with turn-by-turn on the screen, follows the GPS and speaks each turn in the user's voice. Use it when the user "
      "says drive, navigate, take me or head to a place. Give the destination as they said it (add the city if they did). If you are "
      "unsure what place they mean, call get_place first and confirm.",
      {"destination": str})
async def start_drive(args: dict) -> dict:
    dest = _clean(args.get("destination", ""), 700 if "http" in str(args.get("destination", ""))[:8] else 120)
    if not dest:
        return _err("give a destination")
    if _emit:
        _emit({"type": "directions", "to": dest})
    return _ok(f"starting the drive to {dest} on the user's screen; it reports back there if the place is not found")


@tool("close_preview",
      "Close whatever is on the main stage (video, image, report) and bring the orb back. Use it when the user says close, "
      "hide, stop or dismiss the video, player, preview or picture.",
      {})
async def close_preview(args: dict) -> dict:
    if _emit:
        _emit({"type": "preview_close"})
    return _ok("closed the preview")


server = create_sdk_mcp_server(name="preview", version="1.0.0", tools=[show_preview, show_map, show_earth, start_drive, close_preview])
