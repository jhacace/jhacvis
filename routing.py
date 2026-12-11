"""Directions inside Jhacvis, free and with no keys: street-by-street turns drawn from OpenStreetMap data.

  place name  -> coordinates : Nominatim (OpenStreetMap's geocoder)
  coordinates -> turn list   : the public OSRM router (OpenStreetMap roads)

Google offers no keyless way to read routes into Jhacvis, so this is Jhacvis's own directions. It has NO live traffic: times are
free-flow estimates. For live traffic, open the same destination in Google Maps (the panel has a button).
Both services are public demo servers meant for light personal use, so requests are rate-limited and cached here.
Your starting point and the destination text are sent to them.
"""
import threading
import time
from collections import OrderedDict

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OSRM = "https://router.project-osrm.org/route/v1/driving"
UA = "Jhacvis/1.0 (personal assistant, low volume)"  # OSM asks every client to identify itself
MIN_GAP = 1.1  # seconds between geocoder calls (Nominatim's limit is 1 per second)
MAX_STEPS = 60

_lock = threading.Lock()
_last_call = [0.0]
_cache: "OrderedDict[str, dict]" = OrderedDict()


class RouteError(Exception):
    """A short, user-safe message."""


class PlaceNotFound(RouteError):
    """The geocoder knows no such place (as opposed to the service being down)."""


_ABBR = {"bgc": "Bonifacio Global City", "qc": "Quezon City", "cdo": "Cagayan de Oro", "naia": "Ninoy Aquino International Airport",
         "moa": "Mall of Asia", "mnl": "Manila"}


def _variants(q: str) -> list[str]:
    """The text as typed first, then friendlier spellings of it: abbreviations expanded (BGC), a leading "The" dropped, and
    Center/Centre swapped (OpenStreetMap often uses the British spelling). At most five, so a miss stays quick."""
    import re
    def expand(t):
        return re.sub(r"\b([A-Za-z]{2,4})\b", lambda m: _ABBR.get(m.group(1).lower(), m.group(1)), t)
    def the(t):
        return re.sub(r"^\s*the\s+", "", t, flags=re.I)
    def swap(t):
        return re.sub(r"\bcent(er|re)\b", lambda m: "centre" if m.group(1).lower() == "er" else "center", t, flags=re.I)
    e = the(expand(q))
    out = []
    for v in (q, e, swap(e), swap(the(q)), the(q), swap(q)):
        v = " ".join(v.split())
        if v and v.lower() not in [x.lower() for x in out]:
            out.append(v)
    return out[:5]


