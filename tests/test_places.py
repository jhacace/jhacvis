"""Place search, drive commands and the new tools. Run: .venv/bin/python -m unittest tests.test_places -v"""
import asyncio, json, pathlib, sys, unittest
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import media_tools, policy, preview, quick, routing


class VariantTests(unittest.TestCase):
    def test_spellings_abbreviations_and_the(self):
        v = routing._variants("The Finance Center, BGC, Taguig")
        self.assertEqual(v[0], "The Finance Center, BGC, Taguig")                 # what was typed always goes first
        self.assertIn("Finance centre, Bonifacio Global City, Taguig", v)         # British spelling + BGC expanded + no "The"
        self.assertLessEqual(len(v), 5); self.assertEqual(len(v), len({x.lower() for x in v}))
        self.assertEqual(routing._variants("Cebu"), ["Cebu"])

    def test_first_known_spelling_wins_and_misses_are_a_place_not_found(self):
        seen = []
        def fake_get(url, params=None):
            seen.append(params["q"])
            return [{"display_name": "The Finance Centre, 9th Avenue, BGC", "lat": "14.5466", "lon": "121.0501"}] if "centre" in params["q"].lower() else []
        routing._cache.clear()
        with mock.patch.object(routing, "_get", fake_get), mock.patch.object(routing, "MIN_GAP", 0):
            r = routing.geocode("The Finance Center, BGC, Taguig")
            self.assertIn("Finance Centre", r["name"]); self.assertGreater(len(seen), 1)
            routing._cache.clear()
            with mock.patch.object(routing, "_get", lambda u, p=None: []):
                with self.assertRaises(routing.PlaceNotFound): routing.geocode("zzzz nowhere")
        self.assertTrue(issubclass(routing.PlaceNotFound, routing.RouteError))

    def test_bias_searches_your_area_first_then_the_world(self):
        calls = []
        def fake_get(url, params=None):
            calls.append(params.get("bounded")); return [{"display_name": "Local", "lat": "14.5", "lon": "121.0"}] if params.get("bounded") == 1 else [{"display_name": "Far", "lat": "50", "lon": "9"}]
        routing._cache.clear()
        with mock.patch.object(routing, "_get", fake_get), mock.patch.object(routing, "MIN_GAP", 0):
            self.assertEqual(routing.search_places("finance centre", 3, (14.46, 121.19))[0]["name"], "Local")
            self.assertEqual(calls[0], 1)
            routing._cache.clear(); calls.clear()
            self.assertEqual(routing.search_places("finance centre", 3)[0]["name"], "Far")   # no position: world search
        self.assertEqual(routing.search_places("ab"), [])                                      # too short to search


class DriveCommandTests(unittest.TestCase):
    def test_drive_phrases(self):
        r = lambda t: quick.route(t, False)
        for t, want in (("drive to The Finance Center, BGC", "the finance center bgc"), ("start driving to SM Mall of Asia", "sm mall of asia"),
                        ("take me to the airport", "the airport"), ("navigate to 12 Oak Street", "12 oak street")):
            self.assertEqual(r(t), {"kind": "drive", "value": want}, t)
        for t in ("drive me crazy", "drive to a decision", "take me to bed", "go to bed", "how do I drive to the airport?"):
            self.assertNotEqual((r(t) or {}).get("kind"), "drive", t)

    def test_run_says_what_it_is_doing(self):
        self.assertIn("starting your drive", quick.run({"kind": "drive", "value": "SM Mall of Asia"}).lower())


