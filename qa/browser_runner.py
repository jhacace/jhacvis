"""Browser step execution with Playwright (sync API; the engine runs in a worker thread). Records console errors,
failed network requests, a screenshot on failure and a Playwright trace (open with `playwright show-trace`)."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

from .models import Step


class BrowserUnavailable(RuntimeError):
    pass


class Browser:
    def __init__(self, headless: bool = True, host_ok: Callable[[str], bool] = lambda u: True):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise BrowserUnavailable("playwright is not installed (pip install playwright && playwright install chromium)") from e
        self._pw = sync_playwright().start()
        try:
            self._browser = self._pw.chromium.launch(headless=headless)
        except Exception as e:  # missing browser binary etc.
            self._pw.stop()
            raise BrowserUnavailable(f"could not launch Chromium: {str(e).splitlines()[0][:200]}") from e
        self.host_ok = host_ok
        self.ctx = self.page = None
        self.console: list[str] = []
        self.netfail: list[str] = []

    def close(self) -> None:
        for c in (self._browser, self._pw):
            try:
                c.close() if c is self._browser else c.stop()
            except Exception:
                pass

    # ---- per-case lifecycle
    def open_case(self) -> None:
        self.console, self.netfail = [], []
        self.ctx = self._browser.new_context(viewport={"width": 1280, "height": 800})
        self.ctx.tracing.start(screenshots=True, snapshots=True, sources=False)
        # Block navigation/requests to hosts the plan did not allow (a page cannot widen the plan's reach).
        self.ctx.route("**/*", lambda route: route.continue_() if self.host_ok(route.request.url) else route.abort("blockedbyclient"))
        self.page = self.ctx.new_page()
        self.page.on("console", lambda m: self.console.append(f"{m.type}: {m.text}"[:300]) if m.type in ("error", "warning") else None)
        self.page.on("pageerror", lambda e: self.console.append(f"pageerror: {e}"[:300]))
        self.page.on("requestfailed", lambda r: self.netfail.append(f"{r.method} {r.url} FAILED {r.failure}"[:300]))
        self.page.on("response", lambda r: self.netfail.append(f"{r.request.method} {r.url} -> {r.status}"[:300]) if r.status >= 400 else None)

    def close_case(self, trace_path: Path | None) -> None:
        try:
            if trace_path:
                trace_path.parent.mkdir(parents=True, exist_ok=True)
                self.ctx.tracing.stop(path=str(trace_path))
            else:
                self.ctx.tracing.stop()
        except Exception:
            pass
        try:
            self.ctx.close()
        except Exception:
            pass

    def screenshot(self, path: Path) -> bool:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=str(path), full_page=True)
            return True
        except Exception:
            return False

    # ---- steps
    def run(self, step: Step, url: str | None, value: str | None, shot: Path) -> dict:
        t0 = time.perf_counter()
        p, a, to = self.page, step.action, step.timeout_ms
        try:
            if a == "goto":
                if not self.host_ok(url):
                    return {"ok": False, "error": False, "detail": f"host not allowed by plan: {url}", "ms": 0, "evidence": []}
                p.goto(url, timeout=to, wait_until="load")
            elif a == "click":
                p.click(step.selector, timeout=to)
            elif a == "fill":
                p.fill(step.selector, value or "", timeout=to)
            elif a == "press":
                p.keyboard.press(value)
            elif a == "select":
                p.select_option(step.selector, value, timeout=to)
            elif a == "wait_visible":
                p.wait_for_selector(step.selector, state="visible", timeout=to)
            elif a == "expect_visible":
                p.wait_for_selector(step.selector, state="visible", timeout=to)
            elif a == "expect_hidden":
                p.wait_for_selector(step.selector, state="hidden", timeout=to)
            elif a == "expect_text":
                loc = p.locator(step.selector).first
                loc.wait_for(state="attached", timeout=to)
                deadline = time.time() + to / 1000
                txt = ""
                while time.time() < deadline:
                    txt = loc.inner_text(timeout=to)
                    if value in txt:
                        break
                    time.sleep(0.1)
                else:
                    return {"ok": False, "error": False, "detail": f"{step.selector} text {txt[:120]!r} lacks {value!r}",
                            "ms": int((time.perf_counter() - t0) * 1000), "evidence": []}
            elif a == "expect_url":
                p.wait_for_url(re.compile(re.escape(value)), timeout=to)
            elif a == "expect_count":
                n = p.locator(step.selector).count()
                if n != step.count:
                    return {"ok": False, "error": False, "detail": f"{step.selector}: expected {step.count} matches, found {n}",
                            "ms": int((time.perf_counter() - t0) * 1000), "evidence": []}
            elif a == "screenshot":
                self.screenshot(shot)
                return {"ok": True, "error": False, "detail": "screenshot saved", "ms": int((time.perf_counter() - t0) * 1000), "evidence": [str(shot)]}
            return {"ok": True, "error": False, "detail": "ok", "ms": int((time.perf_counter() - t0) * 1000), "evidence": []}
        except Exception as e:  # Playwright timeouts / selector errors are test failures, not engine crashes
            msg = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
            return {"ok": False, "error": False, "detail": f"{type(e).__name__}: {msg}",
                    "ms": int((time.perf_counter() - t0) * 1000), "evidence": []}
