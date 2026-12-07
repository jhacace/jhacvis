#!/usr/bin/env python3
"""Jhacvis desktop launcher: opens Jhacvis in its own Mac window (no browser tabs, no URL bar).

  - makes sure the local Jhacvis server is running (starts it if not)
  - opens a native window (WebKit) pointed at it, remembers its size and position
  - if WebKit is unavailable, falls back to a chromeless Chrome app window
The iPad and iPhone keep using the saved web page as before; this only replaces the browser on the Mac.
Environment: JHACVIS_PORT (default 8765).  Run:  .venv/bin/python launcher.py   or open Jhacvis.app
"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

HOME = Path(__file__).resolve().parent
PORT = int(os.environ.get("JHACVIS_PORT", "8765"))
URL = f"http://127.0.0.1:{PORT}"


GEO_SHIM = """(function(){var n=0,pend={},watch={};
function post(m){try{window.webkit.messageHandlers.jhacvis.postMessage(m)}catch(e){}}
function pos(la,lo,ac){return{coords:{latitude:la,longitude:lo,accuracy:ac,altitude:null,altitudeAccuracy:null,heading:null,speed:null},timestamp:Date.now()}}
function err(c){return{code:c,message:c===1?'User denied Geolocation':'Position unavailable',PERMISSION_DENIED:1,POSITION_UNAVAILABLE:2,TIMEOUT:3}}
window.__jhLoc=function(la,lo,ac,code){var p=code?null:pos(la,lo,ac),e=code?err(code):null,k;
  for(k in pend){var c=pend[k];delete pend[k];(code?c.f&&c.f(e):c.s&&c.s(p))}
  for(k in watch){var w=watch[k];(code?w.f&&w.f(e):w.s&&w.s(p))}};
var g={getCurrentPosition:function(s,f){var r=++n;pend[r]={s:s,f:f};post({a:'loc_get'});
    setTimeout(function(){if(pend[r]){var c=pend[r];delete pend[r];c.f&&c.f({code:3,message:'Timeout',TIMEOUT:3})}},15000)},
  watchPosition:function(s,f){var r=++n;watch[r]={s:s,f:f};post({a:'loc_watch',on:1});return r},
  clearWatch:function(r){delete watch[r];if(!Object.keys(watch).length)post({a:'loc_watch',on:0})}};
try{Object.defineProperty(navigator,'geolocation',{value:g,configurable:true})}catch(e){}})();"""


def up() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.6):
            return True
    except OSError:
        return False


def ensure_server() -> bool:
    if up():
        return True
    uid = os.getuid()
    subprocess.run(["launchctl", "kickstart", f"gui/{uid}/com.jhacvis.web"], capture_output=True)   # the login job, if installed
    for _ in range(8):
        time.sleep(0.5)
        if up():
            return True
    log = open(HOME / "logs" / "web.err", "a") if (HOME / "logs").is_dir() else subprocess.DEVNULL
    subprocess.Popen([sys.executable, str(HOME / "webui.py"), "--no-open"], cwd=HOME, stdout=log, stderr=log, start_new_session=True)
    for _ in range(40):
        time.sleep(0.5)
        if up():
            return True
    return False


def login_url() -> str:
    """The saved login token (state/webui_token, mode 0600) signs this window in; it never leaves this Mac."""
    try:
        t = (HOME / "state" / "webui_token").read_text().strip()
        return f"{URL}/?token={t}"
    except OSError:
        return URL + "/"


def fail(msg: str) -> None:
    subprocess.run(["osascript", "-e", f'display alert "Jhacvis" message "{msg}"'], capture_output=True)
    sys.exit(1)


def run_native() -> None:
    import objc
    from AppKit import (NSApplication, NSApplicationActivationPolicyRegular, NSBackingStoreBuffered, NSColor, NSImage, NSMakeRect,
                        NSWindow, NSWindowStyleMaskClosable, NSWindowStyleMaskMiniaturizable, NSWindowStyleMaskResizable,
                        NSWindowStyleMaskTitled, NSWorkspace, NSMenu, NSMenuItem)
    from Foundation import NSObject, NSURL, NSURLRequest, NSBundle
    from WebKit import WKWebView, WKWebViewConfiguration, WKWebsiteDataStore, WKUserContentController, WKUserScript

    info = NSBundle.mainBundle().infoDictionary()
    info["CFBundleName"] = "Jhacvis"                       # menu-bar name instead of "Python"
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    icon = NSImage.alloc().initWithContentsOfFile_(str(HOME / "icon.png"))
    if icon:
        app.setApplicationIconImage_(icon)

    class Delegate(NSObject):
        # Page opens in the window; links to other sites open in the default browser; the microphone is granted to the local page only.
        def webView_decidePolicyForNavigationAction_decisionHandler_(self, wv, action, handler):
            u = action.request().URL()
            local = u is None or str(u.host() or "") in ("127.0.0.1", "localhost") or str(u.scheme()) in ("about", "blob", "data")
            if not local and action.navigationType() == 0:    # a clicked link
                NSWorkspace.sharedWorkspace().openURL_(u)
                handler(0)                                     # cancel
            else:
                handler(1)                                     # allow

        def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, wv, cfg, action, feat):
            u = action.request().URL()
            if u is not None:
                NSWorkspace.sharedWorkspace().openURL_(u)      # target=_blank
            return None

        def webView_requestMediaCapturePermissionForOrigin_initiatedByFrame_type_decisionHandler_(self, wv, origin, frame, typ, handler):
            # Microphone only (never the camera), and only for Jhacvis' own local page. The app has its own macOS microphone
            # permission, which works where the background server's does not.
            ok = int(typ) == 1 and str(origin.host() or "") in ("127.0.0.1", "localhost")
            handler(1 if ok else 2)                            # WKPermissionDecisionGrant / Deny

        def applicationShouldTerminateAfterLastWindowClosed_(self, app):
            return True

        def webViewWebContentProcessDidTerminate_(self, wv):
            wv.reload()

        # --- Google Earth cannot be framed by any web page, so the page asks the app to lay a native web view over the stage
        def userContentController_didReceiveScriptMessage_(self, ucc, msg):
            b = msg.body()
            try:
                act = str(b["a"])
                if act == "loc_get":
                    loc["want"] = True
                    if loc["last"] and time.time() - loc["last"][3] < 30:
                        js_loc(*loc["last"][:3]); loc["want"] = False
                    else:
                        loc_go()
                elif act == "loc_watch":
                    loc["watch"] = bool(b["on"])
                    if loc["watch"]: loc_go()
                    else: loc_maybe_stop()
                elif act == "earth_close":
                    earth_hide()
                elif act in ("earth", "earth_rect"):
                    rect = NSMakeRect(float(b["x"]), float(b["y"]), max(10.0, float(b["w"])), max(10.0, float(b["h"])))
                    if act == "earth":
                        earth_show(str(b["url"]), rect)
                    elif earth[0] is not None:
                        earth[0].setFrame_(rect)
            except Exception as e:
                dbg(f"bridge error: {e}")

        # --- CoreLocation callbacks
        def locationManager_didUpdateLocations_(self, mgr, locs):
            l = locs[-1]
            c = l.coordinate()
            loc["last"] = (c.latitude, c.longitude, max(1.0, float(l.horizontalAccuracy())), time.time())
            dbg(f"location {c.latitude:.3f},{c.longitude:.3f}")
            js_loc(*loc["last"][:3]); loc["want"] = False; loc_maybe_stop()

        def locationManager_didFailWithError_(self, mgr, err):
            dbg(f"location error {err.code()}")
            if err.code() == 0:
                return                                           # "location unknown yet": macOS keeps looking, keep waiting
            js_loc(code=1 if err.code() == 1 else 2); loc["want"] = False; loc_maybe_stop()

        def locationManagerDidChangeAuthorization_(self, mgr):
            st = CLLocationManager.authorizationStatus()
            dbg(f"location authorization {st}")
            if st in (3, 4) and (loc["want"] or loc["watch"]):
                mgr.startUpdatingLocation(); mgr.requestLocation()
            elif st in (1, 2):
                js_loc(code=1)

        def webView_didFinishNavigation_(self, w, nav):
            if w is earth[0]:
                dbg("earth loaded")

        def webView_didFailProvisionalNavigation_withError_(self, w, nav, err):
            if w is earth[0]:
                dbg(f"earth failed: {err.localizedDescription()}")

    def dbg(m):
        if os.environ.get("JHACVIS_DEBUG"):
            with open(HOME / "logs" / "launcher.log", "a") as f:
                f.write(m + "\n")

    earth = [None]                       # the overlay web view, when Google Earth is showing
    SAFARI = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"

    def earth_show(url: str, rect) -> None:
        if urlparse(url).scheme != "https" or urlparse(url).hostname != "earth.google.com":
            dbg("refused non-Earth url"); return                # the page can only ever ask for Earth
        if earth[0] is None:
            c = WKWebViewConfiguration.alloc().init()
            c.setWebsiteDataStore_(WKWebsiteDataStore.defaultDataStore())
            e = WKWebView.alloc().initWithFrame_configuration_(rect, c)
            e.setCustomUserAgent_(SAFARI)                      # Earth refuses unknown browsers
            e.setNavigationDelegate_(d)
            e.setUIDelegate_(d)
            wv.addSubview_(e)
            earth[0] = e
        earth[0].setFrame_(rect)
        earth[0].loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))
        dbg("earth show " + url)

    def earth_hide() -> None:
        if earth[0] is not None:
            earth[0].removeFromSuperview()
            earth[0] = None
            dbg("earth closed")

    # --- location: this Mac's position through macOS (the page's own geolocation cannot ask for it inside this app)
    from CoreLocation import CLLocationManager
    loc = {"mgr": None, "last": None, "watch": False, "want": False}

    def js_loc(la=0.0, lo=0.0, ac=0.0, code=0):
        wv.evaluateJavaScript_completionHandler_(f"window.__jhLoc&&window.__jhLoc({la},{lo},{ac},{code})", None)
        if os.environ.get("JHACVIS_DEBUG"):
            def later():
                wv.evaluateJavaScript_completionHandler_("typeof lastPos!=='undefined'&&lastPos?JSON.stringify(lastPos)+' place='+placeName:'page has no position'", lambda r, e: dbg(f"page sees: {r} {e or ''}"))
            from PyObjCTools import AppHelper
            AppHelper.callLater(2.5, later)

    def loc_manager():
        if loc["mgr"] is None:
            m = CLLocationManager.alloc().init()
            m.setDelegate_(d)
            m.setDesiredAccuracy_(-1.0)                          # kCLLocationAccuracyBest
            loc["mgr"] = m
        return loc["mgr"]

    def loc_go() -> None:
        m = loc_manager()
        st = CLLocationManager.authorizationStatus()
        dbg(f"location status {st}")
        if st == 0:
            m.requestWhenInUseAuthorization()                    # the macOS permission prompt for Jhacvis
        elif st in (1, 2):
            js_loc(code=1); return                               # restricted / denied
        m.startUpdatingLocation()
        m.requestLocation()                                      # one-shot as well: usually the quicker first fix
        ip_fallback()                                            # only acts if macOS has produced nothing after 6 s

    def ip_fallback() -> None:
        """No fix from macOS (a Mac that cannot reach Apple's Wi-Fi positioning, for example): use an approximate, city-level
        position from the Mac's public IP address. This sends that IP to ipwho.is (free, no key). Off: JHACVIS_IP_LOCATION=off."""
        if os.environ.get("JHACVIS_IP_LOCATION", "on").lower() == "off":
            return
        def work():
            try:
                import httpx
                j = httpx.get("https://ipwho.is/", params={"fields": "success,latitude,longitude"}, timeout=6, headers={"User-Agent": "Jhacvis"}).json()
                if j.get("success") and j.get("latitude") is not None:
                    la, lo = float(j["latitude"]), float(j["longitude"])
                    from PyObjCTools import AppHelper

                    def deliver():
                        if loc["want"] or loc["watch"]:
                            loc["last"] = (la, lo, 5000.0, time.time())
                            dbg(f"location (approximate, from IP) {la:.2f},{lo:.2f}")
                            js_loc(la, lo, 5000.0); loc["want"] = False
                    AppHelper.callAfter(deliver)
            except Exception as e:
                dbg(f"ip fallback failed: {e}")

        def check():
            fresh = loc["last"] is not None and time.time() - loc["last"][3] < 120
            if (loc["want"] or loc["watch"]) and not fresh:
                work()
        import threading
        threading.Timer(6.0, check).start()

    def loc_maybe_stop() -> None:
        if loc["mgr"] is not None and not loc["watch"] and not loc["want"]:
            loc["mgr"].stopUpdatingLocation()

    d = Delegate.alloc().init()
    app.setDelegate_(d)
    cfg = WKWebViewConfiguration.alloc().init()
    cfg.userContentController().addScriptMessageHandler_name_(d, "jhacvis")
    cfg.setMediaTypesRequiringUserActionForPlayback_(0)          # spoken directions are triggered by GPS, not by a click: let them play
    cfg.userContentController().addUserScript_(WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(GEO_SHIM, 0, True))   # geolocation backed by macOS
    cfg.setWebsiteDataStore_(WKWebsiteDataStore.defaultDataStore())   # keeps the 30-day login and your saved settings
    style = NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(0, 0, 1280, 820), style, NSBackingStoreBuffered, False)
    win.setTitle_("Jhacvis")
    win.setMinSize_((760, 520))
    win.setBackgroundColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(0.004, 0.024, 0.063, 1))   # the page's own dark, no white flash
    win.setTitlebarAppearsTransparent_(True)
    if not win.setFrameUsingName_("JhacvisMain"):
        win.center()
    win.setFrameAutosaveName_("JhacvisMain")                   # remembers size and position
    wv = WKWebView.alloc().initWithFrame_configuration_(win.contentView().bounds(), cfg)
    wv.setAutoresizingMask_(18)                                # width + height resize with the window
    wv.setNavigationDelegate_(d)
    wv.setUIDelegate_(d)
    wv.setValue_forKey_(False, "drawsBackground")
    win.contentView().addSubview_(wv)
    wv.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(login_url())))
    if os.environ.get("JHACVIS_PROBE_JS"):                     # debugging aid: run a script in the window and log what it returns
        from PyObjCTools import AppHelper
        for delay in (10, 16):
            AppHelper.callLater(delay, lambda: wv.evaluateJavaScript_completionHandler_(os.environ["JHACVIS_PROBE_JS"], lambda r, e: dbg(f"probe: {r} {e or ''}")))

    menubar = NSMenu.alloc().init(); item = NSMenuItem.alloc().init(); menubar.addItem_(item)
    appmenu = NSMenu.alloc().init()
    appmenu.addItemWithTitle_action_keyEquivalent_("Reload", "reload:", "r")
    appmenu.addItemWithTitle_action_keyEquivalent_("Quit Jhacvis", "terminate:", "q")
    item.setSubmenu_(appmenu); app.setMainMenu_(menubar)
    wv.setNextResponder_(None) if False else None
    win.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    app.run()


def run_chrome_fallback() -> None:
    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not Path(chrome).exists():
        fail("Could not open a window. Open " + URL + " in a browser instead.")
    prof = Path.home() / "Library" / "Application Support" / "Jhacvis" / "Chrome"
    prof.mkdir(parents=True, exist_ok=True)
    os.execv(chrome, [chrome, f"--app={login_url()}", f"--user-data-dir={prof}", "--window-size=1280,820", "--no-first-run"])


def main() -> None:
    if not ensure_server():
        fail("The Jhacvis server did not start. See logs/web.err in the Jhacvis folder.")
    try:
        import WebKit  # noqa: F401
        run_native()
    except ImportError:
        run_chrome_fallback()


if __name__ == "__main__":
    main()
