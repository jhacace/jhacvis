"""Preview surface + policy for the new tools. Run: .venv/bin/python -m unittest tests.test_preview -v"""
import pathlib, sys, tempfile, unittest
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import policy, preview
import qa_tools


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp()).resolve()
        (self.d / "a.png").write_bytes(b"x"); (self.d / "s.sh").write_text("echo"); (self.d / "r.md").write_text("# hi")
        self._roots = preview.ROOTS; preview.ROOTS = [self.d]
        self.sent = []; preview.set_emitter(self.sent.append)

    def tearDown(self): preview.ROOTS = self._roots; preview.set_emitter(None)

    def test_files_only_inside_roots_with_allowed_types(self):
        self.assertIsNotNone(preview.safe_path(str(self.d / "a.png")))
        self.assertIsNotNone(preview.safe_path("r.md"))                         # relative to a root
        self.assertIsNone(preview.safe_path(str(self.d / "s.sh")))              # type not allowed
        self.assertIsNone(preview.safe_path("/etc/passwd"))
        self.assertIsNone(preview.safe_path("../../../etc/hosts"))
        (self.d / "link.png").symlink_to("/etc/hosts")
        self.assertIsNone(preview.safe_path(str(self.d / "link.png")))          # symlink escape

    def test_events(self):
        self.assertEqual(preview.build_event(src=str(self.d / "a.png"))["kind"], "image")
        self.assertEqual(preview.build_event(src=str(self.d / "r.md"))["kind"], "md")
        ev = preview.build_event(src="https://x.org/p.png"); self.assertEqual(ev["kind"], "image"); self.assertTrue(ev["url"].startswith("/api/preview/remote?u="))
        self.assertEqual(preview.build_event(src="https://x.org/page")["kind"], "link")
        self.assertEqual(preview.build_event(text="hello", title="T")["kind"], "text")
        for bad in ("http://x.org/a.png", "javascript:alert(1)", "file:///etc/passwd", "/etc/passwd", ""):
            with self.assertRaises(ValueError, msg=bad): preview.build_event(src=bad)

    def test_show_emits(self):
        preview.show(text="x"); self.assertEqual(self.sent[0]["type"], "preview")


class MapsTests(unittest.TestCase):
    def test_directions_without_origin_come_from_the_asking_device(self):
        ev = preview.maps_event(destination="SM Mall of Asia", mode="walking")
        self.assertTrue(ev["here"]); self.assertEqual((ev["dest"], ev["flag"]), ("SM Mall of Asia", "w"))
        self.assertNotIn("Current", ev["url"]); self.assertNotIn("saddr", ev["url"])      # no made-up start point
        ev2 = preview.maps_event(destination="Cebu", origin="Manila")
        self.assertNotIn("here", ev2); self.assertIn("saddr=Manila", ev2["url"])
        self.assertNotIn("here", preview.maps_event(place="Tokyo Tower"))
        with self.assertRaises(ValueError): preview.maps_event()

    def test_location_bound_maps_are_sent_only_to_the_requesting_device(self):
        import webui
        sent = []
        h = webui.Hub(); h.cid = "phone-1"; h.subs.add(type("Q", (), {"put_nowait": lambda self, e: sent.append(e)})())
        h.emit(preview.maps_event(destination="Cebu")); h.emit(preview.maps_event(place="Tokyo Tower"))
        self.assertEqual(sent[0].get("cid"), "phone-1"); self.assertNotIn("cid", sent[1])   # a plain place map is for everyone


class YouTubeTests(unittest.TestCase):
    def test_ids(self):
        for u in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5", "https://youtu.be/dQw4w9WgXcQ?si=x", "https://youtube.com/shorts/dQw4w9WgXcQ",
                  "https://www.youtube.com/embed/dQw4w9WgXcQ", "https://m.youtube.com/watch?feature=x&v=dQw4w9WgXcQ"):
            self.assertEqual(preview.youtube_id(u), "dQw4w9WgXcQ", u)
        for u in ("http://youtu.be/dQw4w9WgXcQ", "https://evil.com/watch?v=dQw4w9WgXcQ", "https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ",
                  "https://www.youtube.com/watch?v=short", "https://www.youtube.com/watch?v=dQw4w9WgXcQ%22onload", "https://youtu.be/"):
            self.assertIsNone(preview.youtube_id(u), u)

    def test_event_and_policy(self):
        ev = preview.build_event(src="https://youtu.be/dQw4w9WgXcQ?utm=secret")
        self.assertEqual((ev["kind"], ev["video"]), ("video", "dQw4w9WgXcQ")); self.assertNotIn("secret", str(ev))
        t = "mcp__preview__show_preview"
        self.assertTrue(policy.safe_tool(t, {"src": "https://youtu.be/dQw4w9WgXcQ"}))
        self.assertFalse(policy.safe_tool(t, {"src": "https://evil.com/?v=dQw4w9WgXcQ"}))
        self.assertEqual(policy.classify("mcp__preview__close_preview"), "INTERNAL")

    def test_close_emits(self):
        sent = []; preview.set_emitter(sent.append)
        import asyncio; asyncio.run(preview.close_preview.handler({}))
        preview.set_emitter(None); self.assertEqual(sent, [{"type": "preview_close"}])


class RemoteImageTests(unittest.TestCase):
    def test_refuses_unsafe_addresses(self):
        for bad in ("http://example.com/a.png", "https://127.0.0.1/a.png", "https://localhost/a.png", "https://10.0.0.5/a.png",
                    "https://169.254.169.254/latest", "https://user:pw@example.com/a.png", "https://example.com:8443/a.png", "ftp://x/a.png"):
            with self.assertRaises(ValueError, msg=bad): preview.fetch_remote_image(bad)


class PolicyTests(unittest.TestCase):
    def test_preview_local_is_automatic_remote_asks(self):
        t = "mcp__preview__show_preview"
        self.assertEqual(policy.classify(t), "OUTWARD")
        self.assertTrue(policy.safe_tool(t, {"src": "state/qa_runs/x/report.md"}))
        self.assertTrue(policy.safe_tool(t, {"text": "hi"}))
        self.assertFalse(policy.safe_tool(t, {"src": "https://evil.example/?q=secret"}))

    def test_qa_tools_tiers_and_no_approve_tool(self):
        c = lambda n: policy.classify("mcp__qa__" + n)
        self.assertEqual((c("get_qa_tasks"), c("get_qa_task"), c("get_qa_route")), ("READ",) * 3)
        self.assertEqual((c("start_qa_run"), c("cancel_qa_task")), ("DRAFT", "DRAFT"))
        self.assertEqual(c("approve_qa_task"), "UNKNOWN")
        self.assertFalse([n for n in dir(qa_tools) if "approve" in n.lower()])    # nothing in the model-facing module can approve


if __name__ == "__main__":
    unittest.main()