def _get(url: str, params: dict | None = None) -> object:
    import httpx
    try:
        r = httpx.get(url, params=params, headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=20)
    except httpx.HTTPError as e:
        raise RouteError(f"could not reach the map service ({type(e).__name__})") from None
    if r.status_code == 429:
        raise RouteError("the free map service is busy; try again in a minute")
    if r.status_code != 200:
        raise RouteError(f"the map service answered HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError:
        raise RouteError("unreadable answer from the map service") from None


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    from math import asin, cos, radians, sin, sqrt
    dl, dn = radians(b[0] - a[0]), radians(b[1] - a[1])
    return 12742 * asin(sqrt(sin(dl / 2) ** 2 + cos(radians(a[0])) * cos(radians(b[0])) * sin(dn / 2) ** 2))


_COORD = __import__("re").compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
_rev_cache: "OrderedDict[str, str]" = OrderedDict()


def reverse(lat: float, lon: float) -> str:
    """Coordinates -> a short place name ("Midtown, New York"). Cached by ~100 m; never faster than the geocoder allows."""
    key = f"{lat:.3f},{lon:.3f}"
    if key in _rev_cache:
        return _rev_cache[key]
    with _lock:
        wait = MIN_GAP - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        data = _get("https://nominatim.openstreetmap.org/reverse", {"lat": f"{lat:.5f}", "lon": f"{lon:.5f}", "format": "jsonv2", "zoom": 14})
    a = (data.get("address") or {}) if isinstance(data, dict) else {}
    parts = [a.get(k) for k in ("suburb", "neighbourhood", "city_district")][:1] + [a.get(k) for k in ("city", "town", "village", "county")][:4]
    place = ", ".join(dict.fromkeys(x for x in parts if x)) + (f", {a['state']}" if a.get("state") else "") or str(data.get("display_name", ""))[:80]
    _rev_cache[key] = place
    while len(_rev_cache) > 100:
        _rev_cache.popitem(last=False)
    return place


def _search(q: str, limit: int, near=None, bias=None) -> list[dict]:
    """Raw geocoder hits for the first spelling of q that it knows (see _variants). `near` = only inside a ~15 km box
    (closest first). `bias` = look around that point first (a ~65 km box), and only if nothing is there search the whole
    world, so "Finance Centre" means the one in your area, not one in Germany."""
    def ask(text: str, **extra) -> list:
        with _lock:
            wait = MIN_GAP - (time.time() - _last_call[0])
            if wait > 0:
                time.sleep(wait)
            _last_call[0] = time.time()
            d = _get(NOMINATIM, {"q": text, "format": "jsonv2", "limit": limit, **extra})
        return d if isinstance(d, list) else []
    data: list = []
    if near:
        la, lo = near
        box = {"limit": max(limit, 8), "bounded": 1, "viewbox": f"{lo - .15:.4f},{la + .15:.4f},{lo + .15:.4f},{la - .15:.4f}"}
        for text in _variants(q):
            if (data := ask(text, **box)):
                break
        try:
            data = sorted(data, key=lambda h: _km(near, (float(h["lat"]), float(h["lon"]))))
        except (KeyError, ValueError, TypeError):
            pass
        return data[:limit]
    if bias:
        la, lo = bias
        box = {"bounded": 1, "viewbox": f"{lo - .6:.4f},{la + .6:.4f},{lo + .6:.4f},{la - .6:.4f}"}
        for text in _variants(q)[:3]:                       # around you first (a few spellings), then anywhere
            if (data := ask(text, **box)):
                return data[:limit]
    for text in _variants(q):
        if (data := ask(text)):
            break
    return data[:limit]


def _place(hit: dict, q: str) -> dict:
    try:
        return {"name": str(hit.get("display_name", q))[:160], "lat": float(hit["lat"]), "lon": float(hit["lon"])}
    except (KeyError, ValueError, TypeError):
        raise RouteError("unreadable place from the map service") from None


def search_places(query: str, limit: int = 5, bias: tuple[float, float] | None = None) -> list[dict]:
    """Several candidate places for typed text, for suggestions and "did you mean". [] when nothing matches."""
    q = " ".join(str(query).split())[:120]
    if len(q) < 3:
        return []
    key = "s:" + q.lower() + (f"@{bias[0]:.1f},{bias[1]:.1f}" if bias else "") + f"#{limit}"
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    res = [_place(h, q) for h in _search(q, limit, None, bias)]
    _cache[key] = res
    while len(_cache) > 80:
        _cache.popitem(last=False)
    return res


def geocode(query: str, near: tuple[float, float] | None = None, bias: tuple[float, float] | None = None) -> dict:
    """Place text -> {'name','lat','lon'}. Cached, and never faster than the geocoder allows.
    With `near`, only places in a box of about 15 km around that point count, and the closest one wins ("gas station near me")."""
    q = " ".join(str(query).split())[:120]
    if not q:
        raise RouteError("where to?")
    if (m := _COORD.match(q)):  # "40.7580,-73.9855": the user's own position, no lookup needed
        la, lo = float(m.group(1)), float(m.group(2))
        if -90 <= la <= 90 and -180 <= lo <= 180:
            return {"name": f"{la:.4f}, {lo:.4f}", "lat": la, "lon": lo}
    key = q.lower() + (f"@{near[0]:.2f},{near[1]:.2f}" if near else "") + (f"~{bias[0]:.1f},{bias[1]:.1f}" if bias and not near else "")
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    hits = _search(q, 1, near, bias)
    if not hits:
        raise PlaceNotFound(f"I could not find “{q}” near you." if near else f"I could not find “{q}”. Try adding the city.")
    res = _place(hits[0], q)
    _cache[key] = res
    while len(_cache) > 80:
        _cache.popitem(last=False)
    return res


def describe(step: dict) -> str:
    """One OSRM step -> a plain instruction like 'Turn left onto Main Street'."""
    m = step.get("maneuver") or {}
    t = str(m.get("type", ""))
    mod = str(m.get("modifier") or "").replace("uturn", "around (U-turn)")
    name = str(step.get("name") or "").strip()
    onto = f" onto {name}" if name else ""
    if t == "depart":
        return f"Head out on {name}" if name else "Start driving"
    if t == "arrive":
        side = f" (on your {mod})" if mod in ("left", "right") else ""
        return "Arrive at your destination" + (f" on {name}" if name else "") + side
    if t in ("roundabout", "rotary", "roundabout turn"):
        ex = m.get("exit")
        return f"At the roundabout take exit {ex}{onto}" if ex else f"Enter the roundabout{onto}"
    if t == "exit roundabout":
        return f"Leave the roundabout{onto}"
    if t == "merge":
        return f"Merge {mod}{onto}".replace("  ", " ")
    if t in ("on ramp", "off ramp"):
        return "Take the ramp" + (f" {mod}" if mod else "") + onto
    if t == "fork":
        return f"Keep {mod or 'ahead'} at the fork{onto}"
    if t == "end of road":
        return f"At the end of the road turn {mod}{onto}" if mod else f"Continue{onto}"
    if t in ("continue", "new name") or mod == "straight":
        return "Continue straight" + onto
    return f"Turn {mod}{onto}" if mod else f"Continue{onto}"


def route(frm: tuple[float, float], to: tuple[float, float]) -> dict:
    """(lat, lon) pair to (lat, lon) pair -> distance, time and the street-by-street steps."""
    (la1, lo1), (la2, lo2) = frm, to
    for v in (la1, la2):
        if not -90 <= v <= 90:
            raise RouteError("that location is not valid")
    for v in (lo1, lo2):
        if not -180 <= v <= 180:
            raise RouteError("that location is not valid")
    data = _get(f"{OSRM}/{lo1:.6f},{la1:.6f};{lo2:.6f},{la2:.6f}", {"overview": "full", "geometries": "geojson", "steps": "true", "alternatives": "false"})
    routes = data.get("routes") if isinstance(data, dict) else None
    if not routes:
        raise RouteError("no driving route found between those places")
    r = routes[0]
    steps = []
    for leg in r.get("legs", []):
        for st in leg.get("steps", []):
            loc = (st.get("maneuver") or {}).get("location") or [None, None]
            steps.append({"text": describe(st), "distance_m": round(float(st.get("distance", 0))),
                          "lon": loc[0], "lat": loc[1]})
    pts = ((r.get("geometry") or {}).get("coordinates")) or []
    k = max(1, len(pts) // 1500)                     # keep the drawn line light: at most ~1500 points, always the last one
    path = [[round(c[1], 5), round(c[0], 5)] for c in pts[::k]]
    if pts and path[-1] != [round(pts[-1][1], 5), round(pts[-1][0], 5)]:
        path.append([round(pts[-1][1], 5), round(pts[-1][0], 5)])
    return {"distance_m": round(float(r.get("distance", 0))), "duration_s": round(float(r.get("duration", 0))),
            "steps": steps[:MAX_STEPS], "truncated": len(steps) > MAX_STEPS, "path": path}


_URL = __import__("re").compile(r"https?://[^\s<>\"')]+", __import__("re").I)


def _gmaps_host(host: str, path: str = "") -> bool:
    """Only Google Maps links are ever read or followed: google.<tld>/maps..., maps.app.goo.gl, goo.gl/maps."""
    import re
    host = host.lower().rstrip(".")
    if host == "maps.app.goo.gl":
        return True
    if host in ("goo.gl", "www.goo.gl"):
        return path.startswith("/maps")
    return bool(re.fullmatch(r"(?:www\.|maps\.)?google\.[a-z]{2,3}(?:\.[a-z]{2})?", host)) and (host.startswith("maps.") or path.startswith("/maps"))


def find_gmaps_link(text: str) -> str | None:
    from urllib.parse import urlsplit
    for m in _URL.finditer(str(text)):
        u = urlsplit(m.group(0))
        if _gmaps_host(u.hostname or "", u.path):
            return m.group(0)
    return None


def _coords_in(url: str):
    """Coordinates written in a Google Maps URL: the exact pin (!3d..!4d) first, then the map centre (@lat,lng), then ?q=/ll=/destination=."""
    import re
    from urllib.parse import unquote
    u = unquote(url)
    for pat in (r"!3d(-?\d{1,2}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)",
                r"/@(-?\d{1,2}\.\d+),(-?\d{1,3}\.\d+)",
                r"[?&](?:q|ll|query|destination|daddr|center)=(-?\d{1,2}\.\d+)[, +]+(-?\d{1,3}\.\d+)",
                r"/(?:place|search|dir/[^/]*)/(-?\d{1,2}\.\d+)[, +]+(-?\d{1,3}\.\d+)"):
        m = re.search(pat, u)
        if m:
            la, lo = float(m.group(1)), float(m.group(2))
            if -90 <= la <= 90 and -180 <= lo <= 180:
                return la, lo
    return None


def place_from_link(text: str) -> dict:
    """A Google Maps link the person shared (Share > Copy link) -> {'name','lat','lon'}, read from the link itself. Short links are
    resolved by following the redirect only (never beyond Google Maps hosts); no page is scraped and no search is run."""
    import re
    from urllib.parse import urlsplit, unquote_plus
    import httpx
    url = find_gmaps_link(text)
    if not url:
        raise RouteError("that is not a Google Maps link")
    for _ in range(6):
        c = _coords_in(url)
        u = urlsplit(url)
        if c:
            nm = re.search(r"/maps/place/([^/@?]+)", u.path)
            name = unquote_plus(nm.group(1)).strip() if nm else ""
            if not name or _COORD.match(name):
                name = f"{c[0]:.5f}, {c[1]:.5f}"
            return {"name": name[:120], "lat": c[0], "lon": c[1]}
        if not _gmaps_host(u.hostname or "", u.path):
            break
        try:
            r = httpx.get(url, headers={"User-Agent": UA}, timeout=10, follow_redirects=False)
        except httpx.HTTPError as e:
            raise RouteError(f"could not open that link ({type(e).__name__})") from None
        loc = r.headers.get("location")
        if r.status_code not in (301, 302, 303, 307, 308) or not loc:
            break
        url = str(httpx.URL(url).join(loc))
        h = urlsplit(url)
        if not _gmaps_host(h.hostname or "", h.path) and "consent.google" not in (h.hostname or ""):
            break
    raise RouteError("I could not read a place out of that link. In Google Maps open the place, tap Share, Copy link, and paste that.")


_DMS = __import__("re").compile(r"""(\d{1,3})\s*[°d]\s*(\d{1,2})\s*['′m]\s*(\d{1,2}(?:\.\d+)?)\s*["″s]?\s*([NSEW])""", __import__("re").I)


def parse_coords(text: str):
    """(lat, lon) written in the text: '14.5875, 121.0139' or degrees-minutes-seconds like 14°35'15.0"N 121°00'50.1"E; else None."""
    t = str(text)
    if (m := _COORD.match(t)):
        la, lo = float(m.group(1)), float(m.group(2))
        return (la, lo) if -90 <= la <= 90 and -180 <= lo <= 180 else None
    hits = _DMS.findall(t)
    if len(hits) >= 2:
        vals = {}
        for d, mi, se, h in hits[:2]:
            v = float(d) + float(mi) / 60 + float(se) / 3600
            h = h.upper()
            vals["lat" if h in "NS" else "lon"] = -v if h in "SW" else v
        if "lat" in vals and "lon" in vals and -90 <= vals["lat"] <= 90 and -180 <= vals["lon"] <= 180:
            return vals["lat"], vals["lon"]
    return None


def locate(text: str) -> dict:
    """Anything a person might type to mean a spot -> {'name','lat','lon'}: a Google Maps link (its own pin), coordinates
    (decimal or degrees-minutes-seconds), or a place name / address (free OpenStreetMap search)."""
    if find_gmaps_link(text):
        return place_from_link(text)
    c = parse_coords(text)
    if c:
        return {"name": f"{c[0]:.5f}, {c[1]:.5f}", "lat": c[0], "lon": c[1]}
    return geocode(text)


def similar_places(text: str, bias: tuple[float, float] | None = None, limit: int = 5) -> list[dict]:
    """For an address the map data does not hold whole ("Tireshakk, Valley Fair Town Center, Ortigas Extension, Taytay"): the closest
    things it does know, from the name alone, the street/area part, and the locality, each with its distance from `bias`. The
    person picks; Jhacvis never silently drives to a different branch."""
    parts = [x.strip() for x in str(text).split(",") if x.strip()]
    tries, seen, out = [], set(), []
    for chunk in (parts[1:], parts[-3:], parts[1:3], parts[:1], parts[:2]):
        q = ", ".join(chunk)
        if q and q.lower() not in [t.lower() for t in tries] and q.lower() != str(text).strip().lower():
            tries.append(q)
    for q in tries[:5]:
        try:
            hits = search_places(q, 3, bias)
        except RouteError:
            continue
        for h in hits:
            k = (round(h["lat"], 3), round(h["lon"], 3))
            if k in seen:
                continue
            seen.add(k)
            km = None
            if bias:
                import math
                r = math.radians
                dl, dn = r(h["lat"] - bias[0]), r(h["lon"] - bias[1])
                x = math.sin(dl / 2) ** 2 + math.cos(r(bias[0])) * math.cos(r(h["lat"])) * math.sin(dn / 2) ** 2
                km = round(12742 * math.asin(math.sqrt(x)), 1)
            out.append({**h, "km": km})
    out.sort(key=lambda h: (h["km"] is None, h["km"] or 0))
    return out[:limit]


def directions(destination: str, frm: tuple[float, float] | None = None, from_place: str | None = None, nearby: bool = False) -> dict:
    """Destination text (+ a start: coordinates, or a place name) -> a route with its turn list."""
    if frm is None:
        if not from_place:
            raise RouteError("I need a starting point: allow your location, or type where you are starting from")
        s = geocode(from_place)
        frm = (s["lat"], s["lon"])
    dest = geocode(destination, frm if nearby else None, None if nearby else frm)   # your position only nudges the search toward your area
    out = route(frm, (dest["lat"], dest["lon"]))
    out["destination"] = dest
    out["origin"] = {"lat": frm[0], "lon": frm[1]}
    out["traffic"] = "none: free-flow estimate; open the destination in Google Maps for live traffic"
    return out
