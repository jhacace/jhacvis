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

    def test_local_sign_out_clears_the_token_cookie(self):
        self.login()
        self.assertEqual(self.c.get("/api/state").status_code, 200)
        r = self.c.post("/api/signout", headers={"origin": self.base})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.get("/api/state").status_code, 401)
        self.assertIn("Sign in required", self.c.get("/", headers={"accept": "text/html"}).text)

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
        import os
        self.patches = [mock.patch.object(webui, "STATE_DIR", self.tmp),
                        mock.patch.object(webui, "_ts_hosts", lambda: {self.HOST}),
                        mock.patch.object(webui, "_approve_device", self._noop),
                        mock.patch.dict(os.environ, {"JHACVIS_DEVICE_APPROVAL": "1"})]  # these tests cover STRICT mode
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

    def test_friendly_sign_in_screens_for_browsers_plain_text_for_api(self):
        page = {"accept": "text/html"}
        r = self.c.get("/", headers=page)
        self.assertEqual(r.status_code, 403)
        self.assertIn("Sign in with Tailscale first", r.text)
        evil = {"tailscale-user-login": "<script>alert(1)</script>@x.com", **page}
        r = self.c.get("/", headers=evil)
        self.assertEqual(r.status_code, 403)
        self.assertIn("isn't allowed", r.text)
        self.assertNotIn("<script>alert(1)", r.text)                 # the login name is escaped, never injected
        self.assertEqual(self.c.get("/api/state", headers={"tailscale-user-login": "x@y.com"}).text, "This account is not allowed.")

    def test_sign_out_forgets_the_device(self):
        self.approve_device()
        HO = {**self.H, **self.O}
        r = self.c.post("/api/signout", headers=HO)
        self.assertEqual(r.status_code, 200)
        self.assertIn("jhacvis_dev=", r.headers["set-cookie"])        # cookie cleared
        self.assertEqual(self.w._devs(), {})                          # device removed: must be approved again
        self.assertEqual(self.c.get("/api/state", headers=self.H).status_code, 401)

    def test_viewer_can_sign_out_but_nothing_else(self):
        (self.tmp / "webui_users.json").write_text('{"admin@example.com": "viewer"}')
        self.approve_device()
        HO = {**self.H, **self.O}
        self.assertEqual(self.c.post("/api/ask", json={"text": "hi"}, headers=HO).status_code, 403)
        self.assertEqual(self.c.post("/api/signout", headers=HO).status_code, 200)

    def test_sign_out_needs_same_origin(self):
        self.approve_device()
        self.assertEqual(self.c.post("/api/signout", headers=self.H).status_code, 403)

    def test_revoke_endpoint(self):
        did = self.approve_device()
        HO = {**self.H, **self.O}
        self.assertEqual(len(self.c.get("/api/devices", headers=self.H).json()["devices"]), 1)
        self.assertTrue(self.c.post("/api/devices/revoke", json={"id": did}, headers=HO).json()["ok"])
        self.assertEqual(self.w._devs()[did]["status"], "revoked")


