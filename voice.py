"""Voice I/O for Jhacvis: push-to-talk capture (ffmpeg), local STT (mlx-whisper), TTS (macOS say)."""
import concurrent.futures
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path


def _tmp(suffix: str, prefix: str) -> Path:
    """A temp file path. mkstemp hands back an open descriptor: close it, or every call leaks one until the server
    runs out of file handles and stops accepting connections."""
    fd, p = tempfile.mkstemp(suffix=suffix, prefix=prefix)
    os.close(fd)
    return Path(p)


MIC_SETTING = os.environ.get("JHACVIS_MIC", ":default")  # e.g. ":0" for a specific avfoundation device, or a name like "MacBook"


def _audio_devices() -> list[str]:
    """Names of the Mac's audio inputs, in avfoundation index order (it changes when an iPhone or headset connects)."""
    import re
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                             capture_output=True, text=True, timeout=10).stderr
    except Exception:
        return []
    part = out.split("AVFoundation audio devices:")[-1] if "AVFoundation audio devices:" in out else ""
    return [m.group(1) for m in re.finditer(r"\[\d+\] (.+)", part)]


def resolve_mic(setting: str | None = None) -> str:
    """The ffmpeg input to use. Device numbers move around, so a number that no longer exists, or a name, is resolved
    against the devices that are connected now. Falls back to the built-in microphone, then the system default."""
    setting = MIC_SETTING if setting is None else setting
    devs = _audio_devices()
    if not devs:
        return setting or ":default"
    want = setting.lstrip(":").strip()
    if want.isdigit() and int(want) < len(devs):
        return f":{int(want)}"
    if want and not want.isdigit() and want != "default":
        for i, n in enumerate(devs):
            if want.lower() in n.lower():
                return f":{i}"
    if want == "default":
        return ":default"
    for i, n in enumerate(devs):
        if "macbook" in n.lower() or "built-in" in n.lower():
            return f":{i}"
    return ":default"


_mic_cache = [0.0, ""]


def mic() -> str:
    """resolve_mic(), re-checked at most every 20 seconds so a plugged-in headset or iPhone cannot shift the number under us."""
    if not _mic_cache[1] or time.time() - _mic_cache[0] > 20:
        _mic_cache[:] = [time.time(), resolve_mic()]
    return _mic_cache[1]
WHISPER_MODEL = os.environ.get("JHACVIS_WHISPER", "mlx-community/whisper-large-v3-turbo")
VOICE = os.environ.get("JHACVIS_VOICE", "Daniel")  # `say -v ?` lists voices
RATE = os.environ.get("JHACVIS_RATE", "175")  # words per minute

_speaker: subprocess.Popen | None = None


def record_until_enter() -> Path | None:
    """Record from the mic until the user presses Enter. Returns a wav path, or None if too short."""
    wav = _tmp(".wav", "jhacvis_")
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "avfoundation", "-i", mic(),
         "-ac", "1", "-ar", "16000", str(wav)],
        stdin=subprocess.DEVNULL,
    )
    started = time.time()
    try:
        input("  🎙  listening... press Enter to stop ")
    finally:
        proc.send_signal(signal.SIGINT)  # lets ffmpeg finalize the wav header
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    if time.time() - started < 0.4 or not wav.exists() or wav.stat().st_size < 2000:
        wav.unlink(missing_ok=True)
        return None
    return wav


STT_HINT = "Hey Jhacvis, what's on my calendar? Tarro, QA Hub, Jira, Slack, Spotify, Wonders."  # biases Whisper toward the wake word and the names you use
GROQ_MODEL = os.environ.get("JHACVIS_GROQ_MODEL", "whisper-large-v3-turbo")


def _transcribe_groq(wav: Path) -> str:
    import httpx

    with open(wav, "rb") as f:
        r = httpx.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
            files={"file": (wav.name, f, "audio/wav")},
            data={"model": GROQ_MODEL, "language": "en", "response_format": "json",
                  "prompt": STT_HINT},
            timeout=30,
        )
    r.raise_for_status()
    return r.json()["text"].strip()