class ToolTests(unittest.TestCase):
    def test_start_drive_sends_the_destination_to_the_asking_device(self):
        sent = []; preview.set_emitter(sent.append)
        out = asyncio.run(preview.start_drive.handler({"destination": "  The Finance   Center, BGC "})); preview.set_emitter(None)
        self.assertEqual(sent, [{"type": "directions", "to": "The Finance Center, BGC"}]); self.assertNotIn("error", str(out).lower()[:40])
        self.assertTrue(asyncio.run(preview.start_drive.handler({"destination": " "})).get("is_error"))

    def test_get_place_returns_candidates(self):
        with mock.patch.object(routing, "search_places", lambda q, n=5, b=None: [{"name": "The Finance Centre, BGC", "lat": 14.5466, "lon": 121.0501}]) as m:
            out = asyncio.run(media_tools.get_place.handler({"query": "finance center bgc", "near": "14.46,121.19"}))
        self.assertIn("Finance Centre", out["content"][0]["text"])
        with mock.patch.object(routing, "search_places", lambda q, n=5, b=None: []):
            self.assertIn("no match", asyncio.run(media_tools.get_place.handler({"query": "zzz zzz"}))["content"][0]["text"])

    def test_policy(self):
        self.assertEqual(policy.classify("mcp__media__get_place"), "READ")
        self.assertEqual(policy.classify("mcp__preview__start_drive"), "INTERNAL")


if __name__ == "__main__":
    unittest.main()


class OtherDeviceLocationTests(unittest.TestCase):
    def setUp(self):
        import webui
        from starlette.testclient import TestClient
        self.w = webui
        self.c = TestClient(webui.app, base_url=f"http://127.0.0.1:{webui.PORT}", follow_redirects=False)
        self.c.get(f"/?token={webui.TOKEN}")                        # sign in on the Mac
        self.saved = dict(webui._LOC); webui._LOC.clear()

    def tearDown(self):
        self.w._LOC.clear(); self.w._LOC.update(self.saved)

    def test_offers_only_fresh_accurate_positions_of_other_devices(self):
        import time
        now = time.time()
        self.w._LOC.update({
            "mac": {"lat": 14.5, "lon": 121.0, "acc": 5000, "place": "", "t": now, "dev": "this Mac"},                        # the asker itself
            "phone": {"lat": 14.5466, "lon": 121.0501, "acc": 12, "place": "BGC", "t": now - 20, "dev": "iPhone"},          # good
            "old": {"lat": 1, "lon": 1, "acc": 10, "place": "", "t": now - 3000, "dev": "iPad"},                              # stale
            "rough": {"lat": 2, "lon": 2, "acc": 4000, "place": "", "t": now, "dev": "iPad"}})                                # not accurate
        d = self.c.get("/api/location/others?cid=x").json()["devices"]
        self.assertEqual([x["key"] for x in d], ["phone"]); self.assertEqual((d[0]["dev"], d[0]["acc"]), ("iPhone", 12))

    def test_requires_sign_in(self):
        from starlette.testclient import TestClient
        anon = TestClient(self.w.app, base_url=f"http://127.0.0.1:{self.w.PORT}", follow_redirects=False)
        self.assertEqual(anon.get("/api/location/others").status_code, 401)


class SimilarPlacesTests(unittest.TestCase):
    def test_unknown_address_offers_known_places_with_distance_nearest_first(self):
        import routing
        from unittest import mock
        db = {"Valley Fair Town Center, Ortigas Extension, San Isidro, Taytay, Rizal": [],
              "San Isidro, Taytay, Rizal": [{"name": "San Isidro, Taytay, Rizal", "lat": 14.57, "lon": 121.13}],
              "Tireshakk": [{"name": "Tireshakk, Makati", "lat": 14.539, "lon": 121.016}]}
        with mock.patch.object(routing, "search_places", lambda q, n=5, b=None: db.get(q, [])):
            out = routing.similar_places("Tireshakk, Valley Fair Town Center, Ortigas Extension, San Isidro, Taytay, Rizal", (14.57, 121.12))
        names = [p["name"] for p in out]
        self.assertEqual(names[0], "San Isidro, Taytay, Rizal")                 # the right area first
        self.assertIn("Tireshakk, Makati", names)                   # other branches are offered, never chosen silently
        self.assertTrue(all(p["km"] is not None for p in out))
        self.assertLess(out[0]["km"], out[-1]["km"])