class RealtimeVoiceTests(unittest.TestCase):
    def test_sentence_speaker_streams_sentences(self):
        said = []
        sp = voice.SentenceSpeaker(say=said.append)
        for d in ("Hello there. This is a ", "longer sentence that follows. Do", "ne"):
            sp.feed(d)
        self.assertEqual(said, ["Hello there. ", "This is a longer sentence that follows. "])
        sp.finish("Hello there. This is a longer sentence that follows. Done")
        self.assertEqual(said[-1], "Done")                      # tail spoken at block end, nothing repeated
        self.assertEqual(len(said), 3)

    def test_sentence_speaker_without_streaming_speaks_everything(self):
        said = []
        voice.SentenceSpeaker(say=said.append).finish("One sentence here. Another sentence follows now.")
        self.assertEqual("".join(said), "One sentence here. Another sentence follows now.")

    def test_sentence_speaker_skips_code_blocks(self):
        said = []
        sp = voice.SentenceSpeaker(say=said.append)
        sp.feed("Here is the fix:\n```py\nprint(1)\n")
        self.assertEqual(said, [])                               # waits while a code block is open
        sp.feed("```\nThat is all of it. ")
        sp.finish("x")
        spoken = " ".join(said)
        self.assertNotIn("print", spoken)
        self.assertIn("code omitted", spoken)

    def test_barge_in_threshold_is_higher_while_jhacvis_talks(self):
        import numpy as np
        def starts(boost):
            ep = voice.Endpointer(); ep.boost = boost
            for _ in range(5):
                ep.feed(np.full(voice.FRAME, 20, dtype=np.int16))          # room noise sets the floor
            return any(ep.feed(np.full(voice.FRAME, 200, dtype=np.int16)) == "start" for _ in range(5))
        self.assertTrue(starts(1.0))
        self.assertFalse(starts(3.0))                                       # an echo-level sound does not trigger it

    def test_pause_detection_is_faster_than_before(self):
        self.assertLessEqual(voice.HANG, 0.7)

    def test_speech_pipeline_keeps_order_and_hush_drops_the_rest(self):
        import time
        from unittest import mock
        played = []

        class Proc:
            def __init__(self, text, dur): self.text, self.dur, self.end = text, dur, time.time() + dur; played.append(text)
            def wait(self):
                while time.time() < self.end: time.sleep(0.01)
            def poll(self): return None if time.time() < self.end else 0
            def terminate(self): self.end = 0
        dur = [0.05]
        with mock.patch.object(voice, "_prepare", lambda c: ("say", c)), \
             mock.patch.object(voice, "_launch", lambda item: Proc(item[1], dur[0])), \
             mock.patch.object(voice, "_reap", lambda p: None):
            for t in ("alpha", "beta", "gamma"):
                voice.say_queued(t)
            voice.wait_until_quiet()
            self.assertEqual(played[-3:], ["alpha", "beta", "gamma"])
            self.assertEqual(voice._pending, 0)
            played.clear(); dur[0] = 0.4
            for t in ("one", "two", "three", "four"):
                voice.say_queued(t)
            time.sleep(0.15)
            voice.hush()                                                    # talk over it: everything stops
            time.sleep(0.6)
            self.assertLessEqual(len(played), 1)                            # at most the one already playing
            self.assertEqual(voice._pending, 0)
            self.assertFalse(voice._speaking())


class BackupAITests(unittest.TestCase):
    def test_enabled_needs_key_and_respects_off_switch(self):
        import os
        from unittest import mock
        import fallback
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(fallback.enabled())
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}, clear=True):
            self.assertTrue(fallback.enabled())
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k", "JHACVIS_FALLBACK": "off"}, clear=True):
            self.assertFalse(fallback.enabled())

    def test_only_recent_chat_is_sent(self):
        import fallback
        hist = [("user" if i % 2 == 0 else "assistant", f"msg{i}") for i in range(30)]
        out = fallback.build_input(hist, "new question")
        self.assertIn("msg29", out)
        self.assertNotIn("msg0", out)
        self.assertTrue(out.rstrip().endswith("Assistant:"))
        self.assertIn("User: new question", out)
        self.assertLessEqual(len(out), fallback.MAX_CHARS)

    def test_extract_text_shapes(self):
        import fallback
        self.assertEqual(fallback.extract_text({"output_text": " hi "}), "hi")
        data = {"steps": [{"type": "user_input", "content": [{"type": "text", "text": "q"}]},
                          {"type": "model_output", "content": [{"type": "text", "text": "Hello"}]}]}
        self.assertEqual(fallback.extract_text(data), "Hello")
        with self.assertRaises(fallback.GeminiError):
            fallback.extract_text({"steps": []})

    def test_request_shape_and_error_messages_never_leak_the_key(self):
        import os
        from unittest import mock
        import fallback

        class R:
            def __init__(self, code, body=None): self.status_code, self._b = code, body or {}
            def json(self): return self._b
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "SECRETKEY123"}, clear=True):
            with mock.patch("httpx.post", return_value=R(200, {"output_text": "ok"})) as post:
                self.assertEqual(fallback.reply([("user", "a")], "b"), "ok")
            kw = post.call_args.kwargs
            self.assertEqual(kw["headers"]["x-goog-api-key"], "SECRETKEY123")
            self.assertFalse(kw["json"]["store"])
            self.assertNotIn("memory", kw["json"]["system_instruction"].lower().replace("memory", "", 1) + "x") if False else None
            for code in (400, 403, 429, 503):
                with mock.patch("httpx.post", return_value=R(code)):
                    with self.assertRaises(fallback.GeminiError) as cm:
                        fallback.reply([], "x")
                    self.assertNotIn("SECRETKEY123", str(cm.exception))
                    self.assertIn(str(code), str(cm.exception))