_stt_lock = threading.Lock()  # one local Whisper run at a time (live captions vs the final transcript)


def _transcribe_local(wav: Path) -> str:
    import mlx_whisper  # lazy: first call downloads the model and takes a few seconds

    with _stt_lock:
        result = _mlx_run(mlx_whisper, wav)
    return result["text"].strip()


def _mlx_run(mlx_whisper, wav: Path) -> dict:
    result = mlx_whisper.transcribe(str(wav), path_or_hf_repo=WHISPER_MODEL, language="en",
                                   initial_prompt=STT_HINT, condition_on_previous_text=False)
    return result


def _not_the_hint(text: str) -> str:
    """On near-silence Whisper can read the names list in its hint back as if you had said it; three or more of them in a row is never you."""
    norm = lambda x: re.sub(r"[^a-z0-9 ]", "", x.lower()).strip()  # noqa: E731
    t, names = norm(text), norm(STT_HINT.split("?", 1)[-1])
    return "" if len(t.split()) >= 3 and t in names else text


def transcribe(wav: Path) -> str:
    """Groq Whisper if GROQ_API_KEY is set (fast, but audio leaves the machine); else local.
    Falls back to local on any Groq failure (rate limit, network). Set JHACVIS_STT=local to force local."""
    try:
        if os.environ.get("GROQ_API_KEY") and os.environ.get("JHACVIS_STT") != "local":
            try:
                return _not_the_hint(_transcribe_groq(wav))
            except Exception as e:  # 429s, timeouts, bad key
                print(f"  (groq STT failed: {type(e).__name__}; using local whisper)")
        return _not_the_hint(_transcribe_local(wav))
    finally:
        wav.unlink(missing_ok=True)


def _speakable(text: str) -> str:
    text = re.sub(r"```.*?```", " code omitted. ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "link", text)
    text = re.sub(r"[*_`#>|]", "", text)
    return re.sub(r"\s+", " ", text).strip()


# Fish Audio TTS: opt-in. Needs FISH_API_KEY and JHACVIS_FISH_VOICE (a voice/model id from your Fish
# library). Everything Jhacvis says is sent to Fish Audio, so it is off unless both are set.
# JHACVIS_TTS=local forces macOS `say`. Any Fish failure falls back to `say`.
# Free only: the default is Fish's free developer model, and any model that isn't a "-free" one is
# ignored (so a stray env var can't start billing you). Set JHACVIS_FISH_ALLOW_PAID=1 to opt out.
FISH_FREE_MODEL = "s3-pro-free"


def fish_model() -> str:
    m = os.environ.get("JHACVIS_FISH_MODEL", FISH_FREE_MODEL)
    if m.endswith("-free") or os.environ.get("JHACVIS_FISH_ALLOW_PAID") == "1":
        return m
    return FISH_FREE_MODEL


FISH_SPEED = float(os.environ.get("JHACVIS_FISH_SPEED", "1.0"))


def fish_enabled() -> bool:
    return bool(os.environ.get("FISH_API_KEY") and os.environ.get("JHACVIS_FISH_VOICE")
                and os.environ.get("JHACVIS_TTS") != "local")


# Everything is spoken in the Fish voice you chose. In a live voice CONVERSATION (instant=True) each sentence gets a
# short time budget: if Fish has not returned the clip within FISH_BUDGET seconds, that sentence is spoken by the
# system voice (Daniel) instead, so a slow free Fish queue never leaves a gap. Any Fish error also falls back to it.
FISH_BUDGET = float(os.environ.get("JHACVIS_FISH_BUDGET", "8"))
# One voice at a time: after Fish is late or fails, the system voice speaks everything for this long, then Fish is tried
# again. Switching voice from one sentence to the next is jarring, so it never alternates.
FISH_COOLDOWN = 300.0
_fish_down_until = 0.0


TTS_CACHE = Path(__file__).parent / "state" / "tts_cache"
CACHE_MAX_CHARS = 160   # only short phrases (greetings, alerts) are cached: they repeat, so they play instantly
CACHE_MAX_FILES = 300


def _cache_path(text: str) -> Path:
    import hashlib
    key = f"{os.environ.get('JHACVIS_FISH_VOICE')}|{fish_model()}|{FISH_SPEED}|{text}"
    return TTS_CACHE / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".mp3")