class GoogleLinkTests(unittest.TestCase):
    PIN = "https://www.google.com/maps/place/Tireshakk+Taytay+Branch/@14.5790,121.1379,17z/data=!3m1!4b1!8m2!3d14.57911!4d121.13805"

    def test_pin_in_a_shared_link_is_exact_and_named(self):
        p = routing.place_from_link("drive to " + self.PIN)
        self.assertEqual((p["lat"], p["lon"], p["name"]), (14.57911, 121.13805, "Tireshakk Taytay Branch"))   # the !3d!4d pin, not the map centre

    def test_other_google_link_shapes(self):
        for u in ("https://www.google.com/maps?q=14.5790,121.1379",
                  "https://www.google.com/maps/dir/?api=1&destination=14.5790%2C121.1379&travelmode=driving",
                  "https://www.google.com.ph/maps/@14.5790,121.1379,15z"):
            p = routing.place_from_link(u)
            self.assertEqual((p["lat"], p["lon"]), (14.579, 121.1379), u)

    def test_only_google_maps_links_are_read(self):
        for u in ("https://evil.com/maps/@14.5,121.1,17z", "https://google.com.evil.com/maps/@14.5,121.1,17z",
                  "https://www.google.com/search?q=14.5,121.1", "http://localhost/maps/@1.0,2.0,3z"):
            self.assertIsNone(routing.find_gmaps_link(u), u)
            with self.assertRaises(routing.RouteError):
                routing.place_from_link(u)

    def test_short_link_follows_redirects_only_inside_google(self):
        import httpx
        calls = []

        def fake_get(url, **kw):
            calls.append(url)
            if "maps.app.goo.gl" in url:
                return httpx.Response(302, headers={"location": self.PIN})
            return httpx.Response(200)
        with mock.patch("httpx.get", fake_get):
            p = routing.place_from_link("https://maps.app.goo.gl/abc123")
        self.assertEqual((p["lat"], p["lon"]), (14.57911, 121.13805))
        self.assertEqual(calls, ["https://maps.app.goo.gl/abc123"])
        def to_evil(url, **kw):
            return httpx.Response(302, headers={"location": "https://evil.com/x"})
        with mock.patch("httpx.get", to_evil), self.assertRaises(routing.RouteError):
            routing.place_from_link("https://maps.app.goo.gl/abc123")           # a redirect out of Google is never followed

    def test_chat_with_a_link_starts_the_drive_without_the_ai(self):
        self.assertEqual(quick.route("drive to " + self.PIN), {"kind": "drive", "value": self.PIN})
        self.assertEqual(quick.route(self.PIN)["kind"], "drive")
        self.assertIsNone(quick.route("is " + self.PIN + " open now?"))           # a question about it still goes to the AI


class PinPlaceTests(unittest.TestCase):
    def test_degrees_minutes_seconds_and_decimal_coordinates(self):
        la, lo = routing.parse_coords("14°35'15.0\"N 121°00'50.1\"E")
        self.assertAlmostEqual(la, 14.5875, 4); self.assertAlmostEqual(lo, 121.01392, 4)
        self.assertEqual(routing.parse_coords("14.587508, 121.013905"), (14.587508, 121.013905))
        la, lo = routing.parse_coords("33°51'10\"S 151°12'40\"E")
        self.assertLess(la, 0); self.assertGreater(lo, 0)                   # S is negative, E positive
        self.assertIsNone(routing.parse_coords("91.0, 10.0")); self.assertIsNone(routing.parse_coords("Tokyo Tower"))

    def test_place_map_event_gets_coordinates_for_the_free_map(self):
        ev = preview.pin_place(preview.maps_event(place="14.587508, 121.013905"))
        self.assertEqual((ev["lat"], ev["lon"]), (14.587508, 121.013905))
        with mock.patch.object(routing, "geocode", lambda q, *a, **k: {"name": "Tokyo Tower, Minato", "lat": 35.65, "lon": 139.74}):
            ev = preview.pin_place(preview.maps_event(place="Tokyo Tower"))
        self.assertEqual(ev["name"], "Tokyo Tower, Minato")
        self.assertNotIn("lat", preview.pin_place(preview.maps_event(place="Tokyo Tower", view="satellite")))   # satellite stays on Google
        self.assertNotIn("lat", preview.pin_place(preview.maps_event(destination="Cebu")))                      # directions are a drive
        with mock.patch.object(routing, "geocode", side_effect=routing.PlaceNotFound("x")):
            self.assertNotIn("lat", preview.pin_place(preview.maps_event(place="Nowhere Land")))                # unknown: Google embed as before
