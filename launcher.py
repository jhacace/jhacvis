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

HOME = Path(__file__).resolve().parent
PORT = int(os.environ.get("JHACVIS_PORT", "8765"))
URL = f"http://127.0.0.1:{PORT}"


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
    from WebKit import WKWebView, WKWebViewConfiguration, WKWebsiteDataStore

    info = NSBundle.mainBundle().infoDictionary()
    info["CFBundleName"] = "Jhacvis"                       # menu-bar name instead of "Python"
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    icon = NSImage.alloc().initWithContentsOfFile_(str(HOME / "icon.png"))
    if icon:
        app.setApplicationIconImage_(icon)

    class Delegate(NSObject):
        # Page opens in the window; links to other sites open in the default browser; the web mic is declined so
        # Jhacvis uses the Mac's own microphone through the server (no macOS mic prompt for a Python process).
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
            handler(2)                                         # WKPermissionDecisionDeny

        def applicationShouldTerminateAfterLastWindowClosed_(self, app):
            return True

        def webViewWebContentProcessDidTerminate_(self, wv):
            wv.reload()

    d = Delegate.alloc().init()
    app.setDelegate_(d)
    cfg = WKWebViewConfiguration.alloc().init()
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