def _playable_copy(src: Path) -> Path:
    out = _tmp(".mp3", "jhacvis_tts_")
    shutil.copyfile(src, out)  # callers delete their file after playback, so never hand out the cached original
    return out


def _fish_audio(text: str) -> Path:
    cp = _cache_path(text) if len(text) <= CACHE_MAX_CHARS else None
    if cp and cp.exists() and cp.stat().st_size > 0:
        os.utime(cp)
        return _playable_copy(cp)
    out = _fish_fetch(text)
    if cp:
        try:
            TTS_CACHE.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out, cp)
            old = sorted(TTS_CACHE.glob("*.mp3"), key=lambda f: f.stat().st_mtime)[:-CACHE_MAX_FILES]
            for f in old:
                f.unlink(missing_ok=True)
        except OSError:
            pass
    return out


GREETINGS = ("Good morning, Sir Ace.", "Good afternoon, Sir Ace.", "Good evening, Sir Ace.", "Welcome back, Sir Ace.",
             "At your service, Sir Ace.", "Hello, Sir Ace.")


def prewarm() -> None:
    """Fetch the usual opening greetings once, in the background, so the first words of a reply play with no wait."""
    if not fish_enabled():
        return

    def go():
        for g in GREETINGS:
            try:
                cp = _cache_path(g)
                if not cp.exists():
                    _fish_audio(g).unlink(missing_ok=True)
            except Exception:  # noqa: BLE001 - best effort; a failure just means that phrase is fetched live
                pass

    threading.Thread(target=go, daemon=True).start()


def _fish_fetch(text: str) -> Path:
    import httpx

    r = httpx.post(
        "https://api.fish.audio/v1/tts",
        headers={"Authorization": f"Bearer {os.environ['FISH_API_KEY']}", "model": fish_model()},
        json={"text": text, "reference_id": os.environ["JHACVIS_FISH_VOICE"], "format": "mp3",
              "latency": "balanced", "prosody": {"speed": FISH_SPEED}},
        timeout=30,
    )
    r.raise_for_status()
    out = _tmp(".mp3", "jhacvis_tts_")
    out.write_bytes(r.content)
    return out


def _start_speech(clean: str) -> subprocess.Popen:
    """Start playing `clean`; Fish Audio if configured, else (or on any error) macOS say."""
    global _fish_down_until
    if fish_enabled() and time.time() >= _fish_down_until:
        try:
            mp3 = _fish_audio(clean)
            proc = subprocess.Popen(["afplay", str(mp3)])
            proc.tmp_audio = mp3  # removed by _reap() once playback ends or is stopped
            return proc
        except Exception as e:  # bad key, no credit (402), network, 5xx
            _fish_down_until = time.time() + FISH_COOLDOWN
            print(f"  (fish TTS failed: {type(e).__name__}; using say for {int(FISH_COOLDOWN)}s)")
    return subprocess.Popen(["say", "-v", VOICE, "-r", RATE, clean])


def _reap(proc) -> None:
    tmp = getattr(proc, "tmp_audio", None)
    if tmp:
        tmp.unlink(missing_ok=True)


def speak(text: str) -> None:
    """Speak asynchronously; a new call interrupts the previous one."""
    global _speaker
    stop_speaking()
    clean = _speakable(text)
    if clean:
        _speaker = _start_speech(clean)


def stop_speaking() -> None:
    global _speaker
    if _speaker and _speaker.poll() is None:
        _speaker.terminate()
    if _speaker:
        _reap(_speaker)
    _speaker = None


