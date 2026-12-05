#!/usr/bin/env python3
"""Jhacvis local web UI: chat, approvals, today's brief, memory (with prune), audit log.

  .venv/bin/python webui.py            starts on http://127.0.0.1:8765 and opens your browser

Security model (a web page that can drive an agent with tools is an attack surface):
  - binds to 127.0.0.1 only
  - a random per-launch token; the opening URL sets an HttpOnly SameSite=Strict cookie, then redirects
  - Host header must be 127.0.0.1/localhost:<port> (blocks DNS rebinding)
  - every POST must carry a same-origin Origin header (blocks cross-site requests)
  - approvals use the same tier policy as the REPL; OUTWARD actions never get "Always"
  - all text from the agent, briefs and memory is rendered with textContent (never as HTML)
"""
import asyncio
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.routing import Route

import jhacvis
import memory_tools
import policy

HOME = Path(__file__).parent
PORT = int(os.environ.get("JHACVIS_PORT", "8765"))


def _load_token() -> str:
    """Persist the login token (mode 0600, in gitignored state/) so your browser login survives restarts."""
    f = HOME / "state" / "webui_token"
    try:
        t = f.read_text().strip()
        if len(t) >= 32:
            return t
    except OSError:
        pass
    t = secrets.token_urlsafe(32)
    f.parent.mkdir(exist_ok=True)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(t)
    return t


TOKEN = _load_token()
APPROVAL_TIMEOUT = 300  # seconds; no answer = Deny
EXTRA_PROMPT = ("\n\nInterface: you are in a local web chat. Normal chat replies are fine (a short paragraph or a "
                "few bullets). Approvals appear as cards the user clicks.\n")


class Hub:
    """Single-user session: one agent conversation, a worker task, SSE subscribers, pending approvals."""

    def __init__(self):
        self.subs: set[asyncio.Queue] = set()
        self.history: list[dict] = []
        self.pending: dict[str, asyncio.Future] = {}
        self.session_allow: set[str] = set()
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.worker: asyncio.Task | None = None
        self.listening = False

    def emit(self, ev: dict) -> None:
        if ev["type"] in ("user", "assistant", "error"):
            self.history.append(ev)
            self.history[:] = self.history[-200:]
        for q in list(self.subs):
            q.put_nowait(ev)

    async def gate(self, tool_name: str, tool_input: dict, _ctx):
        tier = policy.classify(tool_name)
        self.emit({"type": "tool", "name": policy.short(tool_name).replace("_", " "), "tier": tier,
                   "t": time.strftime("%H:%M:%S")})
        if tier in ("READ", "INTERNAL"):
            policy.audit(tool_name, tier, "auto-allow", tool_input, "web")
            return jhacvis.PermissionResultAllow()
        if tool_name in self.session_allow and tier != "OUTWARD":
            policy.audit(tool_name, tier, "session-allow", tool_input, "web")
            return jhacvis.PermissionResultAllow()
        aid = secrets.token_hex(4)
        fut = asyncio.get_running_loop().create_future()
        self.pending[aid] = fut
        preview = json.dumps(tool_input, default=str)
        self.emit({"type": "approval", "id": aid, "tool": tool_name, "tier": tier,
                   "name": policy.short(tool_name).replace("_", " "),
                   "preview": preview[:600] + ("..." if len(preview) > 600 else "")})
        try:
            ans = await asyncio.wait_for(fut, APPROVAL_TIMEOUT)
        except asyncio.TimeoutError:
            ans = "deny"
        finally:
            self.pending.pop(aid, None)
            self.emit({"type": "approval_done", "id": aid})
        if ans == "always" and tier != "OUTWARD":
            self.session_allow.add(tool_name)
        ok = ans in ("allow", "always")
        policy.audit(tool_name, tier, "user-allow" if ok else "user-deny", tool_input, "web")
        return jhacvis.PermissionResultAllow() if ok else jhacvis.PermissionResultDeny(message="User declined.")

    def resolve(self, aid: str, decision: str) -> bool:
        fut = self.pending.get(aid)
        if not fut or fut.done() or decision not in ("allow", "always", "deny"):
            return False
        fut.set_result(decision)
        return True

    async def run(self) -> None:
        """Long-lived worker: the SDK client is created and used inside this one task."""
        client = None
        while True:
            text, speak = await self.inbox.get()
            try:
                if client is None:
                    client = jhacvis.ClaudeSDKClient(
                        options=jhacvis.make_options(None, gate=self.gate, extra_prompt=EXTRA_PROMPT))
                    await client.connect()
                await client.query(text)
                said: list[str] = []
                async for msg in client.receive_response():
                    if isinstance(msg, jhacvis.AssistantMessage):
                        for b in msg.content:
                            if isinstance(b, jhacvis.TextBlock) and b.text.strip():
                                said.append(b.text)
                                self.emit({"type": "assistant", "text": b.text})
                                if speak:  # start talking as each block arrives (queued, in order)
                                    _speak(b.text)
                    elif isinstance(msg, jhacvis.ResultMessage) and msg.is_error:
                        self.emit({"type": "error", "text": f"Error: {msg.result}"})
            except Exception as e:  # noqa: BLE001 - surface to the UI, reset the client
                self.emit({"type": "error", "text": f"{type(e).__name__}: {e}"})
                client = None
            finally:
                self.emit({"type": "done"})

    def stop(self) -> None:
        """Emergency stop: deny pending approvals, cancel the running task, drop queued work, silence voice.
        The conversation restarts fresh on the next message."""
        for fut in list(self.pending.values()):
            if not fut.done():
                fut.set_result("deny")
        if self.worker and not self.worker.done():
            self.worker.cancel()
        self.worker = None
        while not self.inbox.empty():
            self.inbox.get_nowait()
        try:
            import voice
            voice.hush()
        except Exception:  # noqa: BLE001
            pass
        policy.audit("emergency_stop", "READ", "user-stop", {}, "web")
        self.emit({"type": "error", "text": "Stopped. Current task cancelled; the next message starts a fresh conversation."})
        self.emit({"type": "done"})

    async def listen(self) -> None:
        """Push-to-talk on the Mac's mic (same pipeline as --voice), then ask with spoken replies."""
        if self.listening:
            return
        self.listening = True
        self.emit({"type": "listening", "on": True})
        try:
            import voice
            stop = threading.Event()
            timer = threading.Timer(25, stop.set)  # give up if nothing is said
            timer.start()
            try:
                wav = await asyncio.to_thread(voice.listen_utterance, stop)
            finally:
                timer.cancel()
            if wav is None:
                self.emit({"type": "error", "text": "Didn't hear anything."})
            else:
                text = (await asyncio.to_thread(voice.transcribe, wav)).strip()
                if text:
                    self.ask(text, True)
                else:
                    self.emit({"type": "error", "text": "Couldn't make out what you said."})
        except Exception as e:  # noqa: BLE001
            self.emit({"type": "error", "text": f"Mic error: {type(e).__name__}: {e}"})
        finally:
            self.listening = False
            self.emit({"type": "listening", "on": False})

    def ask(self, text: str, speak: bool) -> None:
        if self.worker is None or self.worker.done():
            self.worker = asyncio.get_running_loop().create_task(self.run())
        self.emit({"type": "user", "text": text})
        self.emit({"type": "busy"})
        self.inbox.put_nowait((text, speak))


