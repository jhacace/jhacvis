"""Preview surface backend: lets Jhacvis put anything on the stage (the orb panel) instead of the orb.

Kinds: image (https URL fetched safely by the server, or approved local file), link (https page: opens in the browser), file (approved local
image/html/pdf/markdown/text), text (inline markdown), qa (a QA approval request with Approve/Deny).
Local files are served only from the folders in ROOTS (never arbitrary paths); remote content is shown sandboxed
with no access to the Jhacvis page, cookies or tokens.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlparse

from claude_agent_sdk import create_sdk_mcp_server, tool

HOME = Path(__file__).parent
ROOTS = [HOME / "state" / "qa_runs", HOME / "state" / "previews", HOME / "briefs", HOME / "out", HOME / "public"]
EXT_KIND = {".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image",
            ".html": "html", ".htm": "html", ".pdf": "pdf", ".md": "md", ".txt": "md", ".log": "md", ".json": "md"}
MAX_TEXT = 20_000

_emit: Callable[[dict], None] | None = None


def set_emitter(fn: Callable[[dict], None]) -> None:
    global _emit
    _emit = fn


def safe_path(p: str) -> Path | None:
    """Resolve p (absolute, or relative to a root) to a real file inside ROOTS with an allowed extension, else None."""
    try:
        cand = Path(p).expanduser()
        cands = [cand] if cand.is_absolute() else [HOME / cand] + [r / cand for r in ROOTS]
        for c in cands:
            rp = c.resolve()
            if rp.is_file() and rp.suffix.lower() in EXT_KIND and any(rp.is_relative_to(r.resolve()) for r in ROOTS):
                return rp
    except (OSError, ValueError):
        pass
    return None


def _public_host(host: str) -> bool:
    import ipaddress, socket
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for i in infos:
        ip = ipaddress.ip_address(i[4][0])
        if not ip.is_global:      # loopback, private, link-local, multicast, reserved...
            return False
    return bool(infos)


def fetch_remote_image(url: str, limit: int = 8_000_000) -> tuple[bytes, str]:
    import httpx
    u = urlparse(str(url))
    if u.scheme != "https" or not u.hostname or u.username or u.password or (u.port not in (None, 443)):
        raise ValueError("only plain https addresses can be previewed")
    if not _public_host(u.hostname):
        raise ValueError("that address is not a public website")
    try:
        with httpx.stream("GET", url, timeout=10, follow_redirects=False, headers={"User-Agent": "Jhacvis-preview"}) as r:
            ct = r.headers.get("content-type", "").split(";")[0].strip().lower()
            if r.status_code != 200 or ct not in ("image/png", "image/jpeg", "image/gif", "image/webp"):
                raise ValueError(f"not a previewable image (HTTP {r.status_code}, {ct or 'unknown type'})")
            buf = bytearray()
            for chunk in r.iter_bytes():
                buf += chunk
                if len(buf) > limit:
                    raise ValueError("image is too large to preview")
            return bytes(buf), ct
    except httpx.HTTPError as e:
        raise ValueError(f"could not fetch it ({type(e).__name__})") from None


def file_url(rp: Path) -> str:
    return "/api/preview/file?p=" + quote(str(rp), safe="")


def build_event(src: str = "", text: str = "", title: str = "", kind: str = "") -> dict:
    """Validate and normalise a preview request into an SSE event. Raises ValueError with a user-safe message."""
    title = " ".join(str(title).split())[:120]
    if text:
        return {"type": "preview", "kind": "text", "text": str(text)[:MAX_TEXT], "title": title or "Preview"}
    src = str(src).strip()
    if src.lower().startswith(("http://", "https://")):
        u = urlparse(src)
        if u.scheme != "https" or not u.hostname:
            raise ValueError("only https:// addresses can be previewed")
        k = kind or ("image" if Path(u.path).suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp") else "link")
        if k == "image":      # loaded by the server through fetch_remote_image(), never straight from the page
            return {"type": "preview", "kind": "image", "url": "/api/preview/remote?u=" + quote(src, safe=""), "title": title or u.hostname}
        if k in ("link", "page"):   # web pages open in the browser: sites mostly refuse framing, and the page's CSP forbids it
            return {"type": "preview", "kind": "link", "href": src, "title": title or u.hostname}
        raise ValueError("a web address previews as image or link")
    rp = safe_path(src)
    if not rp:
        raise ValueError("that file is not in a previewable folder (QA runs, briefs, out, public) or has an unsupported type")
    k = EXT_KIND[rp.suffix.lower()]
    return {"type": "preview", "kind": k, "url": file_url(rp), "title": title or rp.name}


def show(**kw) -> dict:
    ev = build_event(**kw)
    if _emit:
        _emit(ev)
    return ev


def _ok(t): return {"content": [{"type": "text", "text": t}]}
def _err(t): return {"content": [{"type": "text", "text": f"error: {t}"}], "is_error": True}


@tool("show_preview",
      "Show something to the user on the main stage (it replaces the orb until they close it). Give EITHER src: an https "
      "address of an image or web page, or a file path inside state/qa_runs, briefs, out or public (screenshots, reports, "
      "html, pdf, markdown); OR text: markdown to display. Optional title. Use it whenever seeing beats reading: "
      "screenshots, reports, charts, pages.",
      {"src": str, "text": str, "title": str})
async def show_preview(args: dict) -> dict:
    try:
        ev = show(src=args.get("src", ""), text=args.get("text", ""), title=args.get("title", ""))
        return _ok(f"showing {ev['kind']} on the stage")
    except ValueError as e:
        return _err(str(e))


server = create_sdk_mcp_server(name="preview", version="1.0.0", tools=[show_preview])
