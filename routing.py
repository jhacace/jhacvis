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


def geocode(query: str, near: tuple[float, float] | None = None) -> dict:
    """Place text -> {'name','lat','lon'}. Cached, and never faster than the geocoder allows.
    With `near`, only places in a box of about 15 km around that point count, and the closest one wins ("gas station near me")."""
    q = " ".join(str(query).split())[:120]
    if not q:
        raise RouteError("where to?")
    if (m := _COORD.match(q)):  # "40.7580,-73.9855": the user's own position, no lookup needed
        la, lo = float(m.group(1)), float(m.group(2))
        if -90 <= la <= 90 and -180 <= lo <= 180:
            return {"name": f"{la:.4f}, {lo:.4f}", "lat": la, "lon": lo}
    key = q.lower() + (f"@{near[0]:.2f},{near[1]:.2f}" if near else "")
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    with _lock:
        wait = MIN_GAP - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        prm = {"q": q, "format": "jsonv2", "limit": 1}
        if near:
            la, lo = near
            prm.update({"limit": 8, "bounded": 1, "viewbox": f"{lo - .15:.4f},{la + .15:.4f},{lo + .15:.4f},{la - .15:.4f}"})
        data = _get(NOMINATIM, prm)
    if not isinstance(data, list) or not data:
        raise RouteError(f"I could not find “{q}” near you." if near else f"I could not find “{q}”. Try adding the city.")
    hit = data[0]
    if near:
        try:
            hit = min(data, key=lambda h: _km(near, (float(h["lat"]), float(h["lon"]))))
        except (KeyError, ValueError, TypeError):
            hit = data[0]
    try:
        res = {"name": str(hit.get("display_name", q))[:160], "lat": float(hit["lat"]), "lon": float(hit["lon"])}
    except (KeyError, ValueError, TypeError):
        raise RouteError("unreadable place from the map service") from None
    _cache[key] = res
    while len(_cache) > 50:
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
    data = _get(f"{OSRM}/{lo1:.6f},{la1:.6f};{lo2:.6f},{la2:.6f}", {"overview": "false", "steps": "true", "alternatives": "false"})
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
    return {"distance_m": round(float(r.get("distance", 0))), "duration_s": round(float(r.get("duration", 0))),
            "steps": steps[:MAX_STEPS], "truncated": len(steps) > MAX_STEPS}


def directions(destination: str, frm: tuple[float, float] | None = None, from_place: str | None = None, nearby: bool = False) -> dict:
    """Destination text (+ a start: coordinates, or a place name) -> a route with its turn list."""
    if frm is None:
        if not from_place:
            raise RouteError("I need a starting point: allow your location, or type where you are starting from")
        s = geocode(from_place)
        frm = (s["lat"], s["lon"])
    dest = geocode(destination, frm if nearby else None)
    out = route(frm, (dest["lat"], dest["lon"]))
    out["destination"] = dest
    out["origin"] = {"lat": frm[0], "lon": frm[1]}
    out["traffic"] = "none: free-flow estimate; open the destination in Google Maps for live traffic"
    return out
