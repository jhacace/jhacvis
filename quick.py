"""Instant commands: simple music and navigation phrases are handled right here, with NO AI call.

Typing or saying "pause", "next song", "volume 30", "navigate home" or "play Bohemian Rhapsody" does exactly what
the matching button on the page does. It uses no Claude (or Gemini) tokens, so it costs nothing and answers in
about a second. Anything that is not a clear, whole-sentence command is left alone and goes to the AI as usual.

Short ambiguous words ("next", "pause", "play") are only treated as music commands when Spotify is connected.
"""
import re

import media_tools
import spotify

_FILLER = re.compile(r"^(?:(?:hey|ok|okay|yo)\s+)?(?:jhacvis\s+)?(?:please\s+)?|\s*(?:please|thanks|thank you)\s*$", re.I)


def _norm(text: str) -> str:
    t = re.sub(r"[^\w\s'+-]", " ", text.lower())
    t = re.sub(r"\s+", " ", t).strip()
    prev = None
    while prev != t:  # strip greetings / please at either end, repeatedly
        prev, t = t, _FILLER.sub("", t).strip()
    return t


MUSIC = r"(?:the |my )?(?:music|song|songs|track|spotify|playback)"
EXPLICIT_PAUSE = re.compile(rf"^(?:pause|stop|mute) {MUSIC}$|^(?:pause|stop) (?:the )?(?:music|song|spotify)$")
BARE_PAUSE = re.compile(r"^(?:pause|stop)$")
EXPLICIT_PLAY = re.compile(rf"^(?:resume|unpause|continue) {MUSIC}$|^play {MUSIC}$|^resume (?:the )?(?:music|song|spotify)$")
BARE_PLAY = re.compile(r"^(?:resume|unpause|play|play it)$")
EXPLICIT_NEXT = re.compile(r"^(?:skip|next|go to the next)(?: (?:the |this )?(?:song|track))?$")
EXPLICIT_PREV = re.compile(r"^(?:previous|go back|back)(?: (?:song|track))?$|^(?:play )?(?:the )?previous (?:song|track)$")
VOL_SET = re.compile(r"^(?:set )?(?:the )?volume (?:to |at )?(\d{1,3})(?: percent| %)?$")
VOL_REL = re.compile(r"^(?:turn (?:it |the volume |the music )?(up|down)|volume (up|down)|(louder|quieter|softer))$")
NOW = re.compile(r"^(?:what(?:'s| is) (?:this song|playing|this)|what song is (?:this|playing)|now playing)$")
NAV_FAV = re.compile(r"^(?:(?:navigate|take me|drive me|directions|route|get me)(?: to)?|go|head|drive) (home|work)$")
# needs an explicit "to" (or the word "navigate"), so "drive me crazy" or "go to bed" are NOT navigation requests
NAV_TO = re.compile(r"^(?:(?:navigate|take me|drive me|get me) to|navigate) (.{2,150})$")
# "directions to X" shows the street-by-street list in the page (Directions panel); "navigate" opens Google Maps
# "drive to X", "start driving to X", "navigate to X", "take me to X": search the place and start the drive in the app
DRIVE = re.compile(r"^(?:please )?(?:start |begin )?(?:driving|drive|head(?:ing)?)(?: me)? to (.{2,150})$")
DIRS = re.compile(r"^(?:(?:show (?:me )?)?(?:the )?(?:directions|route) to|how (?:do|can) i get to|how to get to|directions for) (.{2,150})$")
HUSH = re.compile(r"^(?:stop talking|stop speaking|be quiet|quiet|shush|shh+|hush|enough|that's enough|shut up|silence|not now)$")
PLAY_Q = re.compile(r"^play (?:some |the |me )?(.{2,100}?)(?: on spotify)?$")


LINK_VERB = re.compile(r"^(?:(?:please )?(?:(?:start |begin )?(?:driving|drive|head(?:ing)?)(?: me)?(?: to)?|navigate(?: to)?|take me to|get me to|directions(?: to)?|route to|go to))?$")


def _gmaps_link(text: str):
    import routing
    return routing.find_gmaps_link(text)


