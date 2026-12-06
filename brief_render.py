"""Built-in morning-brief renderer: brief markdown in, one calm single-file HTML page out.

No browser, no shell, no file-writing tool calls: Jhacvis just calls the `render_brief` tool with the finished
text, so building the brief never needs an approval. Everything is HTML-escaped; the page has no scripts.

Expected markdown (what proactive.py and the agent already write):
  **One-line headline**
  **Calendar**   - bullet ...        (any number of **Section** blocks, with bullets or short paragraphs)
  **Unavailable:** a source that could not be read
  **Top 3 for today**   1. ... 2. ... 3. ...
"""
import base64
import html
import math
import re
from datetime import datetime
from pathlib import Path

HOME = Path(__file__).parent
BRIEFS = HOME / "briefs"
OUT = HOME / "out"
FONT = HOME / "assets" / "fraunces-latin-600-normal.woff2"
NAME = "Sir Ace"


def _clean(s: str) -> str:
    return re.sub(r"^#{1,4}\s*|\*\*|:$", "", s.strip()).strip().rstrip(":").strip()


def parse(md: str) -> dict:
    out = {"headline": "", "sections": []}
    cur = None
    for raw in md.replace("\r", "").split("\n"):
        l = raw.strip()
        if not l:
            continue
        m = re.match(r"^\*\*([^*]+?):\*\*\s*(.+)$", l)                 # **Unavailable:** text
        h = re.match(r"^#{1,4}\s+(.*)$", l) or re.match(r"^\*\*([^*]+?)\*\*:?$", l)
        if m:
            cur = {"title": _clean(m[1]), "items": [], "kind": "list"}
            cur["items"].append(m[2])
            out["sections"].append(cur)
        elif h:
            title = _clean(h[1])
            if not out["headline"] and not out["sections"]:
                out["headline"] = title
                cur = None
            else:
                cur = {"title": title, "items": [], "kind": "list"}
                out["sections"].append(cur)
        else:
            item = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", l)
            if cur is None:
                if not out["headline"]:
                    out["headline"] = _clean(item)
                    continue
                cur = {"title": "Notes", "items": [], "kind": "list"}
                out["sections"].append(cur)
            cur["items"].append(item)
    for s in out["sections"]:
        t = s["title"].lower()
        s["kind"] = "top" if "top 3" in t or "top three" in t else \
            "note" if t.startswith(("unavailable", "couldn", "not checked")) else "list"
    return out


