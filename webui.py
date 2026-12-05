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
import secrets
import sys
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
TOKEN = secrets.token_urlsafe(32)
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

    def emit(self, ev: dict) -> None:
        if ev["type"] in ("user", "assistant", "error"):
            self.history.append(ev)
            self.history[:] = self.history[-200:]
        for q in list(self.subs):
            q.put_nowait(ev)

    async def gate(self, tool_name: str, tool_input: dict, _ctx):
        tier = policy.classify(tool_name)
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
                    elif isinstance(msg, jhacvis.ResultMessage) and msg.is_error:
                        self.emit({"type": "error", "text": f"Error: {msg.result}"})
                if speak and said:
                    await asyncio.to_thread(_speak, "\n".join(said))
            except Exception as e:  # noqa: BLE001 - surface to the UI, reset the client
                self.emit({"type": "error", "text": f"{type(e).__name__}: {e}"})
                client = None
            finally:
                self.emit({"type": "done"})

    def ask(self, text: str, speak: bool) -> None:
        if self.worker is None or self.worker.done():
            self.worker = asyncio.get_running_loop().create_task(self.run())
        self.emit({"type": "user", "text": text})
        self.emit({"type": "busy"})
        self.inbox.put_nowait((text, speak))


def _speak(text: str) -> None:
    import voice  # lazy: starts the speech worker thread
    voice.speak(text)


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
        r.set_cookie("jhacvis", TOKEN, httponly=True, samesite="strict", path="/")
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
    audit = []
    if policy.LOG.exists():
        for line in policy.LOG.read_text().splitlines()[-40:]:
            try:
                audit.append(json.loads(line))
            except ValueError:
                pass
    return {"briefs": briefs, "memory": mem, "stale": old, "audit": audit[::-1]}


async def state(request):
    if (err := _guard(request)):
        return err
    return JSONResponse(await asyncio.to_thread(_state))


async def prune(request):
    if (err := _guard(request, post=True)):
        return err
    body = await request.json()
    slugs = [str(s) for s in body.get("slugs", [])][:200]
    return JSONResponse({"archived": memory_tools.archive(slugs)})


app = Starlette(routes=[
    Route("/", index), Route("/api/events", events), Route("/api/ask", ask, methods=["POST"]),
    Route("/api/approve", approve, methods=["POST"]), Route("/api/state", state),
    Route("/api/prune", prune, methods=["POST"]),
])

PAGE = (HOME / "webui.html").read_text() if (HOME / "webui.html").exists() else "webui.html missing"


def main() -> None:
    import uvicorn
    url = f"http://127.0.0.1:{PORT}/?token={TOKEN}"
    print(f"Jhacvis web UI: {url}\n(Ctrl+C to stop; the link works for this run only)", file=sys.stderr)
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
