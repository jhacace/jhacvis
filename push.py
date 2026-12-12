"""Web Push for Jhacvis: the same alerts the Mac shows as banners, sent to iPhones and iPads that turned them on.

Free and private by design:
- Standard Web Push (VAPID). No account, no third-party app, no cost. The browser vendor's push relay (Apple/Google)
  only carries the message, and it is end-to-end encrypted to the device (RFC 8291), so the relay cannot read it.
- The signing key is made on this Mac (state/vapid_private.pem, mode 0600) and never leaves it.
- Only approved devices of an admin login are sent to; revoking a device stops its alerts. Dead subscriptions
  (uninstalled app, 404/410) are removed automatically.
- send() never raises and never blocks an alert: the Mac banner always comes first.
- JHACVIS_PUSH_BODY=0 sends a generic "Open Jhacvis" text instead of the message content.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time
from pathlib import Path

HOME = Path(os.environ.get("JHACVIS_HOME") or Path(__file__).resolve().parent)
STATE = HOME / "state"
KEY_FILE = STATE / "vapid_private.pem"
SUBS_FILE = STATE / "push_subs.json"
DEVICES_FILE = STATE / "devices.json"
SUBJECT = "mailto:jhacvis@localhost.invalid"   # required by the spec; never contains personal details
ALLOWED_HOSTS = ("web.push.apple.com", "push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com",
                 "notify.windows.com")          # only real push relays; stops a client from making the Mac call arbitrary URLs
_lock = threading.Lock()


def _write_private(path: Path, data: str) -> None:
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data)
    os.replace(tmp, path)


def _vapid():
    from py_vapid import Vapid01
    if KEY_FILE.exists():
        return Vapid01.from_file(str(KEY_FILE))
    v = Vapid01()
    v.generate_keys()
    STATE.mkdir(exist_ok=True)
    fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(v.private_pem())
    return v


def public_key() -> str:
    """The application server key the browser needs to subscribe (URL-safe base64, uncompressed point)."""
    from cryptography.hazmat.primitives import serialization
    raw = _vapid().public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _load() -> dict:
    try:
        d = json.loads(SUBS_FILE.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    _write_private(SUBS_FILE, json.dumps(d, indent=1))


def valid_subscription(sub) -> bool:
    from urllib.parse import urlparse
    if not isinstance(sub, dict):
        return False
    ep, keys = sub.get("endpoint"), sub.get("keys")
    if not isinstance(ep, str) or not isinstance(keys, dict) or not all(isinstance(keys.get(k), str) for k in ("p256dh", "auth")):
        return False
    u = urlparse(ep)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and len(ep) < 1000 and any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def subscribe(did: str, login: str, sub: dict) -> bool:
    """Remember a device's subscription (one per device; a new one replaces the old)."""
    if not valid_subscription(sub):
        return False
    with _lock:
        d = _load()
        d[did] = {"login": login, "sub": {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]}},
                  "created": time.strftime("%Y-%m-%d %H:%M")}
        _save(d)
    return True


def unsubscribe(did: str) -> None:
    with _lock:
        d = _load()
        if d.pop(did, None) is not None:
            _save(d)


def is_subscribed(did: str) -> bool:
    return did in _load()


def _approved() -> dict:
    try:
        return json.loads(DEVICES_FILE.read_text())
    except (OSError, ValueError):
        return {}


def send(title: str, body: str, url: str = "/") -> int:
    """Push to every approved subscribed device. Returns how many were reached. Never raises."""
    try:
        subs = _load()
        if not subs:
            return 0
        from pywebpush import WebPushException, webpush
        devs = _approved()
        if os.environ.get("JHACVIS_PUSH_BODY") == "0":
            title, body = "Jhacvis", "You have a new alert. Open Jhacvis."
        payload = json.dumps({"title": str(title)[:90], "body": str(body)[:200], "url": url if url.startswith("/") else "/"})
        v = _vapid()
        ok, dead = 0, []
        for did, rec in subs.items():
            dev = devs.get(did)
            if did != "mac" and (not dev or dev.get("status") != "approved"):
                if dev is None or dev.get("status") == "revoked":
                    dead.append(did)
                continue
            try:
                webpush(rec["sub"], payload, vapid_private_key=v, vapid_claims={"sub": SUBJECT}, ttl=3600, timeout=10,
                        headers={"Urgency": "high"})
                ok += 1
            except WebPushException as e:
                code = getattr(getattr(e, "response", None), "status_code", None)
                if code in (404, 410):
                    dead.append(did)
            except Exception:
                pass
        if dead:
            with _lock:
                d = _load()
                for did in dead:
                    d.pop(did, None)
                _save(d)
        return ok
    except Exception:
        return 0
