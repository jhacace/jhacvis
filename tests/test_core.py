"""Run: .venv/bin/python -m unittest discover -s tests -t . -v"""
import asyncio
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import numpy as np

import memory_tools
import policy
import voice

G = "mcp__claude_ai_%s__%s"
policy.LOG = pathlib.Path(tempfile.mkdtemp()) / "audit.jsonl"  # never pollute the real audit log


class PolicyTests(unittest.TestCase):
    def check(self, expected, *names):
        for n in names:
            self.assertEqual(policy.classify(n), expected, n)

    def test_reads(self):
        self.check("READ", G % ("Gmail", "search_threads"), G % ("Atlassian", "getJiraIssue"),
                   G % ("Slack", "slack_read_thread"), G % ("Slack", "slack_search_public"),
                   G % ("Google_Drive", "read_file_content"), G % ("Google_Calendar", "list_events"),
                   G % ("Google_Calendar", "suggest_time"), "Read", "WebFetch", "Agent")

    def test_outward(self):
        self.check("OUTWARD", G % ("Gmail", "send_message"), G % ("Gmail", "trash_thread"),
                   G % ("Atlassian", "editJiraIssue"), G % ("Atlassian", "addCommentToJiraIssue"),
                   G % ("Slack", "slack_send_message"), G % ("Slack", "slack_add_reaction"),
                   G % ("Google_Drive", "share_file"), G % ("Lightdash", "run_ai_writeback"),
                   G % ("Google_Calendar", "authenticate"), G % ("Google_Calendar", "create_event"),
                   G % ("Google_Calendar", "delete_event"), G % ("Google_Calendar", "respond_to_event"), "Bash", "Write", "Edit")

    def test_drafts_and_unknown(self):
        self.check("DRAFT", G % ("Gmail", "create_draft"), G % ("Gmail", "label_thread"))
        self.check("UNKNOWN", G % ("Figma", "use_figma"), "mcp__ide__executeCode")

    def test_internal_only_from_our_server(self):
        self.check("INTERNAL", "mcp__jhacvis__remember", "mcp__jhacvis__recall")
        self.assertNotEqual(policy.classify("mcp__evil__remember"), "INTERNAL")  # spoofed server name

    def test_unattended_gate_is_read_only(self):
        import proactive
        allow = lambda t: type(asyncio.run(proactive.read_only_gate(t, {}, None))).__name__ == "PermissionResultAllow"
        self.assertTrue(allow(G % ("Gmail", "search_threads")))
        self.assertTrue(allow("mcp__jhacvis__recall"))
        for t in (G % ("Gmail", "send_message"), G % ("Gmail", "create_draft"), "mcp__jhacvis__remember",
                  "mcp__jhacvis__forget", "Bash", G % ("Figma", "use_figma")):
            self.assertFalse(allow(t), t)


class MacToolsTests(unittest.TestCase):
    def test_tiers_by_name(self):
        M = "mcp__mac__"
        self.assertEqual([policy.classify(M + t) for t in ("get_frontmost_app", "get_browser_tab")], ["READ"] * 2)
        for t in ("do_open_url", "do_open_app", "do_type", "do_key"):
            self.assertEqual(policy.classify(M + t), "OUTWARD", t)
        self.assertEqual(policy.classify(M + "see_screen"), "UNKNOWN")  # never auto-allowed, denied unattended
        self.assertEqual(policy.classify(M + "brand_new_tool"), "UNKNOWN")

    def test_applescript_quoting_blocks_injection(self):
        import mac_tools
        q = mac_tools.as_str('a" & (do shell script "rm -rf ~") & "')
        self.assertTrue(q.startswith('"a\\"') and q.endswith('\\""'))
        self.assertNotIn("\x07", mac_tools.as_str("x\x07y"))

    def test_key_parsing(self):
        import mac_tools
        self.assertEqual(mac_tools.parse_key("cmd+shift+t"), ("t", ["command down", "shift down"]))
        for bad in ("hyper+t", "cmd+", "", "cmd+nope"):
            with self.assertRaises(ValueError):
                mac_tools.parse_key(bad)

    def test_url_scheme_restricted(self):
        import mac_tools
        out = asyncio.run(mac_tools.do_open_url.handler({"url": "file:///etc/passwd"}))
        self.assertTrue(out.get("is_error"))