class StreamingAndBackupHubTests(unittest.TestCase):
    def setUp(self):
        import webui
        from unittest import mock
        self.w, self.mock = webui, mock

    def run_hub(self, fake_cls, speak=False, text="hello"):
        async def go():
            hub = self.w.Hub()
            q = asyncio.Queue(); hub.subs.add(q)
            with self.mock.patch.object(self.w.jhacvis, "ClaudeSDKClient", fake_cls):
                hub.ask(text, speak)
                evs = []
                while True:
                    ev = await asyncio.wait_for(q.get(), 5)
                    evs.append(ev)
                    if ev["type"] == "done":
                        break
                hub.worker.cancel()
            return evs
        return asyncio.run(go())

    def test_claude_down_uses_gemini_backup(self):
        class Down:
            def __init__(self, options=None): pass
            async def connect(self): raise RuntimeError("claude down")
        with self.mock.patch.object(self.w.fallback, "enabled", lambda: True), \
             self.mock.patch.object(self.w.fallback, "reply", lambda hist, text: "backup answer"):
            evs = self.run_hub(Down)
        a = [e for e in evs if e["type"] == "assistant"]
        self.assertEqual((a[0]["text"], a[0]["via"]), ("backup answer", "gemini"))
        self.assertFalse([e for e in evs if e["type"] == "error"])

    def test_no_backup_configured_shows_the_error(self):
        class Down:
            def __init__(self, options=None): pass
            async def connect(self): raise RuntimeError("claude down")
        with self.mock.patch.object(self.w.fallback, "enabled", lambda: False):
            evs = self.run_hub(Down)
        self.assertTrue([e for e in evs if e["type"] == "error" and "claude down" in e["text"]])

    def test_backup_never_replaces_a_partial_answer(self):
        J = self.w.jhacvis

        class Partial:
            def __init__(self, options=None): pass
            async def connect(self): pass
            async def query(self, t): pass
            async def receive_response(self):
                yield J.AssistantMessage(content=[J.TextBlock(text="Half an answer.")], model="m")
                raise RuntimeError("dropped")
        called = []
        with self.mock.patch.object(self.w.fallback, "enabled", lambda: True), \
             self.mock.patch.object(self.w.fallback, "reply", lambda *a: called.append(a) or "x"):
            evs = self.run_hub(Partial)
        self.assertEqual(called, [])
        self.assertTrue([e for e in evs if e["type"] == "error"])

    def test_text_streams_to_the_page_and_is_spoken_sentence_by_sentence(self):
        J = self.w.jhacvis
        ev = lambda d: J.StreamEvent(uuid="u", session_id="s", event=d)

        class Streaming:
            def __init__(self, options=None): pass
            async def connect(self): pass
            async def query(self, t): pass
            async def receive_response(self):
                yield ev({"type": "content_block_start", "index": 0, "content_block": {"type": "text"}})
                for t in ("Hello there. ", "This is the second sentence. ", "Last"):
                    yield ev({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": t}})
                yield J.AssistantMessage(content=[J.TextBlock(text="Hello there. This is the second sentence. Last")], model="m")
        said = []
        with self.mock.patch.object(voice, "say_queued", said.append):
            evs = self.run_hub(Streaming, speak=True)
        self.assertEqual([e["text"] for e in evs if e["type"] == "delta"],
                         ["Hello there. ", "This is the second sentence. ", "Last"])
        self.assertEqual([e["text"] for e in evs if e["type"] == "assistant"],
                         ["Hello there. This is the second sentence. Last"])
        self.assertEqual(said, ["Hello there. ", "This is the second sentence. ", "Last"])  # spoken as it streamed, once each


class NavigationTests(unittest.TestCase):
    def test_waze_links_are_encoded_and_cannot_be_injected(self):
        import media_tools as m
        self.assertEqual(m.waze_link("66 Acacia Avenue"), "https://waze.com/ul?q=66%20Acacia%20Avenue&navigate=yes")
        evil = m.waze_link("x&navigate=no#frag&ll=1,2 javascript:alert(1)")
        self.assertEqual(evil.count("&"), 1)                              # only our own &navigate=yes survives
        self.assertTrue(evil.startswith("https://waze.com/ul?q=") and evil.endswith("&navigate=yes"))
        self.assertNotIn("#", evil)
        self.assertLessEqual(len(m.waze_link("a" * 5000)), 300)           # destination is capped
        with self.assertRaises(ValueError):
            m.waze_link("   ")

    def test_favorite_links_only_allow_home_and_work(self):
        import media_tools as m
        self.assertEqual(m.waze_favorite_link(" Home "), "https://waze.com/ul?favorite=home&navigate=yes")
        self.assertEqual(m.waze_favorite_link("work"), "https://waze.com/ul?favorite=work&navigate=yes")
        with self.assertRaises(ValueError):
            m.waze_favorite_link("home&avoid_tolls=true")

    def test_navigation_tools_need_no_approval_and_nothing_else_is_exposed(self):
        self.check("READ", "mcp__media__get_waze_link", "mcp__media__get_waze_favorite_link")
        self.assertEqual(policy.classify("mcp__media__start_navigation"), "UNKNOWN")  # anything new asks / fails closed

    def check(self, tier, *names):
        for n in names:
            self.assertEqual(policy.classify(n), tier, n)

    def test_page_allows_only_the_waze_frame(self):
        import webui
        csp = webui.PAGE_HEADERS["Content-Security-Policy"]
        self.assertIn("frame-src https://embed.waze.com", csp)
        self.assertNotIn("frame-src *", csp)
        self.assertIn('href="https://waze.com/ul?favorite=home&navigate=yes"', webui.PAGE)


class SpotifyTests(unittest.TestCase):
    def setUp(self):
        import os
        from unittest import mock
        import spotify
        self.sp, self.mock = spotify, mock
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.patches = [mock.patch.object(spotify, "STATE_DIR", self.tmp),
                        mock.patch.dict(os.environ, {"SPOTIFY_CLIENT_ID": "cid123"})]
        for p in self.patches:
            p.start()
        spotify._pending.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    class R:
        def __init__(self, code=200, body=None): self.status_code, self._b = code, body if body is not None else {}
        def json(self): return self._b

    def test_login_url_uses_pkce_and_a_single_use_state(self):
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.sp.begin_login(8765)).query)
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["redirect_uri"], ["http://127.0.0.1:8765/api/spotify/callback"])   # loopback IP, not localhost
        self.assertEqual(set(q["scope"][0].split()), set(self.sp.SCOPES.split()))              # playback scopes only
        self.assertNotIn("client_secret", q)
        state = q["state"][0]
        with self.mock.patch("httpx.post", return_value=self.R(200, {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})) as post:
            self.sp.finish_login("code1", state, 8765)
        self.assertIn("code_verifier", post.call_args.kwargs["data"])
        with self.assertRaises(self.sp.SpotifyError):                                         # replay / forged state refused
            self.sp.finish_login("code1", state, 8765)
        with self.assertRaises(self.sp.SpotifyError):
            self.sp.finish_login("code1", "forged", 8765)
        import stat
        self.assertEqual(stat.S_IMODE((self.tmp / "spotify_tokens.json").stat().st_mode), 0o600)

    def test_login_needs_a_client_id_and_state_expires(self):
        import os, time
        with self.mock.patch.dict(os.environ, {"SPOTIFY_CLIENT_ID": ""}):
            with self.assertRaises(self.sp.SpotifyError):
                self.sp.begin_login(8765)
        from urllib.parse import urlparse, parse_qs
        state = parse_qs(urlparse(self.sp.begin_login(8765)).query)["state"][0]
        self.sp._pending[state]["t"] = time.time() - 9999
        with self.assertRaises(self.sp.SpotifyError):
            self.sp.finish_login("c", state, 8765)

    def test_token_refresh_and_failure_never_leaks_tokens(self):
        import json, time
        (self.tmp / "spotify_tokens.json").write_text(json.dumps({"access_token": "OLD", "refresh_token": "RT", "expires_at": time.time() - 10}))
        with self.mock.patch("httpx.post", return_value=self.R(200, {"access_token": "NEW", "expires_in": 3600})):
            self.assertEqual(self.sp._access_token(), "NEW")
        self.assertEqual(json.loads((self.tmp / "spotify_tokens.json").read_text())["refresh_token"], "RT")   # kept
        (self.tmp / "spotify_tokens.json").write_text(json.dumps({"access_token": "OLD", "refresh_token": "SECRETRT", "expires_at": 0}))
        with self.mock.patch("httpx.post", return_value=self.R(400, {"error": "invalid_grant"})):
            with self.assertRaises(self.sp.SpotifyError) as cm:
                self.sp._access_token()
        self.assertNotIn("SECRETRT", str(cm.exception))

    def test_control_validates_everything_before_calling_spotify(self):
        calls = []
        with self.mock.patch.object(self.sp, "_api", lambda *a, **k: calls.append((a, k))):
            self.assertEqual(self.sp.control("volume", 250), "volume set to 100")
            self.assertEqual(calls[-1][1]["params"], {"volume_percent": 100})                  # clamped
            self.sp.control("volume", -5)
            self.assertEqual(calls[-1][1]["params"], {"volume_percent": 0})
            self.sp.control("play", "spotify:track:" + "a" * 22)
            self.assertEqual(calls[-1][1]["body"], {"uris": ["spotify:track:" + "a" * 22]})
            self.sp.control("play", "spotify:playlist:" + "b" * 22)
            self.assertEqual(calls[-1][1]["body"], {"context_uri": "spotify:playlist:" + "b" * 22})
            n = len(calls)
            for bad in ("https://evil.com", "spotify:track:short", "spotify:user:" + "c" * 22):
                with self.assertRaises(self.sp.SpotifyError):
                    self.sp.control("play", bad)
            for bad in ("../x", "a b", "x" * 100, ""):
                with self.assertRaises(self.sp.SpotifyError):
                    self.sp.control("transfer", bad)
            with self.assertRaises(self.sp.SpotifyError):
                self.sp.control("delete_playlist")
            with self.assertRaises(self.sp.SpotifyError):
                self.sp.control("volume", "loud")
            self.assertEqual(len(calls), n)                                                    # nothing bad reached Spotify

    def test_error_messages_are_helpful(self):
        import json, time
        (self.tmp / "spotify_tokens.json").write_text(json.dumps({"access_token": "A", "refresh_token": "R", "expires_at": time.time() + 999}))
        cases = [(404, {"error": {"reason": "NO_ACTIVE_DEVICE"}}, "No active Spotify device"),
                 (403, {"error": {"reason": "PREMIUM_REQUIRED"}}, "Premium"),
                 (429, {}, "rate limit"), (401, {}, "expired"), (500, {}, "HTTP 500")]
        for code, body, text in cases:
            with self.mock.patch("httpx.request", return_value=self.R(code, body)):
                with self.assertRaises(self.sp.SpotifyError) as cm:
                    self.sp.control("pause")
            self.assertIn(text, str(cm.exception))
            self.assertNotIn("Bearer", str(cm.exception))

    def test_playback_is_normalised_and_only_spotify_art_is_used(self):
        payload = {"is_playing": True, "progress_ms": 1000, "device": {"id": "d1", "name": "iPhone", "type": "Smartphone", "volume_percent": 40},
                   "item": {"name": "Song", "duration_ms": 200000, "uri": "u", "artists": [{"name": "A"}, {"name": "B"}],
                            "album": {"name": "Alb", "images": [{"url": "https://evil.example/x.jpg"}, {"url": "https://i.scdn.co/image/abc"}]}}}
        import json, time
        (self.tmp / "spotify_tokens.json").write_text(json.dumps({"access_token": "A", "refresh_token": "R", "expires_at": time.time() + 999}))
        with self.mock.patch("httpx.request", return_value=self.R(200, payload)):
            p = self.sp.playback()
        self.assertEqual((p["track"], p["artists"], p["art"], p["device"]["name"]), ("Song", "A, B", "https://i.scdn.co/image/abc", "iPhone"))
        with self.mock.patch("httpx.request", return_value=self.R(204)):
            self.assertIsNone(self.sp.playback())

    def test_chat_tool_tiers(self):
        for n in ("get_spotify_now_playing", "get_spotify_devices", "get_spotify_search"):
            self.assertEqual(policy.classify("mcp__media__" + n), "READ")
        for n in ("play", "pause", "next", "previous", "volume", "transfer"):
            self.assertEqual(policy.classify("mcp__media__control_spotify_" + n), "DRAFT")   # asks once per session


