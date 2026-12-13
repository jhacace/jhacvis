"""Weather for the Claude chat (mcp__weather__get_weather): current conditions, the next 12 hours and up to 7 days for any place.
Read-only. Free, no key (Open-Meteo); only the place's rounded coordinates leave the Mac."""
from __future__ import annotations

import json

from claude_agent_sdk import create_sdk_mcp_server, tool

import routing
import weather

default_position = None   # set by webui: () -> (lat, lon) | None, this Mac's internet location when no place is given


def _ok(t): return {"content": [{"type": "text", "text": t}]}
def _err(t): return {"content": [{"type": "text", "text": f"error: {t}"}], "is_error": True}


@tool("get_weather",
      "Weather for a place: now (feels-like, humidity, wind, rain), the next 12 hours, and a daily forecast (up to 7 days). "
      "place = a city/address, or \"lat,lon\" (use the device coordinates from the context for \"here\"/\"near me\"). "
      "Leave place empty only if no position is known (falls back to this Mac's approximate location). "
      "unit = \"C\" (default) or \"F\"; days = 1-7 (default 3). Summarise it in a sentence or two unless asked for detail.",
      {"place": str, "unit": str, "days": int})
async def get_weather(args: dict) -> dict:
    import asyncio
    place = str(args.get("place") or "").strip()
    fahrenheit = str(args.get("unit") or "C").strip().upper().startswith("F")
    try:
        days = int(args.get("days") or 3)
    except (TypeError, ValueError):
        days = 3
    try:
        if place:
            g = await asyncio.to_thread(routing.geocode, place)
            lat, lon, name = g["lat"], g["lon"], g["name"]
        else:
            pos = default_position and await asyncio.to_thread(default_position)
            if not pos:
                return _err("no place given and no position known; ask the user which city")
            (lat, lon), name = pos, "this Mac's approximate location"
        f = await asyncio.to_thread(weather.forecast, lat, lon, fahrenheit, days)
        return _ok(json.dumps({"place": name, **f}, ensure_ascii=False))
    except (routing.RouteError, RuntimeError) as e:
        return _err(str(e)[:300])
    except Exception as e:  # noqa: BLE001
        return _err(f"{type(e).__name__}: {str(e)[:200]}")


server = create_sdk_mcp_server(name="weather", version="1.0.0", tools=[get_weather])
