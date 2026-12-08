#!/usr/bin/env python3
"""Jhacvis in the menu bar: global hotkey, Ask box, approval dialogs, background-job switch.

  .venv/bin/python menubar.py

Hotkey (default Ctrl+Option+Space, override with JHACVIS_HOTKEY e.g. '<cmd>+<shift>+j'):
press to talk (auto-stops when you stop speaking), press again to cancel.
Replies arrive as a notification and are spoken. Approvals are native dialogs that default to Deny.

macOS permissions (System Settings > Privacy & Security), for the app that launches this
(Terminal / VS Code / iTerm): Microphone, Input Monitoring + Accessibility (hotkey, typing),
Screen Recording (see_screen).
"""
import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import rumps

import jhacvis
import mac_tools
import policy
import voice

HOME = Path(__file__).parent
JOBS = ("watch", "prep")   # scheduled jobs the menu can pause; brief and wrap run only on request
HOTKEY = os.environ.get("JHACVIS_HOTKEY", "<ctrl>+<alt>+<space>")
EXTRA_PROMPT = ("\n\nInterface: you are running from the Mac menu bar. Your reply is shown as a notification "
                "and spoken aloud: answer in 1-2 short sentences; put anything longer in a brief summary and "
                "offer to elaborate. Approvals appear as dialogs the user clicks.\n")


# ------------------------------------------------------------------ helpers (testable, no GUI)
def notify(title: str, body: str) -> None:
    subprocess.run(["osascript", "-e",
                    f"display notification {mac_tools.as_str(body[:240])} with title {mac_tools.as_str(title)}"])


def parse_dialog(output: str) -> tuple[str | None, bool]:
    """'button returned:Allow, gave up:false' -> ('Allow', False)."""
    btn = gave = None
    for part in output.strip().split(","):
        k, _, v = part.strip().partition(":")
        if k == "button returned":
            btn = v
        elif k == "gave up":
            gave = v == "true"
    return btn, bool(gave)


def ask_dialog(tool_name: str, tier: str, tool_input: dict) -> str:
    """Native approval dialog. Returns 'Allow', 'Always' or 'Deny'. Anything odd -> Deny."""
    short = policy.short(tool_name).replace("_", " ")
    preview = json.dumps(tool_input, default=str)
    preview = preview[:600] + ("..." if len(preview) > 600 else "")
    warn = {"OUTWARD": "This is visible to others or controls your Mac.", "DRAFT": "This creates something.",
            "UNKNOWN": "This tool is unclassified."}[tier]
    buttons = '{"Deny", "Allow"}' if tier == "OUTWARD" else '{"Deny", "Allow", "Always"}'
    script = (f'display dialog {mac_tools.as_str(f"Jhacvis wants to: {short}\n\n{preview}\n\n{warn}")} '
              f'with title "Jhacvis approval" buttons {buttons} default button "Deny" cancel button "Deny" '
              f'with icon caution giving up after 90')
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if r.returncode != 0:
        return "Deny"  # cancel (-128) or any error
    btn, gave_up = parse_dialog(r.stdout)
    return "Deny" if gave_up or btn not in ("Allow", "Always") else btn


class Brain:
    """One persistent Jhacvis conversation on a background asyncio loop."""

    def __init__(self, dialog=ask_dialog):
        self.dialog = dialog
        self.session_allow: set[str] = set()
        self.loop = asyncio.new_event_loop()
        self.client = None
        self.lock = None
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    async def gate(self, tool_name: str, tool_input: dict, _ctx):
        tier = policy.classify(tool_name)
        if tier in ("READ", "INTERNAL"):
            policy.audit(tool_name, tier, "auto-allow", tool_input, "menubar")
            return jhacvis.PermissionResultAllow()
        if tool_name in self.session_allow and tier != "OUTWARD":
            policy.audit(tool_name, tier, "session-allow", tool_input, "menubar")
            return jhacvis.PermissionResultAllow()
        ans = await asyncio.to_thread(self.dialog, tool_name, tier, tool_input)
        if ans == "Always" and tier != "OUTWARD":
            self.session_allow.add(tool_name)
        ok = ans in ("Allow", "Always")
        policy.audit(tool_name, tier, "user-allow" if ok else "user-deny", tool_input, "menubar")
        return jhacvis.PermissionResultAllow() if ok else jhacvis.PermissionResultDeny(message="User declined.")

    async def _ask(self, text: str) -> str:
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:  # one request at a time
            if self.client is None:
                self.client = jhacvis.ClaudeSDKClient(
                    options=jhacvis.make_options(None, gate=self.gate, extra_prompt=EXTRA_PROMPT))
                await self.client.connect()
            await self.client.query(text)
            out: list[str] = []
            async for msg in self.client.receive_response():
                if isinstance(msg, jhacvis.AssistantMessage):
                    out += [b.text for b in msg.content if isinstance(b, jhacvis.TextBlock) and b.text.strip()]
                elif isinstance(msg, jhacvis.ResultMessage) and msg.is_error:
                    out.append(f"Error: {msg.result}")
            return "\n".join(out).strip() or "(no reply)"

    def ask(self, text: str, timeout: float = 600) -> str:
        return asyncio.run_coroutine_threadsafe(self._ask(text), self.loop).result(timeout)


