#!/usr/bin/env python3
"""Zero-token Slack alerts: a Mac notification for each NEW direct message or @mention.

Runs every minute from launchd (com.jhacvis.slack). It talks to Slack directly with YOUR Slack user token, so it
uses no Claude tokens at all. READ-ONLY: it never posts, reacts or marks anything as read.

Setup (once): create a Slack app under your account with the user scopes `search:read` (and `users:read`), install
it, and save the user token (starts with xoxp-) in state/slack_token (chmod 600, gitignored) or SLACK_USER_TOKEN.
Mute: state/mute.json {"until": <epoch>} (the web UI button writes it). Quiet hours 22:00-07:00 also stay silent.
"""
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

HOME = Path(__file__).parent
STATE = HOME / "state"
TOKEN_FILE = STATE / "slack_token"
SEEN = STATE / "slack_seen.json"
MUTE = STATE / "mute.json"
QUIET = (22, 7)
KEEP_SEEN = 400
OK_FILE = STATE / "slack_watch_ok"  # touched after every successful run: proof the direct watcher is working
ALERTS = STATE / "jhacvis_alerts.json"  # in-app alert inbox read by the web UI (same file proactive.py writes)
WATCH_CHANNELS = [("triage-greendot-product-bugs", "C06MUCLE0H1")]  # every new message here alerts, like DMs/mentions


def load_token() -> str:
    t = os.environ.get("SLACK_USER_TOKEN", "").strip()
    if not t and TOKEN_FILE.exists():  # lines starting with # are comments (the file ships with a hint)
        t = next((l.strip() for l in TOKEN_FILE.read_text().splitlines() if l.strip() and not l.lstrip().startswith("#")), "")
    return t


def healthy(max_age: float = 600, now: float | None = None, path: Path = OK_FILE) -> bool:
    """True when a token is set AND the direct watcher succeeded within max_age seconds. While this is true the slower
    Claude check in proactive.py stays off: Claude is only the fallback for when the direct watcher is missing or failing."""
    if not load_token():
        return False
    try:
        return (now or time.time()) - float(path.read_text()) <= max_age
    except (OSError, ValueError):
        return False


def is_muted(now: float | None = None, path: Path = MUTE) -> bool:
    try:
        return float(json.loads(path.read_text()).get("until", 0)) > (now or time.time())
    except Exception:
        return False


def in_quiet_hours(now: datetime | None = None) -> bool:
    h = (now or datetime.now()).hour
    return h >= QUIET[0] or h < QUIET[1]


def new_items(matches: list[dict], seen: set[str], me: str) -> list[dict]:
    """Messages not yet notified and not written by me, oldest first."""
    out = [m for m in matches if m.get("ts") and m["ts"] not in seen and m.get("user") != me]
    return sorted(out, key=lambda m: float(m["ts"]))


def _ssl_context() -> ssl.SSLContext:
    """python.org builds on macOS ship without root certificates, so use certifi's bundle when it is installed."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def api(method: str, token: str, **params) -> dict:
    req = urllib.request.Request(f"https://slack.com/api/{method}", data=urllib.parse.urlencode(params).encode(),
                                 headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=20, context=_ssl_context()) as r:
        data = json.loads(r.read())
    if not data.get("ok"):
        raise RuntimeError(f"slack {method}: {data.get('error')}")
    return data


def notify(title: str, body: str) -> None:
    clean = lambda s: s.replace("\\", " ").replace('"', "'").replace("\n", " ")
    subprocess.run(["osascript", "-e", f'display notification "{clean(body)[:200]}" with title "{clean(title)[:80]}"'])
    try:
        import push
        push.send(title, body)   # the same alert on phones/iPads that turned it on; never raises
    except Exception:
        pass


def main() -> int:
    token = load_token()
    if not token:
        print("slack_watch: no token (state/slack_token or SLACK_USER_TOKEN); nothing to do")
        return 0
    STATE.mkdir(exist_ok=True)
    seen = set(json.loads(SEEN.read_text())) if SEEN.exists() else None
    first_run = seen is None
    seen = seen or set()
    me = api("auth.test", token)["user_id"]
    day = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    found: dict[str, dict] = {}
    queries = [(f"is:dm after:{day}", "DM"), (f"<@{me}> after:{day}", "mention")]
    queries += [(f"in:<#{cid}> after:{day}", f"#{name}") for name, cid in WATCH_CHANNELS]
    for q, kind in queries:
        res = api("search.messages", token, query=q, sort="timestamp", sort_dir="desc", count=20)
        for m in res.get("messages", {}).get("matches", []):
            m["_kind"] = kind
            found.setdefault(m["ts"], m)
    OK_FILE.write_text(str(time.time()))  # the API answered: the direct watcher is healthy
    fresh = new_items(list(found.values()), seen, me)
    seen.update(m["ts"] for m in fresh)
    SEEN.write_text(json.dumps(sorted(seen)[-KEEP_SEEN:]))
    SEEN.chmod(0o600)
    if first_run:
        print(f"slack_watch: first run, remembered {len(fresh)} existing messages without notifying")
        return 0
    if is_muted() or in_quiet_hours():
        print(f"slack_watch: {len(fresh)} new, muted/quiet so not notified")
        return 0
    try:
        inbox = json.loads(ALERTS.read_text())
    except Exception:
        inbox = []
    for m in fresh[-5:]:  # never flood: at most 5 per minute
        who = m.get("username") or m.get("user") or "someone"
        k = m["_kind"]
        where = k if k == "DM" or k.startswith("#") else f"#{m.get('channel', {}).get('name', 'channel')}"
        label = "DM" if k == "DM" else f"mention in {where}" if k == "mention" else where
        notify(f"Slack {label} from {who}", m.get("text", ""))
        inbox.append({"id": str(m["ts"]), "from": str(who)[:60], "where": where[:80],
                      "summary": " ".join(m.get("text", "").split())[:200], "t": time.time()})
    if fresh:
        ALERTS.write_text(json.dumps(inbox[-50:]))
        ALERTS.chmod(0o600)
    print(f"slack_watch: {len(fresh)} new")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # unattended: log and try again next minute
        print("slack_watch error:", e, file=sys.stderr)
        sys.exit(0)