# ---------------------------------------------------------------- hands-free layer
import queue
import threading
from difflib import SequenceMatcher

import numpy as np

SR = 16000
FRAME = 480  # 30 ms @ 16 kHz
WAKE = os.environ.get("JHACVIS_WAKE", "jhacvis").lower()
CONVO_WINDOW = float(os.environ.get("JHACVIS_CONVO_WINDOW", "45"))  # seconds wake-free after a reply


HANG = float(os.environ.get("JHACVIS_HANG", "1.6"))  # seconds of quiet that end an utterance (0.6 cut people off mid-sentence)
BARGE_IN = os.environ.get("JHACVIS_BARGE_IN") == "1"  # talk over Jhacvis; use HEADPHONES (speakers echo into the mic)
BARGE_BOOST = float(os.environ.get("JHACVIS_BARGE_BOOST", "3"))
PARTIALS = os.environ.get("JHACVIS_PARTIALS", "local")  # live captions while you speak: local | off
PARTIAL_EVERY = 1.0
START_MIN = float(os.environ.get("JHACVIS_MIN_RMS", "120"))  # lowest loudness that can START an utterance
KEEP_RATIO = 1.6  # once speaking, anything above floor*1.6 counts as still talking (quiet syllables, tails)


class Endpointer:
    """Energy-based speech start/stop detection. Feed 30 ms int16 frames; returns 'start'/'end'/None.
    Adapts to ambient noise; ends an utterance after `hang` seconds of quiet."""

    def __init__(self, hang: float = HANG, min_speech: float = 0.25, max_len: float = 60.0):
        self.floor = None
        self.boost = 1.0  # >1 raises the start threshold (used while Jhacvis itself is speaking)
        self.hang_n = int(hang * SR / FRAME)
        self.min_n = int(min_speech * SR / FRAME)
        self.max_n = int(max_len * SR / FRAME)
        self.speaking = False
        self.speech_n = self.quiet_n = self.total_n = 0

    def feed(self, frame: np.ndarray) -> str | None:
        rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2))) + 1e-6
        if self.floor is None:
            self.floor = rms
        loud = rms > max(self.floor * 3.0, START_MIN) * self.boost
        keep = rms > self.floor * KEEP_RATIO
        if not self.speaking:
            self.floor = 0.95 * self.floor + 0.05 * rms  # track ambient only while idle
            self.speech_n = self.speech_n + 1 if loud else 0
            if self.speech_n >= 3:  # ~90 ms of sustained energy
                self.speaking, self.total_n, self.quiet_n = True, self.speech_n, 0
                return "start"
            return None
        self.total_n += 1
        self.quiet_n = 0 if (loud or keep) else self.quiet_n + 1
        if self.quiet_n >= self.hang_n or self.total_n >= self.max_n:
            self.speaking, self.speech_n = False, 0
            return "end" if self.total_n - self.quiet_n >= self.min_n else "discard"
        return None


def _write_wav(path: Path, pcm: np.ndarray) -> None:
    import wave
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(pcm.astype(np.int16).tobytes())


def _partial_caption(pcm, on_partial, state: dict) -> None:
    """Background: transcribe the audio so far (local Whisper) and report it as a live caption."""
    try:
        wav = _tmp(".wav", "jhacvis_cap_")
        try:
            _write_wav(wav, pcm)
            import mlx_whisper
            with _stt_lock:
                text = _mlx_run(mlx_whisper, wav)["text"].strip()
        finally:
            wav.unlink(missing_ok=True)
        if text and not state["cancel"]:
            on_partial(text)
    except Exception:  # noqa: BLE001 - captions are best-effort and must never break listening
        pass
    finally:
        state["inflight"] = False