def route(text: str, spotify_connected: bool = False) -> dict | None:
    """Return an instant command for clear, whole-sentence phrases; None means 'ask the AI'."""
    if len(text) < 800 and (link := _gmaps_link(text)):     # a pasted Google Maps link (with at most "drive to" / "navigate"): its own coordinates, no AI
        rest = _norm(text.replace(link, " "))
        if LINK_VERB.match(rest):
            return {"kind": "drive", "value": link}
        return None
    t = _norm(text)
    if not t or len(t) > 160:
        return None
    if HUSH.match(t):
        return {"kind": "hush"}
    if (m := NAV_FAV.match(t)):
        return {"kind": "maps_fav", "value": m.group(1) or m.group(2)}
    if (m := DIRS.match(t)) and not re.match(r"^(?:a|an|some|bed|sleep)\b", m.group(1)):
        return {"kind": "directions", "value": m.group(1)}
    if (m := (NAV_TO.match(t) or DRIVE.match(t))) and "?" not in text and not re.match(r"^(?:a|an|some|the next|the last|the previous|bed|sleep)\b", m.group(1)):
        return {"kind": "drive", "value": m.group(1)}
    if EXPLICIT_PAUSE.match(t) or (spotify_connected and BARE_PAUSE.match(t)):
        return {"kind": "spotify", "action": "pause"}
    if EXPLICIT_PLAY.match(t) or (spotify_connected and BARE_PLAY.match(t)):
        return {"kind": "spotify", "action": "play", "value": None}
    if EXPLICIT_NEXT.match(t) and (spotify_connected or re.search(r"song|track", t)):
        return {"kind": "spotify", "action": "next"}
    if EXPLICIT_PREV.match(t) and (spotify_connected or re.search(r"song|track", t)):
        return {"kind": "spotify", "action": "previous"}
    if (m := VOL_SET.match(t)):
        return {"kind": "spotify", "action": "volume", "value": min(100, int(m.group(1)))}
    if (m := VOL_REL.match(t)) and spotify_connected:
        up = (m.group(1) or m.group(2) or "").startswith("up") or m.group(3) == "louder"
        return {"kind": "spotify", "action": "volume_rel", "value": 10 if up else -10}
    if NOW.match(t) and spotify_connected:
        return {"kind": "spotify_now"}
    if (m := PLAY_Q.match(t)) and spotify_connected and not re.match(r"^(?:it|that|this|again|something|anything|music|the music|song|a song|my)(?:\s|$)", m.group(1)):
        return {"kind": "spotify_search_play", "value": m.group(1)}
    return None


def run(cmd: dict) -> str:
    """Execute an instant command. Returns the reply text (markdown). Raises nothing: errors become the reply."""
    try:
        k = cmd["kind"]
        if k == "hush":
            return "Okay, quiet."
        if k == "directions":
            return f"Directions to {cmd['value']} are in the Directions panel of the page (it uses your location as the start)."
        if k == "drive":
            return f"Searching for {cmd['value']} and starting your drive. I will speak the turns as you go."
        if k == "maps_fav":
            return f"[Navigate {cmd['value']} in Google Maps]({media_tools.maps_favorite_link(cmd['value'])}) (opens Google Maps on this device)"
        if k == "maps":
            return f"[Navigate to {cmd['value']} in Google Maps]({media_tools.maps_link(cmd['value'])}) (opens Google Maps on this device)"
        if k == "spotify_now":
            p = spotify.playback()
            return "Nothing is playing." if not p else f"{'Playing' if p['playing'] else 'Paused'}: **{p['track']}**" + (f" by {p['artists']}" if p["artists"] else "")
        if k == "spotify_search_play":
            res = spotify.search(cmd["value"], "track")
            if not res:
                return f"I couldn't find “{cmd['value']}” on Spotify."
            spotify.control("play", res[0]["uri"])
            return f"Playing **{res[0]['name']}**" + (f" by {res[0]['by']}" if res[0]["by"] else "")
        if k == "spotify":
            a = cmd["action"]
            if a == "volume_rel":
                p = spotify.playback()
                cur = ((p or {}).get("device") or {}).get("volume")
                if cur is None:
                    return "This device doesn't report a volume I can change."
                new = max(0, min(100, cur + cmd["value"]))
                spotify.control("volume", new)
                return f"Volume {new}%"
            if a == "play" and cmd.get("value") is None:
                spotify.control("play")
                return "Playing."
            spotify.control(a, cmd.get("value"))
            return {"pause": "Paused.", "next": "Skipped.", "previous": "Went back.",
                    "volume": f"Volume {cmd.get('value')}%"}.get(a, "Done.")
    except spotify.SpotifyError as e:
        return f"{e}"
    except ValueError as e:
        return f"error: {e}"
    return "Done."
