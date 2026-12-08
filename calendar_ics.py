#!/usr/bin/env python3
"""Zero-token calendar: reads your Google Calendar through its private iCal link (no AI, no OAuth, read-only) and
writes state/meetings.json for the Meetings panel and the 10 / 1 minute meeting alerts.

Setup (once): Google Calendar on the web > Settings > your calendar > Integrate calendar > "Secret address in iCal
format". Paste that link into state/calendar_ics (gitignored, chmod 600). Anyone with the link can read the calendar,
so treat it like a password; "Reset" next to it in Google makes the old link stop working.
Runs every minute from launchd (com.jhacvis.calsync). While the link file is empty the AI `meetings` job is used."""
import json
import os
import ssl
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

HOME = Path(__file__).parent
ICS_FILE = HOME / "state" / "calendar_ics"
OUT = HOME / "state" / "meetings.json"


def ics_url() -> str:
    """The link from the env var or state/calendar_ics; lines starting with # are comments."""
    u = os.environ.get("JHACVIS_ICS_URL", "").strip()
    if not u and ICS_FILE.exists():
        u = next((l.strip() for l in ICS_FILE.read_text().splitlines() if l.strip() and not l.lstrip().startswith("#")), "")
    return u if u.startswith("https://") else ""


def fetch(url: str) -> bytes:
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = ssl.create_default_context()
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Jhacvis"}), timeout=20, context=ctx) as r:
        return r.read()


def _declined(comp, owner: str) -> bool:
    """True when the calendar owner declined this event (Google lists attendees with PARTSTAT)."""
    atts = comp.get("ATTENDEE")
    if atts is None:
        return False
    for a in (atts if isinstance(atts, list) else [atts]):
        if str(a).lower().replace("mailto:", "") == owner and str(a.params.get("PARTSTAT", "")).upper() == "DECLINED":
            return True
    return False


def events_between(ics_bytes: bytes, start: datetime, end: datetime) -> list[dict]:
    """Timed, not-cancelled, not-declined events overlapping [start, end), recurring ones expanded, sorted by start."""
    import icalendar
    import recurring_ical_events
    cal = icalendar.Calendar.from_ical(ics_bytes)
    owner = str(cal.get("X-WR-CALNAME", "")).strip().lower()
    out = []
    for ev in recurring_ical_events.of(cal).between(start, end):
        s, e = ev.get("DTSTART").dt, ev.get("DTEND").dt if ev.get("DTEND") else None
        if not isinstance(s, datetime):  # all-day events are dates, not datetimes
            continue
        title = str(ev.get("SUMMARY", "Meeting")).strip() or "Meeting"
        if str(ev.get("STATUS", "")).upper() == "CANCELLED" or title.lower().startswith("focus time") or _declined(ev, owner):
            continue
        if s.tzinfo is None:
            s = s.astimezone()
        if isinstance(e, datetime) and e.tzinfo is None:
            e = e.astimezone()
        out.append({"id": f"{ev.get('UID', title)}_{s.astimezone().strftime('%Y%m%dT%H%M')}"[:80], "title": title[:80],
                    "start": s.astimezone().isoformat(), "end": (e or s).astimezone().isoformat(), "link": ""})
    return sorted(out, key=lambda x: x["start"])[:30]


def main() -> int:
    url = ics_url()
    if not url:
        return 0  # not set up: the AI `meetings` job keeps the file fresh instead
    now = datetime.now().astimezone()
    end = (now + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)  # through the end of tomorrow
    try:
        items = events_between(fetch(url), now, end)
    except Exception as e:  # unattended: keep the last good file, try again next minute
        print(f"calsync: failed ({type(e).__name__}: {str(e)[:80]}), keeping the last snapshot", file=sys.stderr)
        return 0
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"updated": time.time(), "source": "ics", "items": items}))
    OUT.chmod(0o600)
    print(f"calsync: {len(items)} events")
    return 0


if __name__ == "__main__":
    sys.exit(main())