def listen_utterance(stop: threading.Event | None = None, on_partial=None, on_ready=None, on_blocked=None) -> Path | None:
    """Block until one spoken utterance is captured (auto start/stop); returns wav path.
    on_partial(text): live captions while you are still talking (local Whisper, ~every second).
    While Jhacvis speaks the mic is deaf, unless JHACVIS_BARGE_IN=1 (headphones): then talking over it
    stops it and your words are captured."""
    proc = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-f", "avfoundation", "-i", mic(), "-ac", "1", "-ar", str(SR),
         "-f", "s16le", "-"], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    ep, buf, pre = Endpointer(), [], []
    cap = {"inflight": False, "cancel": False}
    last_cap = 0.0
    heard_any, zeros = False, 0
    try:
        while not (stop and stop.is_set()):
            raw = proc.stdout.read(FRAME * 2)
            if len(raw) < FRAME * 2:
                return None
            if on_ready:  # the mic is really open now (the first audio arrived): safe to say "listening"
                on_ready(); on_ready = None
            frame = np.frombuffer(raw, dtype=np.int16)
            if not heard_any:  # a working mic always has a little noise; exact digital silence means macOS is blocking it
                if frame.any():
                    heard_any = True
                else:
                    zeros += 1
                    if zeros >= 40 and on_blocked:  # ~1.2 s of nothing
                        on_blocked()
                        return None
            talking = _speaking()
            if talking and not BARGE_IN:  # drop audio while we talk
                ep = Endpointer(); buf, pre = [], []
                continue
            ep.boost = BARGE_BOOST if talking else 1.0
            ev = ep.feed(frame)
            if ev == "start" and talking:
                hush()  # you started talking over Jhacvis: it stops
            if ep.speaking:
                if ev == "start":
                    buf = pre[-10:] + [frame]  # keep ~300 ms lead-in
                else:
                    buf.append(frame)
                if (on_partial and PARTIALS != "off" and not cap["inflight"] and buf
                        and time.time() - last_cap >= PARTIAL_EVERY and len(buf) >= 20):
                    cap["inflight"], last_cap = True, time.time()
                    threading.Thread(target=_partial_caption, args=(np.concatenate(buf), on_partial, cap),
                                     daemon=True).start()
            else:
                pre.append(frame); pre = pre[-10:]
            if ev == "end":
                cap["cancel"] = True
                wav = _tmp(".wav", "jhacvis_")
                _write_wav(wav, np.concatenate(buf))
                return wav
            if ev == "discard":
                buf = []
    finally:
        cap["cancel"] = True
        proc.terminate()
    return None


WAKE_ALIASES = tuple(a for a in os.environ.get("JHACVIS_WAKE_ALIASES", "jarvis").lower().split(",") if a)
WAKE_FUZZ = float(os.environ.get("JHACVIS_WAKE_FUZZ", "0.78"))  # 0..1 similarity; higher = stricter
_GREET = r"(?:(?:hey|hi|ok|okay|yo)[\s,]+)?"


def _is_wake(token: str) -> bool:
    tok = re.sub(r"[^a-z]", "", token.lower())
    if not tok:
        return False
    return any(tok == w or SequenceMatcher(None, w, tok).ratio() >= WAKE_FUZZ for w in (WAKE, *WAKE_ALIASES))


def _wake_prefix(t: str) -> int | None:
    """Length of the opening wake phrase in t, tolerating Whisper mishearings and split words
    ("jack vis"). Only the first one or two words are considered, so mid-sentence mentions never match."""
    g = re.match(_GREET, t, re.I)
    start = g.end() if g else 0
    words = list(re.finditer(r"\S+", t[start:]))
    for n in (1, 2):  # one word, then two words joined
        if len(words) >= n and _is_wake("".join(w.group() for w in words[:n])):
            return start + words[n - 1].end()
    return None


def strip_wake(text: str, last_reply_at: float) -> str | None:
    """Return the command if the text is addressed to Jhacvis (wake word or inside the conversation window)."""
    t = text.strip()
    end = _wake_prefix(t)
    if end is not None:  # wake word must OPEN the sentence; mentions mid-sentence don't count
        return t[end:].lstrip(" \t,.:;!?-") or "yes?"
    if time.time() - last_reply_at < CONVO_WINDOW and len(t) > 2:
        return t
    return None