def _inline(s: str) -> str:
    s = html.escape(s, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return re.sub(r"\[([^\]]{1,80})\]\((https://[^)\s\"'<>]{1,500})\)",             # https links only
                  r'<a href="\2" target="_blank" rel="noopener noreferrer">\1</a>', s)


def _terrain(peaks: int) -> str:
    """The day drawn as hills: one peak per calendar item (a quiet day is a gentle meadow)."""
    n = max(0, min(peaks, 7))
    W, H = 720, 220

    def ridge(base, amp, seed, col, op):
        pts = []
        for x in range(0, W + 1, 12):
            t = x / W
            y = base - amp * (0.35 + 0.3 * math.sin(t * 5 + seed)) - amp * 0.2 * math.sin(t * 11 + seed * 2)
            for k in range(n):                                   # a bump for each event, spread over the day
                c = (k + 1) / (n + 1)
                y -= amp * 0.9 * math.exp(-((t - c) / 0.07) ** 2) * (0.6 + 0.4 * ((k * 7 + seed) % 3) / 2)
            pts.append((x, y))
        d = "M0,%d " % H + " ".join("L%.0f,%.1f" % p for p in pts) + " L%d,%d Z" % (W, H)
        return f'<path d="{d}" fill="{col}" opacity="{op}"/>'

    sun = '<circle cx="610" cy="58" r="26" fill="#f3b562"/><circle cx="610" cy="58" r="40" fill="#f3b562" opacity=".22"/>'
    return (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Your day as terrain: {n} events" preserveAspectRatio="xMidYMax slice">'
            f'{sun}{ridge(150, 60, 1.2, "#cfa98a", .55)}{ridge(175, 50, 3.1, "#a8b89a", .8)}{ridge(205, 38, 5.3, "#6f8f78", 1)}</svg>')


def _greeting(now: datetime) -> str:
    return "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 18 else "Good evening"


def render(md: str, now: datetime | None = None) -> str:
    now = now or datetime.now()
    p = parse(md)
    cal = next((s for s in p["sections"] if "calendar" in s["title"].lower() or "schedule" in s["title"].lower()), None)
    peaks = len(cal["items"]) if cal else 0
    font = ""
    if FONT.exists():
        font = ("@font-face{font-family:Fraunces;font-weight:600;src:url(data:font/woff2;base64,"
                + base64.b64encode(FONT.read_bytes()).decode() + ") format('woff2')}")
    cards = []
    for s in p["sections"]:
        if s["kind"] == "top":
            body = "<ol>" + "".join(f"<li>{_inline(i)}</li>" for i in s["items"]) + "</ol>"
            cards.append(f'<section class="card top"><h2>{html.escape(s["title"])}</h2>{body}</section>')
        elif s["kind"] == "note":
            cards.append(f'<section class="card note"><h2>{html.escape(s["title"])}</h2>'
                         + "".join(f"<p>{_inline(i)}</p>" for i in s["items"]) + "</section>")
        else:
            body = "<ul>" + "".join(f"<li>{_inline(i)}</li>" for i in s["items"]) + "</ul>"
            cards.append(f'<section class="card"><h2>{html.escape(s["title"])}</h2>{body}</section>')
    top = [c for c in cards if 'class="card top"' in c]
    rest = [c for c in cards if 'class="card top"' not in c]
    css = font + """
:root{--bg:#fbf5ea;--ink:#2b2622;--mute:#7d7166;--card:#fffdf8;--line:#eadfcc;--acc:#c4623b;--ok:#5d7f68}
@media(prefers-color-scheme:dark){:root{--bg:#1d1a17;--ink:#f1e9dc;--mute:#a69a8c;--card:#26221e;--line:#3a342d;--acc:#e5895f;--ok:#8fb59b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 -apple-system,"Segoe UI",sans-serif;-webkit-text-size-adjust:100%}
.hero{position:relative;overflow:hidden;padding:max(28px,env(safe-area-inset-top)) 22px 0;background:linear-gradient(#f7e3c8,var(--bg) 85%)}
@media(prefers-color-scheme:dark){.hero{background:linear-gradient(#3a2a22,var(--bg) 85%)}}
.wrap{max-width:720px;margin:0 auto}.hero .wrap{position:relative}
.kicker{font:600 12px/1 -apple-system,sans-serif;letter-spacing:.16em;text-transform:uppercase;color:var(--mute)}
h1{font:600 clamp(26px,6vw,38px)/1.18 Fraunces,Georgia,serif;margin:10px 0 0;max-width:20ch;position:relative;z-index:1}
.hello{margin:12px 0 0;color:var(--mute);position:relative;z-index:1}
.hero svg{display:block;width:100%;height:auto;margin-top:-30px;-webkit-mask-image:linear-gradient(90deg,transparent,#000 14%,#000 86%,transparent);mask-image:linear-gradient(90deg,transparent,#000 14%,#000 86%,transparent)}
main{padding:6px 18px 40px}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:16px 18px;margin:14px 0;box-shadow:0 1px 0 rgba(0,0,0,.03)}
.card h2{font:600 13px/1 -apple-system,sans-serif;letter-spacing:.14em;text-transform:uppercase;color:var(--acc);margin:0 0 10px}
.card ul,.card ol{margin:0;padding-left:20px}.card li{margin:7px 0}.card p{margin:6px 0}
.top{border-color:var(--acc);box-shadow:0 8px 28px -14px var(--acc)}.top h2{color:var(--acc)}.top li{font-weight:500}
.note{background:transparent;border-style:dashed}.note h2{color:var(--mute)}
a{color:var(--acc)}code{font:13px ui-monospace,Menlo,monospace;background:var(--line);padding:1px 6px;border-radius:6px}
footer{text-align:center;color:var(--mute);font-size:12px;padding:0 0 28px}
"""
    date = now.strftime("%A, %-d %B %Y")
    head = html.escape(p["headline"] or "Your day at a glance")
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="color-scheme" content="light dark"><title>Morning brief · {html.escape(date)}</title><style>{css}</style></head><body>'
            f'<header class="hero"><div class="wrap"><div class="kicker">{html.escape(date)}</div><h1>{head}</h1>'
            f'<p class="hello">{_greeting(now)}, {NAME}.</p></div><div class="wrap">{_terrain(peaks)}</div></header>'
            f'<main class="wrap">{"".join(top)}{"".join(rest)}</main><footer>Built by J.H.A.C.V.I.S</footer></body></html>')


def save(md: str, now: datetime | None = None) -> Path:
    """Save the brief text (briefs/YYYY-MM-DD.md) and its page (out/brief.html)."""
    now = now or datetime.now()
    BRIEFS.mkdir(exist_ok=True)
    OUT.mkdir(exist_ok=True)
    md = md.strip() + "\n"
    path = BRIEFS / f"{now:%Y-%m-%d}.md"
    path.write_text(md)
    (OUT / "brief.html").write_text(render(md, now))
    return path


def latest_html() -> str:
    files = sorted(f for f in BRIEFS.glob("????-??-??.md")) if BRIEFS.exists() else []
    if not files:
        return render("**No brief yet**\n\n**Notes**\n- Ask Jhacvis for your morning brief.\n")
    f = files[-1]
    return render(f.read_text(), datetime.strptime(f.stem, "%Y-%m-%d").replace(hour=8))
