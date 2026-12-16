"""Backup AI: a chain of other AIs answers (chat only) when Claude is unavailable.

Order (first one that answers wins; only providers whose key is set are used):
  gemini      Google Gemini            GEMINI_API_KEY      free tier
  groq        Groq (OpenAI gpt-oss)    GROQ_API_KEY        free tier, very fast  (the key you already use for speech)
  openrouter  OpenRouter free models   OPENROUTER_API_KEY  free models
Change the order or pick a subset with JHACVIS_FALLBACKS="groq,gemini".

Deliberately limited so a fallback can never widen what Jhacvis can do:
  - NO tools, NO connectors, NO approvals, NO memory read or write. It is plain question-and-answer.
  - Only the recent chat transcript (your messages and the answers) is sent to Google, never your memory
    index, briefs, calendar, email or tool results.
  - Off unless GEMINI_API_KEY is set; JHACVIS_FALLBACK=off disables it even then.
Note: on Google's free tier, content may be used to improve their products (see their terms).
"""
import os
import re

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"  # per Google's current Gemini API docs
MODEL = os.environ.get("JHACVIS_GEMINI_MODEL", "gemini-3.5-flash-lite")
MAX_TURNS = 8        # recent messages included for context
MAX_CHARS = 6000     # hard cap on transcript size sent out

SYSTEM = ("You are Jhacvis, a helpful, concise assistant, running in BACKUP mode because the main assistant is "
          "unavailable. You have no tools: you cannot see the user's email, calendar, files or memory, and you cannot "
          "send or change anything. If asked for those, say they are unavailable until the main assistant is back. "
          "You can fully help with language (grammar, rewording, translation, tone), writing, explanations, math and "
          "brainstorming. For a correction, show the corrected text first, then a one-line reason.")


class GeminiError(Exception):
    """Kept under its old name: raised when every backup failed. Messages never contain a key."""


BackupError = GeminiError

def _free_openrouter(model: str) -> str:
    """OpenRouter bills non-free models, so only its free router or a ':free' model is ever accepted."""
    return model if model == "openrouter/free" or model.endswith(":free") else "openrouter/free"


# OpenAI-compatible chat providers, all with a free tier: (label, url, key variable, default model, free)
COMPAT = {
    "groq": ("Groq · gpt-oss", "https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY",
             os.environ.get("JHACVIS_GROQ_MODEL", "openai/gpt-oss-120b"), True),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY",
                   _free_openrouter(os.environ.get("JHACVIS_OPENROUTER_MODEL", "openrouter/free")), True),
}
DEFAULT_ORDER = ("gemini", "groq", "openrouter")   # free providers only: no paid API is ever used as a backup
last_label = ""  # who answered last, for the label in the page


def providers() -> list[str]:
    """Backups that are usable right now, in order."""
    if os.environ.get("JHACVIS_FALLBACK") == "off":
        return []
    order = [p.strip().lower() for p in os.environ.get("JHACVIS_FALLBACKS", "").split(",") if p.strip()] or list(DEFAULT_ORDER)
    out = []
    for name in order:
        if name == "gemini":
            ok = bool(os.environ.get("GEMINI_API_KEY", "").strip())
        elif name in COMPAT:
            ok = bool(os.environ.get(COMPAT[name][2], "").strip())
        else:
            ok = False
        if ok and name not in out:
            out.append(name)
    return out


def enabled() -> bool:
    return bool(providers())


def build_input(history: list[tuple[str, str]], text: str) -> str:
    """Compact transcript + the new message. history = [(role, text)], role 'user' or 'assistant'."""
    lines = [f"{'User' if r == 'user' else 'Assistant'}: {t.strip()}" for r, t in history[-MAX_TURNS:] if t.strip()]
    lines.append(f"User: {text.strip()}")
    lines.append("Assistant:")
    out = "\n\n".join(lines)
    return out[-MAX_CHARS:]