def _speak(text: str) -> None:
    import voice  # lazy: starts the speech worker thread
    voice.say_queued(text)  # worker thread fetches audio and plays in order; never blocks the UI


hub = Hub()


# ---------------------------------------------------------------- auth
def _guard(request, post: bool = False):
    """Return an error response, or None if the request is allowed."""
    host = request.headers.get("host", "")
    if host not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
        return PlainTextResponse("bad host", status_code=403)
    cookie = request.cookies.get("jhacvis", "")
    if not secrets.compare_digest(cookie, TOKEN):
        return PlainTextResponse("unauthorized: open the URL printed by webui.py", status_code=401)
    if post:
        origin = request.headers.get("origin", "")
        if origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return PlainTextResponse("bad origin", status_code=403)
    return None


# ---------------------------------------------------------------- routes
async def index(request):
    host = request.headers.get("host", "")
    if host not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
        return PlainTextResponse("bad host", status_code=403)
    tok = request.query_params.get("token")
    if tok is not None:
        if not secrets.compare_digest(tok, TOKEN):
            return PlainTextResponse("bad token", status_code=401)
        r = RedirectResponse("/", status_code=303)
        r.set_cookie("jhacvis", TOKEN, httponly=True, samesite="strict", path="/", max_age=30 * 86400)
        return r
    if (err := _guard(request)):
        return err
    return HTMLResponse(PAGE, headers={"Cache-Control": "no-store", "Content-Security-Policy":
                                       "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'"})


async def events(request):
    if (err := _guard(request)):
        return err
    from sse_starlette.sse import EventSourceResponse

    q: asyncio.Queue = asyncio.Queue()
    hub.subs.add(q)

    async def gen():
        try:
            yield {"data": json.dumps({"type": "history", "items": hub.history,
                                       "pending": [{"id": i} for i in hub.pending]})}
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), 15)
                    yield {"data": json.dumps(ev)}
                except asyncio.TimeoutError:
                    yield {"comment": "ping"}
        finally:
            hub.subs.discard(q)
    return EventSourceResponse(gen())


async def ask(request):
    if (err := _guard(request, post=True)):
        return err
    body = await request.json()
    text = str(body.get("text", "")).strip()
    if not text:
        return JSONResponse({"error": "empty"}, status_code=400)
    hub.ask(text[:8000], bool(body.get("speak")))
    return JSONResponse({"ok": True})


async def approve(request):
    if (err := _guard(request, post=True)):
        return err
    body = await request.json()
    return JSONResponse({"ok": hub.resolve(str(body.get("id", "")), str(body.get("decision", "")))})