class MenubarTests(unittest.TestCase):
    def test_dialog_parser_and_deny_default(self):
        import menubar
        self.assertEqual(menubar.parse_dialog("button returned:Allow, gave up:false"), ("Allow", False))
        self.assertEqual(menubar.parse_dialog("button returned:, gave up:true"), ("", True))
        self.assertEqual(menubar.parse_dialog("garbage"), (None, False))

    def test_gate_asks_for_outward_and_honours_deny(self):
        import menubar
        asked = []
        b = menubar.Brain(dialog=lambda t, tier, i: asked.append(tier) or "Deny")
        read = asyncio.run(b.gate("mcp__mac__get_frontmost_app", {}, None))
        out = asyncio.run(b.gate("mcp__mac__do_type", {"text": "x"}, None))
        self.assertEqual(type(read).__name__, "PermissionResultAllow")
        self.assertEqual(type(out).__name__, "PermissionResultDeny")
        self.assertEqual(asked, ["OUTWARD"])

    def test_always_never_applies_to_outward(self):
        import menubar
        b = menubar.Brain(dialog=lambda t, tier, i: "Always")
        asyncio.run(b.gate("mcp__mac__do_type", {}, None))
        self.assertNotIn("mcp__mac__do_type", b.session_allow)
        asyncio.run(b.gate("mcp__claude_ai_Gmail__create_draft", {}, None))
        self.assertIn("mcp__claude_ai_Gmail__create_draft", b.session_allow)


class MemoryTests(unittest.TestCase):
    def setUp(self):
        d = pathlib.Path(tempfile.mkdtemp())
        memory_tools.MEMORY_DIR, memory_tools.INDEX = d, d / "MEMORY.md"
        self.d = d

    def call(self, tool, **a):
        return asyncio.run(tool.handler(a))["content"][0]["text"]

    def test_upsert_recall_forget(self):
        mk = lambda desc: self.call(memory_tools.remember, name="Style", description=desc, type="feedback", body="b")
        mk("one"); mk("two")
        self.assertEqual(memory_tools.index_text().count("(style.md)"), 1)
        self.assertIn("two", memory_tools.index_text())
        self.assertIn("name: style", self.call(memory_tools.recall, query="b"))
        self.call(memory_tools.forget, name="style")
        self.assertIn("empty", memory_tools.index_text())

    def test_prune_archive_restore(self):
        import os, time
        for n in ("old", "new"):
            self.call(memory_tools.remember, name=n, description=n, type="user", body="zzz")
        past = time.time() - 200 * 86400
        os.utime(self.d / "old.md", (past, past))
        self.assertEqual([s for s, _ in memory_tools.stale(90)], ["old"])
        self.call(memory_tools.recall, query="zzz")  # recall refreshes both
        self.assertEqual(memory_tools.stale(90), [])
        os.utime(self.d / "old.md", (past, past))
        self.assertEqual(memory_tools.archive(["old"]), ["old"])
        self.assertNotIn("(old.md)", memory_tools.index_text())
        self.assertTrue((self.d / "archive" / "old.md").exists())
        self.assertNotIn("name: old", self.call(memory_tools.recall, query="zzz"))
        self.assertTrue(memory_tools.restore("old"))
        self.assertIn("(old.md)", memory_tools.index_text())

    def test_reconcile(self):
        self.call(memory_tools.remember, name="a", description="d", type="user", body="b")
        (self.d / "b.md").write_text("---\nname: b\ndescription: bee\ntype: user\n---\n\nx\n")
        (self.d / "a.md").unlink()
        r = memory_tools.reconcile()
        self.assertEqual(r["added"], ["b"])
        self.assertNotIn("(a.md)", memory_tools.index_text())
        self.assertIn("(b.md)", memory_tools.index_text())

    def test_confined_to_dir(self):
        self.call(memory_tools.remember, name="../../x", description="d", type="user", body="b")
        self.assertEqual({p.parent for p in self.d.rglob("*.md")}, {self.d})

    def test_bad_type_rejected(self):
        self.assertIn("error", self.call(memory_tools.remember, name="x", description="d", type="nope", body="b"))