def extract_text(data: dict) -> str:
    """Pull the model's text out of a response. Defensive: the API shape has changed before."""
    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        return data["output_text"].strip()

    def texts(node) -> list[str]:
        if isinstance(node, dict):
            found = [node["text"]] if isinstance(node.get("text"), str) else []
            for k, v in node.items():
                if k != "text":
                    found += texts(v)
            return found
        if isinstance(node, list):
            return [t for item in node for t in texts(item)]
        return []

    steps = data.get("steps") or []
    model_steps = [s for s in steps if isinstance(s, dict) and "model" in str(s.get("type", "")).lower()]
    chosen = model_steps or steps[-1:]
    out = "".join(t for s in chosen for t in texts(s)).strip()
    if not out:
        raise GeminiError("empty response (possibly blocked)")
    return out


def _gemini_reply(history: list[tuple[str, str]], text: str) -> str:
    """Ask Gemini. Raises GeminiError with a short, key-free message on any failure."""
    import httpx

    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise GeminiError("GEMINI_API_KEY is not set")
    try:
        r = httpx.post(
            GEMINI_URL,
            headers={"x-goog-api-key": key, "Api-Revision": API_REVISION, "Content-Type": "application/json"},
            json={"model": MODEL, "input": build_input(history, text), "system_instruction": SYSTEM,
                  "store": False, "generation_config": {"max_output_tokens": 1024}},
            timeout=30,
        )
    except httpx.HTTPError as e:
        raise GeminiError(f"network error: {type(e).__name__}") from None
    if r.status_code != 200:
        hint = {400: "bad request or invalid key", 401: "key rejected", 403: "key not allowed for this API",
                429: "rate limit reached", 503: "service busy"}.get(r.status_code, "request failed")
        raise GeminiError(f"HTTP {r.status_code}: {hint}")
    try:
        return extract_text(r.json())
    except ValueError:
        raise GeminiError("unreadable response") from None


def _compat_reply(name: str, history: list[tuple[str, str]], text: str) -> str:
    """Ask an OpenAI-compatible free provider (Groq, OpenRouter). Key-free error messages."""
    import httpx

    label, url, keyvar, model, _ = COMPAT[name]
    key = os.environ.get(keyvar, "").strip()
    if not key:
        raise GeminiError(f"{keyvar} is not set")
    msgs = [{"role": "system", "content": SYSTEM}]
    msgs += [{"role": "user" if r == "user" else "assistant", "content": t.strip()[:MAX_CHARS]} for r, t in history[-MAX_TURNS:] if t.strip()]
    msgs.append({"role": "user", "content": text.strip()[:MAX_CHARS]})
    try:
        r = httpx.post(url, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                       json={"model": model, "messages": msgs, "max_tokens": 1024}, timeout=30)
    except httpx.HTTPError as e:
        raise GeminiError(f"network error: {type(e).__name__}") from None
    if r.status_code != 200:
        hint = {400: "bad request", 401: "key rejected", 403: "key not allowed", 404: "model not found",
                402: "this account asks for payment, so it is not free: remove this backup", 429: "rate limit reached",
                503: "service busy"}.get(r.status_code, "request failed")
        raise GeminiError(f"HTTP {r.status_code}: {hint}")
    try:
        out = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    except ValueError:
        raise GeminiError("unreadable response") from None
    if not out.strip():
        raise GeminiError("empty response")
    return out.strip()


def reply_with(history: list[tuple[str, str]], text: str) -> tuple[str, str]:
    """Try each available backup in order. Returns (label, answer). Raises GeminiError listing what failed (no keys)."""
    global last_label
    errors = []
    for name in providers():
        try:
            if name == "gemini":
                ans, label = _gemini_reply(history, text), "Gemini"
            else:
                ans, label = _compat_reply(name, history, text), COMPAT[name][0]
            last_label = label
            return label, ans
        except GeminiError as e:
            errors.append(str(e) if len(providers()) == 1 else f"{name}: {e}")
    raise GeminiError("; ".join(errors) or "no backup AI is set up")


def reply(history: list[tuple[str, str]], text: str) -> str:
    """Answer from the first backup that works. Raises GeminiError (key-free) if all of them fail."""
    return reply_with(history, text)[1]


# ---------------------------------------------------------------- local AI (Ollama): free, private, on this Mac
# Plain-language chat that needs none of your tools is answered here first, so it costs no Claude tokens.
# Anything touching email, calendar, Slack, Jira, files, memory, the web, or "now" always goes to Claude.
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
if not OLLAMA_URL.startswith("http"):
    OLLAMA_URL = "http://" + OLLAMA_URL
