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


def forecast(lat: float, lon: float, fahrenheit: bool = False, days: int = 3) -> dict:
    """Fuller picture for the chat: now (feels-like, humidity, wind, rain), the next 12 hours, and up to 7 days. Cached 10 min."""
    import httpx
    days = max(1, min(7, int(days)))
    key = f"F{lat:.1f},{lon:.1f},{int(fahrenheit)},{days}"
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
    try:
        r = httpx.get(URL, params={
            "latitude": f"{lat:.2f}", "longitude": f"{lon:.2f}", "timezone": "auto", "forecast_days": days, "forecast_hours": 12,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,wind_speed_10m,is_day",
            "hourly": "temperature_2m,precipitation_probability,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum",
            "temperature_unit": "fahrenheit" if fahrenheit else "celsius",
            "wind_speed_unit": "mph" if fahrenheit else "kmh"}, timeout=10)
        r.raise_for_status()
        d = r.json()
        c, h, dy = d["current"], d.get("hourly") or {}, d.get("daily") or {}
        u = "F" if fahrenheit else "C"
        out = {"tz": d.get("timezone"), "unit": u, "wind_unit": "mph" if fahrenheit else "km/h",
               "now": {"temp": round(float(c["temperature_2m"])), "feels_like": round(float(c["apparent_temperature"])),
                       "humidity": c.get("relative_humidity_2m"), "wind": round(float(c["wind_speed_10m"])),
                       "rain_mm": c.get("precipitation"), "words": describe(int(c["weather_code"]), bool(c.get("is_day", 1)))[0]},
               "hours": [{"time": t[11:16], "temp": round(float(tp)), "rain_chance": pp,
                          "words": describe(int(wc), True)[0]}
                         for t, tp, pp, wc in zip(h.get("time", []), h.get("temperature_2m", []),
                                                  h.get("precipitation_probability", []), h.get("weather_code", []))],
               "days": [{"date": t, "high": round(float(hi)), "low": round(float(lo)), "rain_chance": pp, "rain_mm": ps,
                         "words": describe(int(wc), True)[0]}
                        for t, hi, lo, pp, ps, wc in zip(dy.get("time", []), dy.get("temperature_2m_max", []),
                                                         dy.get("temperature_2m_min", []), dy.get("precipitation_probability_max", []),
                                                         dy.get("precipitation_sum", []), dy.get("weather_code", []))]}
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"weather unavailable ({type(e).__name__})") from None
    with _lock:
        _cache[key] = (time.time(), out)
        while len(_cache) > 50:
            _cache.pop(next(iter(_cache)))
    return out
