"""Spotify remote control for Jhacvis, through Spotify's Web API (needs Premium + a free developer app).

It controls whichever Spotify app is playing (iPhone, iPad, Mac, speaker) via Spotify Connect; it does not play
audio itself. Sign-in uses the PKCE flow, so there is NO client secret anywhere. Only a Client ID is needed
(SPOTIFY_CLIENT_ID). Tokens live in state/spotify_tokens.json (mode 0600, gitignored) on the Mac.

Safety: the only scopes asked for are read-playback and modify-playback. It cannot touch your library, playlists,
follows or account. Text coming back from Spotify (track and playlist names) is untrusted data.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

HOME = Path(__file__).parent
STATE_DIR = HOME / "state"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = "user-read-playback-state user-modify-playback-state user-read-currently-playing streaming"  # streaming = lets this page play audio itself
URI_RE = re.compile(r"^spotify:(track|album|playlist|artist|episode|show):[A-Za-z0-9]{22}$")
DEVICE_RE = re.compile(r"^[A-Za-z0-9]{10,64}$")
KINDS = ("track", "album", "playlist", "artist")
LOGIN_TTL = 600  # seconds a started sign-in stays valid

_pending: dict[str, dict] = {}  # state -> {verifier, t}: single-use, in memory only


class SpotifyError(Exception):
    """A short, user-safe message. Never contains tokens. `code` is set for cases the caller can act on."""

    def __init__(self, msg: str, code: str | None = None):
        super().__init__(msg)
        self.code = code


_web_device: str | None = None  # the Jhacvis page's own player, when one is open: used when no other app is awake


def web_device() -> str | None:
    return _web_device


def set_web_device(did: str | None) -> None:
    global _web_device
    if did is not None and not DEVICE_RE.match(str(did)):
        raise SpotifyError("unknown device")
    _web_device = did


def client_id() -> str:
    return os.environ.get("SPOTIFY_CLIENT_ID", "").strip()


def redirect_uri(port: int) -> str:
    return f"http://127.0.0.1:{port}/api/spotify/callback"  # Spotify allows loopback IPs, not "localhost"


def _tokfile() -> Path:
    return STATE_DIR / "spotify_tokens.json"


def _save(tok: dict) -> None:
    f = _tokfile()
    f.parent.mkdir(exist_ok=True)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(tok, fh)


def _load() -> dict | None:
    try:
        t = json.loads(_tokfile().read_text())
        return t if t.get("refresh_token") else None
    except (OSError, ValueError):
        return None


def status() -> dict:
    t = _load()
    return {"configured": bool(client_id()), "connected": t is not None,
            "player": bool(t) and "streaming" in str(t.get("scope", "")).split()}  # False = connected before the in-page player existed


def page_token() -> dict:
    """A fresh access token for the Jhacvis page's own player (the Web Playback SDK needs it in the browser).
    It is the same playback-only token the server uses, short lived, and only handed to a signed-in admin."""
    t = _load()
    if not t or "streaming" not in str(t.get("scope", "")).split():
        raise SpotifyError("Connect Spotify again on the Mac once to enable playing inside this page.", "NEEDS_RECONNECT")
    tok = _access_token()
    t = _load() or t
    return {"token": tok, "expires_in": max(30, int(t.get("expires_at", 0) - time.time()))}


def logout() -> None:
    _tokfile().unlink(missing_ok=True)


# ---------------------------------------------------------------- sign-in (PKCE)
def begin_login(port: int) -> str:
    """URL to open on the Mac. Raises SpotifyError if no Client ID is set."""
    cid = client_id()
    if not cid:
        raise SpotifyError("SPOTIFY_CLIENT_ID is not set (create a free app at developer.spotify.com)")
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v["t"] > LOGIN_TTL]:
        _pending.pop(k, None)
    verifier = secrets.token_urlsafe(64)[:96]
    state = secrets.token_urlsafe(24)
    _pending[state] = {"verifier": verifier, "t": now}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return AUTH_URL + "?" + urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": redirect_uri(port), "scope": SCOPES,
        "state": state, "code_challenge_method": "S256", "code_challenge": challenge})


def _token_request(data: dict) -> dict:
    import httpx
    try:
        r = httpx.post(TOKEN_URL, data=data, timeout=20)
    except httpx.HTTPError as e:
        raise SpotifyError(f"could not reach Spotify ({type(e).__name__})") from None
    if r.status_code != 200:
        raise SpotifyError(f"Spotify sign-in failed (HTTP {r.status_code})")
    return r.json()


def finish_login(code: str, state: str, port: int) -> None:
    """Called by the redirect. The state must be one we issued, recently, and is consumed on first use."""
    entry = _pending.pop(state or "", None)
    if not entry or time.time() - entry["t"] > LOGIN_TTL:
        raise SpotifyError("This sign-in link is not valid or has expired. Start again from Jhacvis.")
    tok = _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(port),
                          "client_id": client_id(), "code_verifier": entry["verifier"]})
    _save({"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token", ""),
           "expires_at": time.time() + int(tok.get("expires_in", 3600)), "scope": tok.get("scope", "")})


def _access_token() -> str:
    t = _load()
    if not t:
        raise SpotifyError("Spotify is not connected. Connect it on the Mac first.")
    if t.get("expires_at", 0) - 60 > time.time() and t.get("access_token"):
        return t["access_token"]
    try:
        new = _token_request({"grant_type": "refresh_token", "refresh_token": t["refresh_token"],
                              "client_id": client_id()})
    except SpotifyError:
        raise SpotifyError("Spotify sign-in expired. Connect it again on the Mac.") from None
    t.update(access_token=new["access_token"], expires_at=time.time() + int(new.get("expires_in", 3600)))
    if new.get("refresh_token"):
        t["refresh_token"] = new["refresh_token"]
    _save(t)
    return t["access_token"]


# ---------------------------------------------------------------- API calls
def _api(method: str, path: str, params: dict | None = None, body: dict | None = None):
    import httpx
    try:
        r = httpx.request(method, API + path, params=params, json=body, timeout=20,
                          headers={"Authorization": f"Bearer {_access_token()}"})
    except httpx.HTTPError as e:
        raise SpotifyError(f"could not reach Spotify ({type(e).__name__})") from None
    if r.status_code in (200, 201, 202):
        try:
            return r.json()
        except ValueError:
            return None
    if r.status_code == 204:
        return None
    try:
        err = r.json().get("error", {})
    except ValueError:
        err = {}
    reason = str(err.get("reason", "")).upper() if isinstance(err, dict) else ""
    if r.status_code == 404 and reason == "NO_ACTIVE_DEVICE":
        raise SpotifyError("No active Spotify device. Open Spotify on your phone, iPad or Mac and start a song, then try again.", "NO_ACTIVE_DEVICE")
    if r.status_code == 403 and reason == "PREMIUM_REQUIRED":
        raise SpotifyError("Spotify Premium is required for playback control.")
    if r.status_code == 401:
        raise SpotifyError("Spotify sign-in expired. Connect it again on the Mac.")
    if r.status_code == 403:
        raise SpotifyError("Spotify refused this (403). In development mode the account must belong to the app owner.")
    if r.status_code == 429:
        raise SpotifyError("Spotify rate limit reached. Try again in a moment.")
    raise SpotifyError(f"Spotify error (HTTP {r.status_code})")


def _device(d: dict | None) -> dict | None:
    if not d:
        return None
    return {"id": d.get("id"), "name": d.get("name"), "type": d.get("type"), "active": d.get("is_active"),
            "volume": d.get("volume_percent"), "supports_volume": d.get("supports_volume", True)}


def playback() -> dict | None:
    """Current playback on any device, or None when nothing is active."""
    d = _api("GET", "/me/player", params={"additional_types": "track,episode"})
    if not d:
        return None
    item = d.get("item") or {}
    imgs = ((item.get("album") or {}).get("images") or (item.get("images") or []))
    art = next((i["url"] for i in imgs if str(i.get("url", "")).startswith("https://i.scdn.co/")), None)
    artists = ", ".join(a.get("name", "") for a in item.get("artists", []) if a.get("name")) or (item.get("show") or {}).get("name", "")
    return {"playing": bool(d.get("is_playing")), "track": item.get("name") or "(nothing)", "artists": artists,
            "album": (item.get("album") or {}).get("name", ""), "art": art, "progress_ms": d.get("progress_ms") or 0,
            "duration_ms": item.get("duration_ms") or 0, "uri": item.get("uri"), "device": _device(d.get("device"))}


def devices() -> list[dict]:
    d = _api("GET", "/me/player/devices") or {}
    return [_device(x) for x in d.get("devices", [])]


def search(query: str, kind: str = "track") -> list[dict]:
    kind = kind if kind in KINDS else "track"
    q = " ".join(str(query).split())[:100]
    if not q:
        raise SpotifyError("empty search")
    d = _api("GET", "/search", params={"q": q, "type": kind, "limit": 5}) or {}
    out = []
    for it in (d.get(kind + "s") or {}).get("items", []) or []:
        if not it:
            continue
        who = ", ".join(a.get("name", "") for a in it.get("artists", [])) or (it.get("owner") or {}).get("display_name", "")
        out.append({"name": it.get("name"), "by": who, "uri": it.get("uri"), "kind": kind})
    return out


def control(action: str, value=None, device_id: str | None = None) -> str:
    """play (optional uri) | pause | next | previous | volume (0-100) | transfer (device id).
    device_id targets one device. With none given, the active device is used; if nothing is awake and the Jhacvis page
    has its own player open, that player is used instead."""
    dev = device_id if device_id and DEVICE_RE.match(str(device_id)) else None
    try:
        return _control(action, value, dev)
    except SpotifyError as e:
        if e.code == "NO_ACTIVE_DEVICE" and dev is None and _web_device and action != "transfer":
            return _control(action, value, _web_device)
        raise


def _control(action: str, value, dev: str | None) -> str:
    dp = {"device_id": dev} if dev else None
    if action == "play":
        body = None
        if value:
            if not URI_RE.match(str(value)):
                raise SpotifyError("that is not a valid Spotify link")
            body = {"uris": [value]} if str(value).split(":")[1] in ("track", "episode") else {"context_uri": value}
        _api("PUT", "/me/player/play", params=dp, body=body)
        return "playing"
    if action == "pause":
        _api("PUT", "/me/player/pause", params=dp)
        return "paused"
    if action == "next":
        _api("POST", "/me/player/next", params=dp)
        return "skipped to the next track"
    if action == "previous":
        _api("POST", "/me/player/previous", params=dp)
        return "went back"
    if action == "volume":
        try:
            level = max(0, min(100, int(value)))
        except (TypeError, ValueError):
            raise SpotifyError("volume must be a number from 0 to 100") from None
        _api("PUT", "/me/player/volume", params={"volume_percent": level, **(dp or {})})
        return f"volume set to {level}"
    if action == "transfer":
        if not DEVICE_RE.match(str(value or "")):
            raise SpotifyError("unknown device")
        _api("PUT", "/me/player", body={"device_ids": [value], "play": True})
        return "moved playback to that device"
    raise SpotifyError("unknown action")