LOCAL_MODEL = os.environ.get("JHACVIS_LOCAL_MODEL", "llama3.1:8b")
LOCAL_LABEL = f"Local AI · {LOCAL_MODEL}"
LOCAL_SYSTEM = ("You are Jhacvis, a helpful, concise assistant running privately on the user's own Mac. You have no tools: "
                "you cannot see email, calendar, files, Slack, Jira or the internet, and you do not know today's date or "
                "recent events. Help with language (grammar, rewording, translation, tone), writing, explanations, math "
                "and brainstorming. For a correction, show the corrected text first, then a one-line reason. If the "
                "request needs the user's data or live information, reply with exactly: NEEDS_CLAUDE")
MARK_CLAUDE = "[[claude]]"   # a message that starts with this always goes to Claude (the "Ask Claude instead" button)

# Words that mean the request needs tools, the user's data, live facts or an action: never answered locally.
_NEEDS_DATA = re.compile(   # the user's own data, tools or actions: never local, whatever the task
    r"\b(e-?mails?|gmail|inbox|calendar|meetings?|agenda|slack|jira|tickets?|drive|sheets?|folders?|"
    r"reminders?|remind|remember|forget|memory|recall|brief|wrap[- ]?up|send|post|delete|remove|book|order|buy|pay|"
    r"search|look ?up|open|run|play|pause|spotify|music|directions?|navigate|"
    r"my (day|tasks?|todo|notes?|calendar|inbox|boss|team|manager|tickets?|messages?|dms?|mentions?|files?|docs?)|"
    r"github|figma|confluence|salesforce|brex|sentry|trip|route|location|where am i|volume|stop|quiet|hush)\b|@|https?:|www\.|\.com\b", re.I)
_NEEDS_LIVE = re.compile(   # live or time-bound facts a local model would invent
    r"\b(weather|news|forecast|traffic|today|last (?:night|week|month|year)|recent(?:ly)?|won|winner|ago|tomorrow|tonight|yesterday|now|latest|current|currently|right now|"
    r"this (week|month|year)|next (week|month)|price|stock|score|find|check|files?|docs?|create|schedule[ds]?)\b", re.I)
_REWRITE = re.compile(r"^(?:please |can you |could you |jhacvis[, ]+)*(?:fix|correct|proofread|rewrite|reword|rephrase|paraphrase|translate|summari[sz]e|shorten|simplify|make (?:this|it|that))\b", re.I)

# Language, writing and explanation tasks a small local model does well.
_PLAIN_TASK = re.compile(
    r"^(?:please |can you |could you |jhacvis[, ]+)*(?:"
    r"(?:fix|correct|proofread|check) (?:the |my |this )?(?:grammar|spelling|wording|tone|sentence|text|writing)|proofread|rewrite|reword|rephrase|paraphrase|"
    r"translate|summari[sz]e|shorten|simplify|make (?:this|it|that) (?:shorter|longer|simpler|clearer|more|less|sound|polite|formal|casual)|"
    r"explain|define|what(?:'s| is| are| does)\b.*\b(?:mean|means|difference)\b|what(?:'s| is) (?:the )?(?:difference|meaning)|difference between|"
    r"how (?:do|does|can) (?:i|you|we|a|an|the)\b|why (?:do|does|is|are|did)\b|(?:give|suggest|brainstorm|list) (?:me )?(?:some )?(?:\d+ )?(?:ideas?|names?|synonyms?|examples?|options?)|"
    r"synonym|how do you (?:say|spell)|calculate|convert|what(?:'s| is) \d|\d+\s*[-+*/x%^]\s*\d+|"
    r"write (?:me )?(?:a |an )?(?:short |quick |polite )?(?:message|note|poem|caption|story|joke|haiku|reply text|summary|paragraph|intro)|"
    r"tell me (?:a |an )?(?:joke|fun fact|story)|"
    r"(?:hi|hello|hey|thanks|thank you|good (?:morning|afternoon|evening)|how are you|who are you|what can you do)\b)", re.I)


