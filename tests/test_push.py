import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import push  # noqa: E402

GOOD = {"endpoint": "https://web.push.apple.com/abc123", "keys": {"p256dh": "k", "auth": "a"}}


def _iso(tmp_path, monkeypatch):
    monkeypatch.setattr(push, "STATE", tmp_path)
    monkeypatch.setattr(push, "KEY_FILE", tmp_path / "vapid_private.pem")
    monkeypatch.setattr(push, "SUBS_FILE", tmp_path / "push_subs.json")
    monkeypatch.setattr(push, "DEVICES_FILE", tmp_path / "devices.json")


def test_rejects_bad_subscriptions():
    assert push.valid_subscription(GOOD)
    assert not push.valid_subscription({"endpoint": "http://web.push.apple.com/x", "keys": GOOD["keys"]})      # not https
    assert not push.valid_subscription({"endpoint": "https://evil.example.com/x", "keys": GOOD["keys"]})      # not a push relay
    assert not push.valid_subscription({"endpoint": "https://web.push.apple.com.evil.com/x", "keys": GOOD["keys"]})
    assert not push.valid_subscription({"endpoint": GOOD["endpoint"], "keys": {"p256dh": "k"}})
    assert not push.valid_subscription("nope")


def test_key_is_private_and_public_key_is_stable(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    k1 = push.public_key()
    assert (tmp_path / "vapid_private.pem").stat().st_mode & 0o777 == 0o600
    assert push.public_key() == k1 and len(k1) == 87   # 65-byte uncompressed point, base64url


def test_send_only_to_approved_devices_and_prunes(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    (tmp_path / "devices.json").write_text(json.dumps({"ok": {"status": "approved"}, "rev": {"status": "revoked"}}))
    for did in ("ok", "rev", "gone"):
        assert push.subscribe(did, "me@x", GOOD)
    sent = []
    import pywebpush
    monkeypatch.setattr(pywebpush, "webpush", lambda sub, data, **kw: sent.append(json.loads(data)))
    assert push.send("T", "body " * 100) == 1
    assert len(sent) == 1 and len(sent[0]["body"]) <= 200
    assert set(json.loads((tmp_path / "push_subs.json").read_text())) == {"ok"}   # revoked + unknown pruned


def test_generic_body_mode(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    (tmp_path / "devices.json").write_text(json.dumps({"ok": {"status": "approved"}}))
    push.subscribe("ok", "me@x", GOOD)
    sent = []
    import pywebpush
    monkeypatch.setattr(pywebpush, "webpush", lambda sub, data, **kw: sent.append(json.loads(data)))
    monkeypatch.setenv("JHACVIS_PUSH_BODY", "0")
    push.send("Secret title", "secret text")
    assert "secret" not in json.dumps(sent).lower()


def test_send_never_raises(tmp_path, monkeypatch):
    _iso(tmp_path, monkeypatch)
    assert push.send("a", "b") == 0