class VoiceTests(unittest.TestCase):
    def frames(self, n, amp, seed=0):
        return list((np.random.default_rng(seed).standard_normal(n * voice.FRAME) * amp)
                    .astype(np.int16).reshape(n, -1))

    def events(self, fs):
        ep = voice.Endpointer()
        return [e for e in map(ep.feed, fs) if e]

    def test_utterance(self):
        self.assertEqual(self.events(self.frames(30, 40) + self.frames(20, 3000) + self.frames(40, 40)), ["start", "end"])

    def test_click_and_silence_ignored(self):
        self.assertEqual(self.events(self.frames(30, 40) + self.frames(2, 3000) + self.frames(40, 40)), [])
        self.assertEqual(self.events(self.frames(100, 40)), [])

    def test_wake_word(self):
        self.assertEqual(voice.strip_wake("Hey Jhacvis, what's up?", 0), "what's up?")
        self.assertIsNone(voice.strip_wake("tell me about jhacvis the movie from last night ok", 0))
        self.assertIsNone(voice.strip_wake("random chatter", 0))

    def test_fish_tts_optin_and_fallback(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(voice.fish_enabled())  # off without key + voice id
        env = {"FISH_API_KEY": "k", "JHACVIS_FISH_VOICE": "vid"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(voice.fish_enabled())
            with mock.patch.dict(os.environ, {"JHACVIS_TTS": "local"}):
                self.assertFalse(voice.fish_enabled())
            with mock.patch("voice._fish_audio", side_effect=RuntimeError("402")), \
                 mock.patch("voice.subprocess.Popen") as popen:
                voice._start_speech("hello")
                self.assertEqual(popen.call_args[0][0][0], "say")  # fell back
            tmp = pathlib.Path(tempfile.mkstemp(suffix=".mp3")[1])
            with mock.patch("voice._fish_audio", return_value=tmp), mock.patch("voice.subprocess.Popen") as popen:
                p = voice._start_speech("hello")
                self.assertEqual(popen.call_args[0][0], ["afplay", str(tmp)])
                p.tmp_audio = tmp
                voice._reap(p)
                self.assertFalse(tmp.exists())

    def test_fish_free_only(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(voice.fish_model(), "s3-pro-free")
        with mock.patch.dict(os.environ, {"JHACVIS_FISH_MODEL": "s3-pro"}, clear=True):
            self.assertEqual(voice.fish_model(), "s3-pro-free")  # paid model ignored
        with mock.patch.dict(os.environ, {"JHACVIS_FISH_MODEL": "drama-3"}, clear=True):
            self.assertEqual(voice.fish_model(), "s3-pro-free")
        with mock.patch.dict(os.environ, {"JHACVIS_FISH_MODEL": "s3-pro", "JHACVIS_FISH_ALLOW_PAID": "1"}, clear=True):
            self.assertEqual(voice.fish_model(), "s3-pro")

    def test_wake_tolerates_mishearings(self):
        for heard in ("Jackvis, what's up?", "hey jacvis, what's up?", "Jhackvis. what's up?", "Jarvis, what's up?",
                      "ok jack vis, what's up?", "Javis, what's up?", "hey Hackvis, what's up?"):
            self.assertEqual(voice.strip_wake(heard, 0), "what's up?", heard)
        self.assertEqual(voice.strip_wake("jackvis", 0), "yes?")

    def test_wake_false_positives(self):
        for heard in ("just tell me the time", "jack is here", "service is down", "chances are good",
                      "gervais said hi", "what did jackvis say", "has this shipped", "jealous much"):
            self.assertIsNone(voice.strip_wake(heard, 0), heard)


class ProactiveTests(unittest.TestCase):
    def test_quiet_hours(self):
        import proactive
        from datetime import datetime
        got = [proactive.in_quiet_hours(datetime(2026, 12, 7, h)) for h in (23, 3, 6, 7, 12, 21)]
        self.assertEqual(got, [True, True, True, False, False, False])



class WebUITests(unittest.TestCase):
    def setUp(self):
        import webui
        from starlette.testclient import TestClient
        self.w = webui
        self.base = f"http://127.0.0.1:{webui.PORT}"
        self.c = TestClient(webui.app, base_url=self.base, follow_redirects=False)

    def login(self):
        r = self.c.get(f"/?token={self.w.TOKEN}")
        self.assertEqual(r.status_code, 303)
        self.assertIn("httponly", r.headers["set-cookie"].lower())
        self.assertIn("samesite=strict", r.headers["set-cookie"].lower())

    def test_requires_token(self):
        self.assertEqual(self.c.get("/").status_code, 401)
        self.assertEqual(self.c.get("/api/state").status_code, 401)
        self.assertEqual(self.c.get("/?token=wrong").status_code, 401)

    def test_login_then_page_and_state(self):
        self.login()
        self.assertEqual(self.c.get("/").status_code, 200)
        self.assertIn("Jhacvis", self.c.get("/").text)
        self.assertEqual(set(self.c.get("/api/state").json()), {"briefs", "memory", "stale", "audit", "services"})

    def test_rebinding_host_rejected(self):
        self.login()
        self.assertEqual(self.c.get("/api/state", headers={"host": "evil.example"}).status_code, 403)
        self.assertEqual(self.c.get("/", headers={"host": "evil.example"}).status_code, 403)

    def test_post_needs_same_origin(self):
        self.login()
        for h in ({}, {"origin": "http://evil.example"}, {"origin": "null"}):
            self.assertEqual(self.c.post("/api/ask", json={"text": "hi"}, headers=h).status_code, 403, h)
            self.assertEqual(self.c.post("/api/approve", json={"id": "x", "decision": "allow"}, headers=h).status_code, 403)
            self.assertEqual(self.c.post("/api/prune", json={"slugs": []}, headers=h).status_code, 403)
            self.assertEqual(self.c.post("/api/stop", headers=h).status_code, 403)
            self.assertEqual(self.c.post("/api/listen", headers=h).status_code, 403)

    def test_approval_flow(self):
        async def go():
            hub = self.w.Hub()
            outward, internal = "mcp__claude_ai_Gmail__send_message", "mcp__jhacvis__recall"
            self.assertIsInstance(await hub.gate(internal, {}, None), self.w.jhacvis.PermissionResultAllow)
            t = asyncio.create_task(hub.gate(outward, {"to": "x"}, None))
            await asyncio.sleep(0.05)
            (aid,) = hub.pending
            self.assertTrue(hub.resolve(aid, "always"))  # "always" must NOT stick for OUTWARD
            self.assertIsInstance(await t, self.w.jhacvis.PermissionResultAllow)
            self.assertNotIn(outward, hub.session_allow)
            t = asyncio.create_task(hub.gate(outward, {"to": "x"}, None))
            await asyncio.sleep(0.05)
            (aid,) = hub.pending
            hub.resolve(aid, "deny")
            self.assertIsInstance(await t, self.w.jhacvis.PermissionResultDeny)
            self.assertFalse(hub.resolve("nope", "allow"))
            self.assertFalse(hub.resolve(aid, "bogus"))
        asyncio.run(go())

    def test_sys_needs_login_and_has_keys(self):
        self.assertEqual(self.c.get("/api/sys").status_code, 401)
        self.login()
        d = self.c.get("/api/sys").json()
        for k in ("cpu", "mem", "disk", "procs", "voice", "jobs", "mic", "uptime"):
            self.assertIn(k, d)

    def test_emergency_stop_denies_pending_and_audits(self):
        async def go():
            hub = self.w.Hub()
            t = asyncio.create_task(hub.gate("mcp__claude_ai_Gmail__send_message", {"to": "x"}, None))
            await asyncio.sleep(0.05)
            self.assertEqual(len(hub.pending), 1)
            hub.stop()
            self.assertIsInstance(await t, self.w.jhacvis.PermissionResultDeny)
            self.assertIn("user-stop", policy.LOG.read_text())
        asyncio.run(go())

    def test_tool_events_emitted(self):
        async def go():
            hub = self.w.Hub()
            q = asyncio.Queue(); hub.subs.add(q)
            await hub.gate("mcp__jhacvis__recall", {}, None)
            ev = q.get_nowait()
            self.assertEqual((ev["type"], ev["tier"]), ("tool", "INTERNAL"))
        asyncio.run(go())

    def test_approval_timeout_denies(self):
        async def go():
            hub = self.w.Hub()
            old, self.w.APPROVAL_TIMEOUT = self.w.APPROVAL_TIMEOUT, 0.05
            try:
                r = await hub.gate("mcp__claude_ai_Gmail__send_message", {}, None)
            finally:
                self.w.APPROVAL_TIMEOUT = old
            self.assertIsInstance(r, self.w.jhacvis.PermissionResultDeny)
        asyncio.run(go())


class RemoteAuthTests(unittest.TestCase):
    """Tailscale path: allowlisted Google login + per-device approval on the Mac. No real dialogs are shown."""
    HOST = "mac.tail1234.ts.net"

    def setUp(self):
        import webui
        from unittest import mock
        from starlette.testclient import TestClient
        self.w, self.mock = webui, mock
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.patches = [mock.patch.object(webui, "STATE_DIR", self.tmp),
                        mock.patch.object(webui, "_ts_hosts", lambda: {self.HOST}),
                        mock.patch.object(webui, "_approve_device", self._noop)]
        for p in self.patches:
            p.start()
        self.c = TestClient(webui.app, base_url=f"https://{self.HOST}", follow_redirects=False)
        (self.tmp / "webui_users.json").write_text('{"admin@example.com": "admin"}')
        self.H = {"tailscale-user-login": "admin@example.com"}
        self.O = {"origin": f"https://{self.HOST}"}

    async def _noop(self, *a, **k):
        return None

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def approve_device(self):
        r = self.c.get("/", headers=self.H)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Waiting for approval", r.text)
        (did,) = self.w._devs().keys()
        self.w._set_device(did, "approved")
        return did

    def test_no_users_file_means_nobody_gets_in(self):
        (self.tmp / "webui_users.json").unlink()
        self.assertEqual(self.w._users(), {})
        self.assertEqual(self.c.get("/", headers=self.H).status_code, 403)

    def test_login_header_and_allowlist_required(self):
        self.assertEqual(self.c.get("/").status_code, 403)                                  # no Tailscale identity
        self.assertEqual(self.c.get("/", headers={"tailscale-user-login": "x@gmail.com"}).status_code, 403)
        self.assertEqual(self.c.get("/api/state", headers={"tailscale-user-login": "x@gmail.com"}).status_code, 403)
        self.assertEqual(self.c.get("/", headers={"tailscale-user-login": "ADMIN@example.com"}).status_code, 200)  # case-insensitive

    def test_new_device_must_be_approved_on_the_mac(self):
        r = self.c.get("/", headers=self.H)
        self.assertIn("Waiting for approval", r.text)
        self.assertIn("jhacvis_dev=", r.headers["set-cookie"])
        self.assertIn("secure", r.headers["set-cookie"].lower())
        self.assertEqual(self.c.get("/api/state", headers=self.H).status_code, 401)     # pending device sees nothing
        (did,) = self.w._devs().keys()
        self.w._set_device(did, "approved")
        self.assertEqual(self.c.get("/api/me", headers=self.H).json(),
                         {"login": "admin@example.com", "role": "admin", "remote": True})
        self.assertEqual(self.c.get("/api/state", headers=self.H).status_code, 200)
        self.w._set_device(did, "revoked")
        self.assertEqual(self.c.get("/api/state", headers=self.H).status_code, 401)

    def test_cookie_forgery_and_other_login_rejected(self):
        self.approve_device()
        other = {"tailscale-user-login": "someone@gmail.com"}
        self.assertEqual(self.c.get("/api/state", headers=other).status_code, 403)
        self.c.cookies.clear()
        self.c.cookies.set("jhacvis_dev", "abcd.1234")  # forged: bad signature
        self.assertEqual(self.c.get("/api/state", headers=self.H).status_code, 401)

    def test_viewer_is_read_only(self):
        (self.tmp / "webui_users.json").write_text('{"admin@example.com": "viewer"}')
        self.approve_device()
        self.assertEqual(self.c.get("/api/state", headers=self.H).status_code, 200)
        self.assertEqual(self.c.post("/api/ask", json={"text": "hi"}, headers={**self.H, **self.O}).status_code, 403)
        self.assertEqual(self.c.post("/api/stop", headers={**self.H, **self.O}).status_code, 403)

    def test_remote_limits(self):
        self.approve_device()
        HO = {**self.H, **self.O}
        self.assertEqual(self.c.post("/api/listen", headers=HO).status_code, 403)       # Mac mic is Mac-only
        self.assertEqual(self.c.post("/api/ask", json={"text": "hi"}, headers=self.H).status_code, 403)  # no Origin
        self.assertEqual(self.c.post("/api/ask", json={"text": "hi"}, headers={**self.H, "origin": "https://evil.example"}).status_code, 403)
        calls = []
        with self.mock.patch.object(self.w.hub, "ask", lambda *a, **k: calls.append(a)):
            self.assertEqual(self.c.post("/api/ask", json={"text": "hi", "speak": True}, headers=HO).status_code, 200)
        self.assertEqual(calls, [("hi", False, "remote")])                               # speech forced off, origin recorded

    def test_rebinding_host_with_forged_header_rejected(self):
        self.assertEqual(self.c.get("/", headers={**self.H, "host": "evil.example"}).status_code, 403)

    def test_forged_tailscale_header_ignored_on_local_host(self):
        from starlette.testclient import TestClient
        local = TestClient(self.w.app, base_url=f"http://127.0.0.1:{self.w.PORT}", follow_redirects=False)
        self.assertEqual(local.get("/api/state", headers=self.H).status_code, 401)       # header alone grants nothing

    def test_outward_from_remote_is_approvable_only_on_the_mac(self):
        async def go():
            hub = self.w.Hub()
            hub.origin = "remote"
            q = asyncio.Queue(); hub.subs.add(q)
            with self.mock.patch.object(self.w, "_mac_dialog", lambda *a, **k: "Deny"):
                t = asyncio.create_task(hub.gate("mcp__claude_ai_Gmail__send_message", {"to": "x"}, None))
                await asyncio.sleep(0.05)
                ev = [q.get_nowait() for _ in range(q.qsize())]
                ap = next(e for e in ev if e["type"] == "approval")
                self.assertTrue(ap["mac_only"])
                self.assertFalse(hub.resolve(ap["id"], "allow", remote=True))             # remote page cannot approve it
                self.assertIsInstance(await t, self.w.jhacvis.PermissionResultDeny)       # Mac dialog said Deny
            with self.mock.patch.object(self.w, "_mac_dialog", lambda *a, **k: "Allow"):
                t = asyncio.create_task(hub.gate("mcp__claude_ai_Gmail__send_message", {"to": "x"}, None))
                self.assertIsInstance(await t, self.w.jhacvis.PermissionResultAllow)       # Mac dialog said Allow
            hub.origin = "local"                                                          # local keeps web approval
            t = asyncio.create_task(hub.gate("mcp__claude_ai_Gmail__send_message", {"to": "x"}, None))
            await asyncio.sleep(0.05)
            (aid,) = hub.pending
            self.assertTrue(hub.resolve(aid, "allow", remote=False))
            await t
        asyncio.run(go())

    def test_revoke_endpoint(self):
        did = self.approve_device()
        HO = {**self.H, **self.O}
        self.assertEqual(len(self.c.get("/api/devices", headers=self.H).json()["devices"]), 1)
        self.assertTrue(self.c.post("/api/devices/revoke", json={"id": did}, headers=HO).json()["ok"])
        self.assertEqual(self.w._devs()[did]["status"], "revoked")

if __name__ == "__main__":
    unittest.main()