_SIMPLE_Q = re.compile(   # a short general-knowledge question: who/what/when/where/which/how many... or a yes/no fact
    r"^(?:please |can you tell me |could you tell me |jhacvis[, ]+)*(?:(?:who|whose|when|where|which) \w+|what(?:'s| is| are| was| were| did| does| do)\b|"
    r"how (?:many|much|old|tall|far|long|big|fast|deep|high|heavy)\b|(?:is|are|was|were|does|do|did|can|could) (?:the |a |an )?\w+)", re.I)
_PERSONAL = re.compile(r"\b(my|mine|our|ours|me|we|us|here|nearby|near|jhacvis's|your)\b", re.I)


def simple_inquiry(text: str) -> bool:
    """A one-line general question ("who wrote Hamlet?", "how many days in a leap year?") the small local model can answer."""
    t = text.strip()
    return len(t) <= 110 and len(t.split()) <= 18 and t.count("\n") == 0 and bool(_SIMPLE_Q.match(t)) and not _PERSONAL.search(t)


def plain_chat(text: str) -> bool:
    """True for a clearly plain-language request that needs no tools or personal data. When unsure, False (Claude answers)."""
    t = re.sub(r"^\[\[\w+(?::\w+)?\]\]\s*", "", text.strip())
    if text.lstrip().startswith(("[[scope:", MARK_CLAUDE)) or not t or len(t) > 2500:
        return False   # a Slack/Jira chat tab, or an explicit "ask Claude"
    first = t.split("\n", 1)[0]
    first = first.strip()
    if _NEEDS_DATA.search(t if len(t) < 400 else first):
        return False
    if not _REWRITE.match(first) and _NEEDS_LIVE.search(first):   # text to rewrite may mention "yesterday"; a question about it may not
        return False
    return bool(_PLAIN_TASK.match(first)) or simple_inquiry(first)


_ollama_started = [0.0]


def _ollama_up() -> bool:
    import httpx
    try:
        return httpx.get(OLLAMA_URL + "/api/tags", timeout=1.5).status_code == 200
    except httpx.HTTPError:
        return False


def local_ready() -> bool:
    """Ollama is switched on, running (started on demand, at most once a minute) and has the model."""
    import httpx
    if os.environ.get("JHACVIS_LOCAL") == "off":
        return False
    if not _ollama_up():
        import shutil, subprocess, time
        exe = shutil.which("ollama") or "/opt/homebrew/bin/ollama"
        if time.time() - _ollama_started[0] < 60 or not os.path.exists(exe):
            return False
        _ollama_started[0] = time.time()
        try:
            subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            return False
        for _ in range(12):
            time.sleep(0.5)
            if _ollama_up():
                break
        else:
            return False
    try:
        names = [m.get("name", "") for m in httpx.get(OLLAMA_URL + "/api/tags", timeout=3).json().get("models", [])]
    except (httpx.HTTPError, ValueError):
        return False
    return any(n == LOCAL_MODEL or n.split(":")[0] == LOCAL_MODEL for n in names)


def local_reply(history: list[tuple[str, str]], text: str) -> str:
    """Answer with the local model. Raises GeminiError (a short message) on any problem, including NEEDS_CLAUDE."""
    import httpx
    msgs = [{"role": "system", "content": LOCAL_SYSTEM}]
    msgs += [{"role": "user" if r == "user" else "assistant", "content": t.strip()[:MAX_CHARS]} for r, t in history[-MAX_TURNS:] if t.strip()]
    msgs.append({"role": "user", "content": re.sub(r"^\[\[\w+(?::\w+)?\]\]\s*", "", text.strip())[:MAX_CHARS]})
    try:
        r = httpx.post(OLLAMA_URL + "/api/chat", timeout=90, json={
            "model": LOCAL_MODEL, "messages": msgs, "stream": False, "keep_alive": "20m",
            "options": {"num_predict": 700, "temperature": 0.4}})
    except httpx.HTTPError as e:
        raise GeminiError(f"local AI: {type(e).__name__}") from None
    if r.status_code != 200:
        raise GeminiError(f"local AI: HTTP {r.status_code}")
    try:
        out = ((r.json().get("message") or {}).get("content") or "").strip()
    except ValueError:
        raise GeminiError("local AI: unreadable response") from None
    if not out or "NEEDS_CLAUDE" in out:
        raise GeminiError("local AI passed")
    return out
