"""Discord, read-only, through YOUR bot (DISCORD_BOT_TOKEN in ~/.zshenv, or state/discord_token).

A bot sees only the servers it was added to and the channels it can view (the invite asked for View Channels and Read
Message History, nothing else), so it can read but never post. It cannot see anyone's private DMs: Discord gives that to
user accounts only, and automating a user account is against Discord's rules. The token never leaves this Mac.
"""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

import httpx

HOME = Path(__file__).parent
STATE = HOME / "state"
API = "https://discord.com/api/v10"
UA = "DiscordBot (https://github.com/jhacace/jhacvis, 1.0)"
OWNER_FILE = STATE / "discord_owner.json"


class DiscordError(Exception):
    """A short, user-safe message."""


def token() -> str:
    t = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    f = STATE / "discord_token"
    if not t and f.exists():
        t = next((l.strip() for l in f.read_text().splitlines() if l.strip() and not l.lstrip().startswith("#")), "")
    return t


def configured() -> bool:
    return bool(token())


def _get(path: str, params: dict | None = None, tries: int = 3):
    tok = token()
    if not tok:
        raise DiscordError("Discord is not set up (no DISCORD_BOT_TOKEN)")
    for _ in range(tries):
        try:
            r = httpx.get(API + path, params=params, headers={"Authorization": "Bot " + tok, "User-Agent": UA}, timeout=20)
        except httpx.HTTPError as e:
            raise DiscordError(f"could not reach Discord ({type(e).__name__})") from None
        if r.status_code == 429:
            try:
                wait = float(r.json().get("retry_after", 1))
            except (ValueError, KeyError):
                wait = 1.0
            time.sleep(min(wait, 5))
            continue
        if r.status_code == 401:
            raise DiscordError("the Discord bot token is not valid (reset it in the developer portal and update ~/.zshenv)")
        if r.status_code in (403, 404):
            raise DiscordError("no access")                      # a channel the bot cannot view: callers skip it
        if r.status_code != 200:
            raise DiscordError(f"Discord answered HTTP {r.status_code}")
        return r.json()
    raise DiscordError("Discord is busy; try again in a minute")


def owner_id() -> str:
    """Who 'me' is: the owner of the Discord application (you), so mentions of you can be found without asking for an id."""
    try:
        d = json.loads(OWNER_FILE.read_text())
        if d.get("id"):
            return str(d["id"])
    except (OSError, ValueError):
        pass
    app = _get("/oauth2/applications/@me")
    oid = ((app.get("owner") or {}).get("id")) or str((app.get("team") or {}).get("owner_user_id") or "")
    if not oid:
        raise DiscordError("could not tell which Discord account is yours")
    STATE.mkdir(exist_ok=True)
    OWNER_FILE.write_text(json.dumps({"id": oid}))
    OWNER_FILE.chmod(0o600)
    return oid


def guilds() -> list[dict]:
    return [{"id": g["id"], "name": g.get("name", "")} for g in _get("/users/@me/guilds")]


def channels(gid: str) -> list[dict]:
    """Text and announcement channels the bot can see, in the server's order."""
    ch = [c for c in _get(f"/guilds/{gid}/channels") if c.get("type") in (0, 5)]
    ch.sort(key=lambda c: (c.get("position", 0), c.get("name", "")))
    return [{"id": c["id"], "name": c.get("name", ""), "gid": gid} for c in ch]


def messages(cid: str, after: str | None = None, around: str | None = None, limit: int = 50) -> list[dict]:
    """Newest first, as Discord returns them."""
    p = {"limit": max(1, min(100, int(limit)))}
    if after:
        p["after"] = after
    if around:
        p["around"] = around
    return _get(f"/channels/{cid}/messages", p)


def author(m: dict) -> str:
    a = m.get("author") or {}
    return a.get("global_name") or a.get("username") or "someone"


def plain(m: dict, n: int = 400) -> str:
    """Readable text: mentions become @names, attachments are named, markdown links are kept short."""
    t = m.get("content") or ""
    names = {u["id"]: (u.get("global_name") or u.get("username") or "someone") for u in m.get("mentions", [])}
    t = re.sub(r"<@!?(\d+)>", lambda x: "@" + names.get(x.group(1), "someone"), t)
    t = re.sub(r"<#(\d+)>", "#channel", t)
    t = re.sub(r"<@&(\d+)>", "@role", t)
    t = re.sub(r"<a?:(\w+):\d+>", r":\1:", t)
    for a in m.get("attachments", []):
        t += f" [attachment: {a.get('filename', 'file')}]"
    t = " ".join(t.split())
    return t[:n] + ("…" if len(t) > n else "")


def when(m: dict) -> float:
    try:
        return datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError):
        return 0.0


def is_for(m: dict, me: str) -> bool:
    """A message that mentions you, or replies to one of yours."""
    if any(u.get("id") == me for u in m.get("mentions", [])):
        return True
    return ((m.get("referenced_message") or {}).get("author") or {}).get("id") == me and (m.get("author") or {}).get("id") != me


def link(gid: str, cid: str, mid: str) -> str:
    return f"https://discord.com/channels/{gid}/{cid}/{mid}"