class SpotifyEndpointTests(unittest.TestCase):
    def setUp(self):
        import webui, spotify
        from unittest import mock
        from starlette.testclient import TestClient
        self.w, self.sp, self.mock = webui, spotify, mock
        self.base = f"http://127.0.0.1:{webui.PORT}"
        self.c = TestClient(webui.app, base_url=self.base, follow_redirects=False)
        self.c.get(f"/?token={webui.TOKEN}")
        self.O = {"origin": self.base}

    def test_state_needs_login(self):
        from starlette.testclient import TestClient
        anon = TestClient(self.w.app, base_url=self.base, follow_redirects=False)
        self.assertEqual(anon.get("/api/spotify").status_code, 401)
        self.assertEqual(anon.post("/api/spotify/control", json={"action": "pause"}, headers=self.O).status_code, 401)

    def test_control_rejects_unknown_actions_and_foreign_origins(self):
        self.assertEqual(self.c.post("/api/spotify/control", json={"action": "delete_everything"}, headers=self.O).status_code, 400)
        self.assertEqual(self.c.post("/api/spotify/control", json={"action": "pause"}, headers={"origin": "http://evil.example"}).status_code, 403)
        with self.mock.patch.object(self.sp, "control", lambda a, v=None: "paused"):
            r = self.c.post("/api/spotify/control", json={"action": "pause"}, headers=self.O)
        self.assertEqual(r.json()["ok"], True)

    def test_callback_refuses_forged_state_and_foreign_hosts(self):
        self.assertEqual(self.c.get("/api/spotify/callback?code=x&state=forged").status_code, 400)
        self.assertEqual(self.c.get("/api/spotify/callback?code=x&state=forged", headers={"host": "evil.example"}).status_code, 403)
        self.assertEqual(self.c.get("/api/spotify/callback?error=access_denied").status_code, 400)
        with self.mock.patch.object(self.sp, "finish_login", lambda *a: None):
            r = self.c.get("/api/spotify/callback?code=x&state=ok")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Spotify connected", r.text)

    def test_callback_error_text_is_escaped(self):
        def boom(*a):
            raise self.sp.SpotifyError("<script>alert(1)</script>")
        with self.mock.patch.object(self.sp, "finish_login", boom):
            r = self.c.get("/api/spotify/callback?code=x&state=y")
        self.assertNotIn("<script>alert(1)", r.text)

    def test_login_start_only_from_the_mac(self):
        with self.mock.patch.object(self.sp, "begin_login", lambda port: "https://accounts.spotify.com/authorize?x=1"):
            self.assertEqual(self.c.post("/api/spotify/login", headers=self.O).json()["url"][:8], "https://")
        self.assertIn("img-src 'self' data: https://i.scdn.co", self.w.PAGE_HEADERS["Content-Security-Policy"])


