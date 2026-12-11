#!/usr/bin/env python3
"""Zero-token Discord alerts: a Mac notification and an Alerts-panel entry for each NEW message that mentions you or replies to you
in the servers your Jhacvis bot is in. Runs every 2 minutes from launchd (com.jhacvis.discord). READ-ONLY, no Claude tokens.
Muted (the bell) or quiet hours: the alert still lands in the panel, silently."""
import json
import sys
import time
from pathlib import Path

import discord_api as dc
import slack_watch

HOME = Path(__file__).parent
STATE = HOME / "state"
CURSORS = STATE / "discord_cursors.json"      # channel id -> last message id seen (the first run only sets the baseline)
OK_FILE = STATE / "discord_watch_ok"
ALERTS = slack_watch.ALERTS                   # the same in-app inbox the Slack watcher fills


def alert_for(m: dict, guild: str, gid: str, chan: dict) -> dict:
    mid = m["id"]
    return {"id": "d" + mid, "from": dc.author(m), "where": f"Discord #{chan['name']}", "summary": dc.plain(m, 240), "t": str(dc.when(m) or time.time()),
            "src": "discord", "guild": guild, "gid": gid, "cid": chan["id"], "mid": mid, "url": dc.link(gid, chan["id"], mid)}


def scan(me: str, cursors: dict, first_run: bool) -> tuple[list[dict], dict]:
    """New mentions/replies since the cursors. Pure apart from the Discord reads; returns (alerts oldest first, new cursors)."""
    out, new = [], dict(cursors)
    for g in dc.guilds():
        try:
            chans = dc.channels(g["id"])
        except dc.DiscordError:
            continue
        for c in chans:
            cid = c["id"]
            try:
                if cid not in new:                                   # a channel we have not seen: baseline, no flood
                    last = dc.messages(cid, limit=1)
                    new[cid] = last[0]["id"] if last else "0"
                    continue
                msgs = dc.messages(cid, after=new[cid], limit=50)
            except dc.DiscordError:
                continue
            if not msgs:
                continue
            ordered = sorted(msgs, key=lambda m: int(m["id"]))
            new[cid] = ordered[-1]["id"]
            if first_run:
                continue
            out += [alert_for(m, g["name"], g["id"], c) for m in ordered if dc.is_for(m, me)]
    return out, new


def main() -> int:
    if not dc.configured():
        print("discord_watch: no DISCORD_BOT_TOKEN; nothing to do")
        return 0
    STATE.mkdir(exist_ok=True)
    try:
        me = dc.owner_id()
        cursors = json.loads(CURSORS.read_text()) if CURSORS.exists() else None
        found, cursors = scan(me, cursors or {}, first_run=cursors is None)
    except dc.DiscordError as e:
        print(f"discord_watch: {e}", file=sys.stderr)
        return 1
    CURSORS.write_text(json.dumps(cursors))
    CURSORS.chmod(0o600)
    OK_FILE.write_text(str(time.time()))
    if not found:
        return 0
    try:
        inbox = json.loads(ALERTS.read_text())
    except (OSError, ValueError):
        inbox = []
    have = {a.get("id") for a in inbox}
    fresh = [a for a in found if a["id"] not in have]
    ALERTS.write_text(json.dumps((inbox + fresh)[-50:]))
    ALERTS.chmod(0o600)
    if slack_watch.is_muted() or slack_watch.in_quiet_hours():
        print(f"discord_watch: {len(fresh)} new, muted/quiet so not notified")
        return 0
    for a in fresh[:3]:
        slack_watch.notify(f"{a['from']} · {a['where']}", a["summary"] or "(no text)")
    print(f"discord_watch: {len(fresh)} new")
    return 0


if __name__ == "__main__":
    sys.exit(main())