# ---------------------------------------------------------------- queued speech
# Two stages so there is no gap between sentences: a fetch thread prepares audio (Fish) for the NEXT
# sentence while the play thread is still speaking the current one. `_gen` invalidates stale audio on hush().
_q: "queue.Queue[str | None]" = queue.Queue()
_pq: "queue.Queue[tuple[int, object]]" = queue.Queue(maxsize=4)
_gen = 0
_pending = 0  # items queued but not yet finished/discarded (exactly one decrement per item)
_plock = threading.Lock()


def _bump(n: int) -> None:
    global _pending
    with _plock:
        _pending = max(0, _pending + n)


def _speaking() -> bool:
    return _pending > 0 or bool(_speaker and _speaker.poll() is None)


_fish_pool = concurrent.futures.ThreadPoolExecutor(max_workers=3, thread_name_prefix="fish")


def _prepare(clean: str, instant: bool = False):
    """Fetch stage. -> ('file', Path) for Fish audio, else ('say', text). instant=True (conversation) gives Fish only
    FISH_BUDGET seconds; a late clip is discarded (short ones still land in the cache for next time)."""
    global _fish_down_until
    if fish_enabled() and time.time() >= _fish_down_until:
        try:
            if not instant:
                return ("file", _fish_audio(clean))
            fut = _fish_pool.submit(_fish_audio, clean)
            try:
                return ("file", fut.result(timeout=FISH_BUDGET))
            except concurrent.futures.TimeoutError:
                fut.add_done_callback(lambda f: f.exception() is None and Path(f.result()).unlink(missing_ok=True))
                _fish_down_until = time.time() + FISH_COOLDOWN
                print(f"  (fish TTS slower than {FISH_BUDGET}s; using say for {int(FISH_COOLDOWN)}s)")
        except Exception as e:  # bad key, no credit (402), network, 5xx
            _fish_down_until = time.time() + FISH_COOLDOWN
            print(f"  (fish TTS failed: {type(e).__name__}; using say for {int(FISH_COOLDOWN)}s)")
    return ("say", clean)


on_play = None  # set by the web server: called with {"text", "dur"} as each spoken clip starts (drives the word highlight)


def _duration(kind: str, payload, text: str) -> float:
    """Seconds the clip will take: exact for Fish audio (afinfo), from the speaking rate for macOS say."""
    if kind == "file":
        try:
            out = subprocess.run(["afinfo", str(payload)], capture_output=True, text=True, timeout=3).stdout
            m = re.search(r"estimated duration:\s*([\d.]+)", out)
            if m:
                return float(m.group(1))
        except (OSError, subprocess.SubprocessError):
            pass
    return max(1.0, len(text.split()) * 60 / float(RATE))


def _launch(item):
    kind, payload = item[:2]
    if kind == "file":
        proc = subprocess.Popen(["afplay", str(payload)])
        proc.tmp_audio = payload  # removed by _reap() once playback ends or is stopped
        return proc
    return subprocess.Popen(["say", "-v", VOICE, "-r", RATE, payload])


def _discard(item) -> None:
    if item and item[0] == "file":
        Path(item[1]).unlink(missing_ok=True)


def _fetch_worker() -> None:
    while True:
        text = _q.get()
        gen = _gen
        item = None
        try:
            instant = False
            if isinstance(text, tuple):
                text, instant = text
            clean = _speakable(text) if text else ""
            if clean:
                item = _prepare(clean, instant)
        except Exception:  # noqa: BLE001
            item = None
        if item is None:
            _bump(-1)
            continue
        _pq.put((gen, (*item, clean)))