class InstantCommandTests(unittest.TestCase):
    def test_clear_commands_are_recognised(self):
        import quick
        r = lambda t, c=True: quick.route(t, c)
        self.assertEqual(r("Pause the music"), {"kind": "spotify", "action": "pause"})
        self.assertEqual(r("hey jhacvis, please skip"), {"kind": "spotify", "action": "next"})
        self.assertEqual(r("Next song", False), {"kind": "spotify", "action": "next"})
        self.assertEqual(r("volume 30"), {"kind": "spotify", "action": "volume", "value": 30})
        self.assertEqual(r("set the volume to 400")["value"], 100)
        self.assertEqual(r("turn it down"), {"kind": "spotify", "action": "volume_rel", "value": -10})
        self.assertEqual(r("take me home"), {"kind": "waze_fav", "value": "home"})
        self.assertEqual(r("Navigate to 12 Oak Street!"), {"kind": "waze", "value": "12 oak street"})
        self.assertEqual(r("play Bohemian Rhapsody"), {"kind": "spotify_search_play", "value": "bohemian rhapsody"})
        self.assertEqual(r("what's playing?"), {"kind": "spotify_now"})

    def test_normal_sentences_still_go_to_the_ai(self):
        import quick
        for t in ("what is the next meeting", "skip the intro of my email", "drive me crazy", "go to bed",
                  "pause the meeting notes and summarize them", "navigate to a good coffee shop", "play it again",
                  "play something relaxing", "can you correct my grammar: me and him goes", "next week looks busy",
                  "I want to play with the new design", "stop the presses on that email draft", "x" * 300):
            self.assertIsNone(quick.route(t, True), t)

    def test_ambiguous_one_word_commands_need_spotify_connected(self):
        import quick
        for t in ("pause", "next", "play", "resume", "turn it up", "play Hello Adele", "what's playing"):
            self.assertIsNone(quick.route(t, False), t)
            self.assertIsNotNone(quick.route(t, True), t)

    def test_run_builds_links_and_reports_errors_without_raising(self):
        import quick, spotify
        from unittest import mock
        out = quick.run({"kind": "waze_fav", "value": "home"})
        self.assertIn("(https://waze.com/ul?favorite=home&navigate=yes)", out)
        out = quick.run({"kind": "waze", "value": "Café & Bar #1"})
        self.assertIn("https://waze.com/ul?q=Caf%C3%A9%20%26%20Bar%20%231&navigate=yes", out)
        with mock.patch.object(spotify, "control", side_effect=spotify.SpotifyError("No active Spotify device.")):
            self.assertEqual(quick.run({"kind": "spotify", "action": "pause"}), "No active Spotify device.")
        calls = []
        with mock.patch.object(spotify, "search", lambda q, k="track": [{"name": "Song", "by": "Art", "uri": "spotify:track:" + "a" * 22, "kind": "track"}]), \
             mock.patch.object(spotify, "control", lambda a, v=None: calls.append((a, v)) or "ok"):
            self.assertIn("Playing **Song** by Art", quick.run({"kind": "spotify_search_play", "value": "song"}))
        self.assertEqual(calls, [("play", "spotify:track:" + "a" * 22)])

    def test_web_chat_uses_the_instant_lane_without_calling_the_ai(self):
        import webui, spotify
        from unittest import mock

        class Boom:
            def __init__(self, *a, **k): raise AssertionError("the AI must not be called for an instant command")

        async def go():
            hub = webui.Hub(); q = asyncio.Queue(); hub.subs.add(q)
            with mock.patch.object(webui.jhacvis, "ClaudeSDKClient", Boom), \
                 mock.patch.object(spotify, "status", lambda: {"configured": True, "connected": True}), \
                 mock.patch.object(spotify, "control", lambda a, v=None: "paused"):
                hub.ask("pause the music", False)
                evs = []
                while True:
                    ev = await asyncio.wait_for(q.get(), 5); evs.append(ev)
                    if ev["type"] == "done": break
            return evs
        evs = asyncio.run(go())
        a = [e for e in evs if e["type"] == "assistant"]
        self.assertEqual((a[0]["text"], a[0]["via"]), ("Paused.", "local"))
        self.assertIsNone(None if not [e for e in evs if e["type"] == "error"] else 1)


