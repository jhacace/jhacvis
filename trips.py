"""Trip history and favorite places for the Navigation panel.

Private and Mac-only: everything lives in state/trips.json (git-ignored, chmod 600), never sent anywhere. A trip is
recorded when you ask Jhacvis for directions; tapping Waze marks it "started in Waze", reaching the end marks it
"arrived". It cannot see drives you start inside Waze itself. Your start point is never stored, only destinations.
"""
import json
import os
import secrets
import threading
import time
from pathlib import Path

FILE = Path(__file__).parent / "state" / "trips.json"
MAX_TRIPS = 300
_lock = threading.Lock()


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text())
        return {"trips": list(d.get("trips", [])), "favorites": list(d.get("favorites", []))}
    except (OSError, ValueError):
        return {"trips": [], "favorites": []}


def _save(d: dict) -> None:
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    os.chmod(tmp, 0o600)
    tmp.replace(FILE)


def key(lat: float, lon: float) -> str:
    return f"{lat:.3f},{lon:.3f}"                       # ~100 m: the same place however it was typed


def _title(label: str, name: str, nearby: bool) -> str:
    label = (label or "").strip()
    first = (name or "").split(",")[0].strip()
    looks_like_coords = label.replace(",", "").replace(".", "").replace("-", "").replace(" ", "").isdigit()
    return (first if nearby or looks_like_coords or not label else label)[:80] or "Trip"


def record(label: str, dest: dict, dist_m: int, dur_s: int, device: str, nearby: bool = False) -> str:
    trip = {"id": secrets.token_hex(4), "t": int(time.time()), "title": _title(label, dest.get("name", ""), nearby),
            "name": str(dest.get("name", ""))[:140], "lat": round(float(dest["lat"]), 5), "lon": round(float(dest["lon"]), 5),
            "dist_m": int(dist_m or 0), "dur_s": int(dur_s or 0), "status": "planned", "device": device[:30]}
    with _lock:
        d = _load()
        d["trips"].append(trip)
        d["trips"] = d["trips"][-MAX_TRIPS:]
        _save(d)
    return trip["id"]


def mark(trip_id: str, status: str) -> bool:
    if status not in ("maps", "waze", "arrived"):   # "waze" = older records and cached pages
        return False
    with _lock:
        d = _load()
        for t in d["trips"]:
            if t["id"] == trip_id:
                if not (t["status"] == "arrived" and status in ("maps", "waze")):      # arrived is the final state
                    t["status"] = status
                _save(d)
                return True
    return False


def favorite(add: bool, title: str, lat: float, lon: float) -> None:
    k = key(lat, lon)
    with _lock:
        d = _load()
        d["favorites"] = [f for f in d["favorites"] if key(f["lat"], f["lon"]) != k]
        if add:
            d["favorites"].append({"title": str(title)[:80] or "Place", "lat": round(lat, 5), "lon": round(lon, 5)})
            d["favorites"] = d["favorites"][-12:]
        _save(d)


def clear() -> None:
    with _lock:
        d = _load()
        d["trips"] = []
        _save(d)


def view(limit_trips: int = 40, limit_recent: int = 8) -> dict:
    d = _load()
    favs = {key(f["lat"], f["lon"]) for f in d["favorites"]}
    groups: dict[str, dict] = {}
    for t in d["trips"]:
        g = groups.setdefault(key(t["lat"], t["lon"]), {"title": t["title"], "lat": t["lat"], "lon": t["lon"], "count": 0, "last": 0})
        g["count"] += 1
        if t["t"] >= g["last"]:
            g["last"], g["title"] = t["t"], t["title"]
    recents = sorted(groups.items(), key=lambda kv: kv[1]["last"], reverse=True)[:limit_recent]
    return {"trips": [dict(t, fav=key(t["lat"], t["lon"]) in favs) for t in reversed(d["trips"][-limit_trips:])],
            "favorites": d["favorites"],
            "recents": [dict(g, fav=k in favs, frequent=g["count"] >= 3) for k, g in recents]}