# ------------------------------------------------------------------ the app
class JhacvisApp(rumps.App):
    def __init__(self):
        super().__init__("Jhacvis", title="◉", quit_button=None)
        self.brain = Brain()
        self.busy = threading.Event()
        self.cancel = threading.Event()
        self.status = rumps.MenuItem("Ready", callback=None)
        self.jobs_item = rumps.MenuItem("Background jobs: on", callback=self.toggle_jobs)
        self.menu = [
            self.status, None,
            rumps.MenuItem("Ask Jhacvis…", callback=self.ask_box),
            rumps.MenuItem("Talk now", callback=lambda _: self.start_voice()),
            None,
            rumps.MenuItem("Open latest brief", callback=self.open_brief),
            rumps.MenuItem("Run brief now", callback=lambda _: self.run_job("brief")),
            rumps.MenuItem("Run wrap-up now", callback=lambda _: self.run_job("wrap")),
            rumps.MenuItem("Run watch now", callback=lambda _: self.run_job("watch")),
            self.jobs_item, None,
            rumps.MenuItem("Open terminal Jhacvis", callback=self.open_terminal),
            rumps.MenuItem("Quit Jhacvis", callback=lambda _: rumps.quit_application()),
        ]
        self.refresh_jobs_label()
        self.start_hotkey()

    # -- state
    def set_state(self, title: str, text: str) -> None:
        self.title, self.status.title = title, text

    # -- hotkey
    def start_hotkey(self) -> None:
        try:
            from pynput import keyboard
            self.hotkeys = keyboard.GlobalHotKeys({HOTKEY: self.start_voice})
            self.hotkeys.start()
            self.status.title = f"Ready (hotkey {HOTKEY})"
        except Exception as e:
            self.status.title = "Ready (hotkey unavailable: grant Input Monitoring)"
            print("hotkey error:", e, file=sys.stderr)

    # -- voice path
    def start_voice(self) -> None:
        if self.busy.is_set():
            self.cancel.set()  # pressing again cancels listening
            return
        self.busy.set()
        self.cancel.clear()
        threading.Thread(target=self.voice_worker, daemon=True).start()

    def voice_worker(self) -> None:
        try:
            self.set_state("🎙", "Listening…")
            voice.hush()
            timer = threading.Timer(25, self.cancel.set)
            timer.start()
            wav = voice.listen_utterance(stop=self.cancel)
            timer.cancel()
            if wav is None:
                self.set_state("◉", "Ready" if not self.cancel.is_set() else "Cancelled")
                return
            self.set_state("⏳", "Transcribing…")
            text = voice.transcribe(wav).strip()
            if not text:
                self.set_state("◉", "Didn't catch that")
                return
            self.respond(text)
        except Exception as e:
            self.set_state("⚠️", f"Error: {type(e).__name__}")
            notify("Jhacvis error", str(e))
        finally:
            self.busy.clear()

    def respond(self, text: str) -> None:
        self.set_state("⏳", f"Thinking: {text[:40]}")
        reply = self.brain.ask(text)
        self.last_reply = reply
        notify("Jhacvis", reply)
        voice.say_queued(reply)
        self.set_state("◉", f"Last: {reply[:50]}")

    # -- menu actions (main thread)
    def ask_box(self, _) -> None:
        w = rumps.Window("What do you need?", "Ask Jhacvis", dimensions=(360, 24), ok="Ask", cancel="Cancel")
        r = w.run()
        if r.clicked and r.text.strip() and not self.busy.is_set():
            self.busy.set()

            def go():
                try:
                    self.respond(r.text.strip())
                except Exception as e:
                    self.set_state("⚠️", f"Error: {type(e).__name__}")
                    notify("Jhacvis error", str(e))
                finally:
                    self.busy.clear()
            threading.Thread(target=go, daemon=True).start()

    def open_brief(self, _) -> None:
        briefs = sorted((HOME / "briefs").glob("*.md"))
        subprocess.run(["open", str(briefs[-1])] if briefs else ["open", str(HOME / "briefs")])

    def run_job(self, job: str) -> None:
        self.set_state("⏳", f"Running {job}…")

        def go():
            subprocess.run([str(HOME / ".venv/bin/python"), str(HOME / "proactive.py"), job], cwd=HOME)
            self.set_state("◉", f"{job} finished")
        threading.Thread(target=go, daemon=True).start()

    def open_terminal(self, _) -> None:
        cmd = f"cd {HOME} && .venv/bin/python jhacvis.py --voice --resume"
        subprocess.run(["osascript", "-e", f'tell application "Terminal" to do script {mac_tools.as_str(cmd)}',
                        "-e", 'tell application "Terminal" to activate'])

    # -- background jobs switch
    def _plist(self, job: str) -> Path:
        return Path.home() / "Library/LaunchAgents" / f"com.jhacvis.{job}.plist"

    def jobs_loaded(self) -> bool:
        out = subprocess.run(["launchctl", "list"], capture_output=True, text=True).stdout
        return "com.jhacvis." in out

    def refresh_jobs_label(self) -> None:
        self.jobs_item.title = f"Background jobs: {'on' if self.jobs_loaded() else 'paused'} (click to toggle)"

    def toggle_jobs(self, _) -> None:
        uid = os.getuid()
        on = self.jobs_loaded()
        for j in JOBS:
            p = self._plist(j)
            if not p.exists():
                continue
            subprocess.run(["launchctl", "bootout" if on else "bootstrap", f"gui/{uid}", str(p)],
                           capture_output=True)
        self.refresh_jobs_label()
        notify("Jhacvis", "Background jobs paused" if on else "Background jobs resumed")


if __name__ == "__main__":
    JhacvisApp().run()