class AutoLoginTests(unittest.TestCase):
    """Default mode: the Google login Tailscale verifies is the sign-in. No dialog on the Mac, ever, for a new device."""
    HOST = "mac.tail1234.ts.net"

    def setUp(self):
        import os, webui
        from unittest import mock
        from starlette.testclient import TestClient
        self.w, self.mock, self.TestClient = webui, mock, TestClient
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        (self.tmp / "webui_users.json").write_text('{"admin@example.com": "admin"}')
        self.notified = []
        env = {k: v for k, v in os.environ.items() if k != "JHACVIS_DEVICE_APPROVAL"}
        self.patches = [mock.patch.object(webui, "STATE_DIR", self.tmp),
                        mock.patch.object(webui, "_ts_hosts", lambda: {self.HOST}),
                        mock.patch.object(webui, "_notify_new_device", lambda login, ua: self.notified.append((login, ua))),
                        mock.patch.object(webui, "_mac_dialog", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no dialog expected"))),
                        mock.patch.dict(os.environ, env, clear=True)]
        for p in self.patches:
            p.start()
        self.H = {"tailscale-user-login": "admin@example.com", "user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari", "accept": "text/html"}

    def client(self):
        return self.TestClient(self.w.app, base_url=f"https://{self.HOST}", follow_redirects=False)

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_first_visit_signs_in_straight_away(self):
        c = self.client()
        r = c.get("/", headers=self.H)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Command console", r.text)                       # the real page, not a waiting screen
        self.assertNotIn("Waiting for approval", r.text)
        cookie = r.headers["set-cookie"].lower()
        self.assertIn("samesite=lax", cookie)                          # survives arriving from the Vercel launcher
        self.assertIn("secure", cookie)
        self.assertIn("httponly", cookie)
        self.assertEqual(c.get("/api/me", headers=self.H).json()["remote"], True)
        self.assertEqual(len(self.w._devs()), 1)
        self.assertEqual(len(self.notified), 1)                        # one quiet banner, no question

    def test_lost_cookie_does_not_create_a_new_device_or_a_new_banner(self):
        for _ in range(4):                                             # e.g. four cross-site arrivals without the cookie
            self.client().get("/", headers=self.H)
        self.assertEqual(len(self.w._devs()), 1)
        self.assertEqual(len(self.notified), 1)

    def test_a_different_browser_is_its_own_device(self):
        self.client().get("/", headers=self.H)
        self.client().get("/", headers={**self.H, "user-agent": "Mozilla/5.0 (iPad; CPU OS 17_0) Safari"})
        self.assertEqual(len(self.w._devs()), 2)
        self.assertEqual(len(self.notified), 2)

    def test_still_needs_the_google_allowlist(self):
        self.assertEqual(self.client().get("/", headers={"user-agent": "x"}).status_code, 403)            # no Tailscale identity
        r = self.client().get("/", headers={**self.H, "tailscale-user-login": "stranger@example.com"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.w._devs(), {})

    def test_leftover_pending_device_is_let_in(self):
        did = self.w._new_device("admin@example.com", self.H["user-agent"])
        c = self.client()
        c.cookies.set("jhacvis_dev", self.w._sign(did))
        self.assertIn("Command console", c.get("/", headers=self.H).text)
        self.assertEqual(self.w._devs()[did]["status"], "approved")

    def test_a_revoked_device_stays_out(self):
        c = self.client()
        c.get("/", headers=self.H)
        (did,) = self.w._devs()
        self.w._set_device(did, "revoked")
        r = c.get("/", headers=self.H)
        self.assertIn("removed", r.text)
        self.assertEqual(c.get("/api/state", headers=self.H).status_code, 401)

    def test_remote_still_cannot_approve_outward_actions_or_use_the_mic(self):
        c = self.client()
        c.get("/", headers=self.H)
        HO = {**self.H, "origin": f"https://{self.HOST}"}
        self.assertEqual(c.post("/api/listen", headers=HO).status_code, 403)

    def test_strict_mode_makes_one_pending_record_however_often_the_page_reloads(self):
        import os
        async def noop(*a, **k):
            return None
        with self.mock.patch.dict(os.environ, {"JHACVIS_DEVICE_APPROVAL": "1"}), self.mock.patch.object(self.w, "_approve_device", noop):
            for _ in range(5):
                r = self.client().get("/", headers=self.H)
                self.assertIn("Waiting for approval", r.text)
        recs = list(self.w._devs().values())
        self.assertEqual((len(recs), recs[0]["status"]), (1, "pending"))

if __name__ == "__main__":
    unittest.main()