def _state() -> dict:
    briefs = []
    bdir = HOME / "briefs"
    if bdir.exists():
        for f in sorted(bdir.glob("*.md"), reverse=True)[:4]:
            briefs.append({"name": f.stem, "text": f.read_text()[:8000]})
    mem = [l[2:] for l in memory_tools._read_index()]
    old = [{"slug": s, "days": d} for s, d in memory_tools.stale(memory_tools.DEFAULT_STALE_DAYS)]
    audit, audit_all = [], []
    if policy.LOG.exists():
        for line in policy.LOG.read_text().splitlines()[-400:]:
            try:
                audit_all.append(json.loads(line))
            except ValueError:
                pass
        audit = audit_all[-40:]
    services: dict[str, dict] = {}
    for a in audit_all:
        m = re.match(r"mcp__claude_ai_([^_]+(?:_[^_]+)*?)__", a.get("tool", ""))
        if m:
            sv = services.setdefault(m[1].replace("_", " "), {"calls": 0})
            sv["calls"] += 1
            sv["last"], sv["ok"] = a["t"][11:16], a["decision"] != "user-deny"
    return {"briefs": briefs, "memory": mem, "stale": old, "audit": audit[::-1],
            "services": [{"name": k, **v} for k, v in sorted(services.items(), key=lambda kv: -kv[1]["calls"])]}


async def state(request):
    if (err := _guard(request)):
        return err
    return JSONResponse(await asyncio.to_thread(_state))


STARTED = time.time()


def _run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=4).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _host_uptime() -> int | None:
    m = re.search(r"sec = (\d+)", _run("sysctl", "-n", "kern.boottime"))
    return int(time.time() - int(m[1])) if m else None


def _sys() -> dict:
    """Real Mac stats for the monitor panel (macOS tools; any field may be None)."""
    ncpu = os.cpu_count() or 1
    cpu = min(100.0, os.getloadavg()[0] / ncpu * 100)
    mem = None
    vm, total = _run("vm_stat"), _run("sysctl", "-n", "hw.memsize").strip()
    if vm and total.isdigit():
        page = int((re.search(r"page size of (\d+)", vm) or [0, 16384])[1])
        pages = lambda k: int((re.search(rf"{k}:\s+(\d+)", vm) or [0, 0])[1])
        used = (pages("Pages active") + pages("Pages wired down") + pages("Pages occupied by compressor")) * page
        mem = min(100.0, used / int(total) * 100)
    du = shutil.disk_usage("/")
    batt = None
    m = re.search(r"(\d+)%", _run("pmset", "-g", "batt"))
    if m:
        batt = int(m[1])
    procs = []
    for line in _run("ps", "-Aceo", "pcpu=,rss=,comm=", "-r").splitlines()[:6]:
        parts = line.split(None, 2)
        if len(parts) == 3:
            procs.append({"name": parts[2][:22], "cpu": float(parts[0]), "mb": int(parts[1]) // 1024})
    jobs = sum(1 for l in _run("launchctl", "list").splitlines() if "com.jhacvis." in l)
    import voice  # lazy: only for the engine label
    return {"cpu": round(cpu, 1), "mem": None if mem is None else round(mem, 1),
            "disk": round(du.used / du.total * 100, 1), "batt": batt, "procs": procs[:5],
            "voice": "Fish Audio (free)" if voice.fish_enabled() else "macOS " + voice.VOICE,
            "uptime": int(time.time() - STARTED), "jobs": jobs, "mic": os.environ.get("JHACVIS_MIC", ":default"),
            "host_uptime": _host_uptime()}


async def sysinfo(request):
    if (err := _guard(request)):
        return err
    return JSONResponse(await asyncio.to_thread(_sys))


async def stop(request):
    if (err := _guard(request, post=True)):
        return err
    hub.stop()
    return JSONResponse({"ok": True})


async def listen(request):
    if (err := _guard(request, post=True)):
        return err
    if hub.listening:
        return JSONResponse({"ok": False})
    asyncio.get_running_loop().create_task(hub.listen())
    return JSONResponse({"ok": True})


async def prune(request):
    if (err := _guard(request, post=True)):
        return err
    body = await request.json()
    slugs = [str(s) for s in body.get("slugs", [])][:200]
    return JSONResponse({"archived": memory_tools.archive(slugs)})


app = Starlette(routes=[
    Route("/", index), Route("/api/events", events), Route("/api/ask", ask, methods=["POST"]),
    Route("/api/approve", approve, methods=["POST"]), Route("/api/state", state),
    Route("/api/prune", prune, methods=["POST"]), Route("/api/sys", sysinfo),
    Route("/api/stop", stop, methods=["POST"]), Route("/api/listen", listen, methods=["POST"]),
])

PAGE = (HOME / "webui.html").read_text() if (HOME / "webui.html").exists() else "webui.html missing"


def main() -> None:
    import uvicorn
    url = f"http://127.0.0.1:{PORT}/?token={TOKEN}"
    print(f"Jhacvis web UI: {url}\n(Ctrl+C to stop. The login is saved in your browser for 30 days.)", file=sys.stderr)
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