def _play_worker() -> None:
    global _speaker
    while True:
        gen, item = _pq.get()
        try:
            if gen != _gen:  # hushed while this was being prepared
                _discard(item)
                continue
            proc = _speaker = _launch(item)
            if on_play:
                try:
                    on_play({"text": item[2], "dur": _duration(item[0], item[1], item[2])})
                except Exception:  # noqa: BLE001 - a highlight must never stop the voice
                    pass
            proc.wait()
            _reap(proc)
        except Exception:  # noqa: BLE001
            _discard(item)
        finally:
            _bump(-1)


threading.Thread(target=_fetch_worker, daemon=True).start()
threading.Thread(target=_play_worker, daemon=True).start()


def say_queued(text: str, instant: bool = False) -> None:
    """Speak after anything already queued (multi-part replies stay in order). instant=True uses the system voice."""
    if _hushed:
        return
    _bump(1)
    _q.put((text, True) if instant else text)


_hushed = False


def unhush() -> None:
    """A new request is starting: speech is allowed again."""
    global _hushed
    _hushed = False


def hush(mute: bool = False) -> None:
    """Drop queued speech and stop the current utterance. mute=True also silences the rest of the reply that is still
    being written, until the next request (the Stop-talking button)."""
    global _gen, _hushed
    _gen += 1
    if mute:
        _hushed = True
    for qq in (_q, _pq):
        while True:
            try:
                dropped = qq.get_nowait()
            except queue.Empty:
                break
            if qq is _pq:
                _discard(dropped[1])
            _bump(-1)
    stop_speaking()


def skip() -> None:
    """Skip the sentence being spoken: its player is stopped and the play worker moves straight on to the next queued one.
    Nothing queued is dropped (that is hush)."""
    stop_speaking()


def wait_until_quiet() -> None:
    while _speaking():
        time.sleep(0.05)


class SentenceSpeaker:
    """Speak a reply sentence by sentence while it is still being written (queued, in order).
    instant=True is a live conversation: Fish with a time budget per sentence, then the system voice."""
    END = re.compile(r'(?<=[.!?])["\u201d)\]]*\s+|\n+')

    def __init__(self, say=None, first_min: int = 12, min_len: int = 20, instant: bool = False):
        self.say = say or (lambda t: say_queued(t, instant=instant))
        self.first_min, self.min_len = first_min, min_len
        self.reset()

    def reset(self) -> None:
        self.buf, self.done, self.first = "", 0, True

    def feed(self, delta: str) -> None:
        self.buf += delta
        self._drain(False)

    def _drain(self, final: bool) -> None:
        if self.buf.count("```") % 2 == 1:  # inside a code block: wait for it to close
            if not final:
                return
        self.buf = re.sub(r"```.*?```", " code omitted. ", self.buf, flags=re.S)
        while True:
            need = self.first_min if self.first else self.min_len
            m = next((m for m in self.END.finditer(self.buf) if m.end() >= need), None)
            if not m:
                break
            sent, self.buf = self.buf[:m.end()], self.buf[m.end():]
            self.done += len(sent)
            self.first = False
            self.say(sent)
        if final and self.buf.strip():
            self.say(self.buf)
            self.done += len(self.buf)
            self.buf = ""

    def finish(self, full_text: str) -> None:
        """The block is complete: speak whatever has not been spoken yet, then reset for the next block."""
        spoken = self.done + len(self.buf)
        if len(full_text) > spoken:  # deltas missed (or never streamed): add the rest
            self.buf += full_text[spoken:]
        self._drain(True)
        self.reset()


def probe_mic(seconds: float = 1.2) -> bool:
    """True if the Mac microphone delivers real sound to THIS process. A login job that macOS has not allowed to use the mic
    gets exact digital silence, which is what this detects."""
    try:
        out = subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "avfoundation", "-i", mic(), "-t", str(seconds),
                              "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"], capture_output=True, timeout=15).stdout
    except Exception:  # noqa: BLE001
        return False
    return bool(np.frombuffer(out, dtype=np.int16).any()) if out else False

