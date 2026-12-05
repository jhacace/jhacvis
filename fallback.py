"""Backup AI: a chain of other AIs answers (chat only) when Claude is unavailable.

Order (first one that answers wins; only providers whose key is set are used):
  gemini      Google Gemini            GEMINI_API_KEY      free tier
  groq        Groq (OpenAI gpt-oss)    GROQ_API_KEY        free tier, very fast  (the key you already use for speech)
  openrouter  OpenRouter free models   OPENROUTER_API_KEY  free models
  mistral     Mistral                  MISTRAL_API_KEY     free "experiment" plan
  openai      ChatGPT / OpenAI         OPENAI_API_KEY      PAID: only used if JHACVIS_ALLOW_PAID_AI=1
Change the order or pick a subset with JHACVIS_FALLBACKS="groq,gemini".

Deliberately limited so a fallback can never widen what Jhacvis can do:
  - NO tools, NO connectors, NO approvals, NO memory read or write. It is plain question-and-answer.
  - Only the recent chat transcript (your messages and the answers) is sent to Google, never your memory
    index, briefs, calendar, email or tool results.
  - Off unless GEMINI_API_KEY is set; JHACVIS_FALLBACK=off disables it even then.
Note: on Google's free tier, content may be used to improve their products (see their terms).
"""
import os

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

# OpenAI-compatible chat providers: (label, url, key variable, default model, free?)
COMPAT = {
    "groq": ("Groq · gpt-oss", "https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY",
             os.environ.get("JHACVIS_GROQ_MODEL", "openai/gpt-oss-120b"), True),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY",
                   os.environ.get("JHACVIS_OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"), True),
    "mistral": ("Mistral", "https://api.mistral.ai/v1/chat/completions", "MISTRAL_API_KEY",
                os.environ.get("JHACVIS_MISTRAL_MODEL", "mistral-small-latest"), True),
    "openai": ("ChatGPT", "https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY",
               os.environ.get("JHACVIS_OPENAI_MODEL", "gpt-4o-mini"), False),
}
DEFAULT_ORDER = ("gemini", "groq", "openrouter", "mistral", "openai")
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
            _, _, keyvar, _, free = COMPAT[name]
            ok = bool(os.environ.get(keyvar, "").strip()) and (free or os.environ.get("JHACVIS_ALLOW_PAID_AI") == "1")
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
    """Ask an OpenAI-compatible provider (Groq, OpenRouter, Mistral, ChatGPT). Key-free error messages."""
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
                429: "rate limit reached", 503: "service busy"}.get(r.status_code, "request failed")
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
