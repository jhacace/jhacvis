"""Basic weather for the header: current temperature, conditions, today's high/low. Free, no key (Open-Meteo).
Only the rounded coordinates leave the Mac. Cached for 10 minutes."""
import threading
import time

URL = "https://api.open-meteo.com/v1/forecast"
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()

# WMO weather codes -> (short words, emoji day, emoji night)
_CODES = [((0,), "Clear", "☀️", "🌙"), ((1,), "Mostly clear", "🌤️", "🌙"), ((2,), "Partly cloudy", "⛅", "☁️"), ((3,), "Cloudy", "☁️", "☁️"),
          ((45, 48), "Fog", "🌫️", "🌫️"), ((51, 53, 55, 56, 57), "Drizzle", "🌦️", "🌧️"), ((61, 63, 65, 66, 67), "Rain", "🌧️", "🌧️"),
          ((71, 73, 75, 77, 85, 86), "Snow", "❄️", "❄️"), ((80, 81, 82), "Showers", "🌦️", "🌧️"), ((95, 96, 99), "Thunderstorm", "⛈️", "⛈️")]


def describe(code: int, day: bool) -> tuple[str, str]:
    for codes, words, d, n in _CODES:
        if code in codes:
            return words, (d if day else n)
    return "Weather", "🌡️"


def current(lat: float, lon: float, fahrenheit: bool) -> dict:
    """-> {'temp','unit','words','icon','high','low'}. Raises RuntimeError with a short message."""
    import httpx
    key = f"{lat:.1f},{lon:.1f},{int(fahrenheit)}"
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
    try:
        r = httpx.get(URL, params={"latitude": f"{lat:.2f}", "longitude": f"{lon:.2f}", "timezone": "auto", "forecast_days": 1,
                                   "current": "temperature_2m,weather_code,is_day", "daily": "temperature_2m_max,temperature_2m_min",
                                   "temperature_unit": "fahrenheit" if fahrenheit else "celsius"}, timeout=10)
        r.raise_for_status()
        d = r.json()
        c, day = d["current"], d.get("daily") or {}
        words, icon = describe(int(c["weather_code"]), bool(c.get("is_day", 1)))
        out = {"temp": round(float(c["temperature_2m"])), "unit": "F" if fahrenheit else "C", "words": words, "icon": icon,
               "high": round(float(day["temperature_2m_max"][0])) if day.get("temperature_2m_max") else None,
               "low": round(float(day["temperature_2m_min"][0])) if day.get("temperature_2m_min") else None}
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"weather unavailable ({type(e).__name__})") from None
    with _lock:
        _cache[key] = (time.time(), out)
        while len(_cache) > 50:
            _cache.pop(next(iter(_cache)))
    return out
