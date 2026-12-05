#!/bin/sh
# Private access to the Jhacvis web UI from your iPhone/iPad over Tailscale (no public URL).
# Usage: ./tailscale_serve.sh on | off | status
# Needs: Tailscale installed + signed in on this Mac (with CLI integration), and `webui.py` running.
set -e
PORT="${JHACVIS_PORT:-8765}"
TS="$(command -v tailscale || true)"
[ -z "$TS" ] && [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ] && TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
[ -z "$TS" ] && { echo "Tailscale CLI not found. Install Tailscale, sign in, and enable CLI integration (see STATUS.md)."; exit 1; }
name() { "$TS" status --json 2>/dev/null | python3 -c 'import sys,json; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true; }
case "${1:-status}" in
  on)
    curl -fsS -o /dev/null "http://127.0.0.1:$PORT/" 2>/dev/null || curl -sS -o /dev/null -w '' "http://127.0.0.1:$PORT/" || { echo "webui.py is not running on port $PORT. Start it first: .venv/bin/python webui.py"; exit 1; }
    "$TS" serve --bg "$PORT"
    echo; echo "Private URL for your devices: https://$(name)/"
    echo "Sign in with Tailscale as the Google account in state/webui_users.json, then approve the new device on this Mac." ;;
  off)
    "$TS" serve reset; echo "Tailscale Serve is off. The web UI is reachable only on this Mac again." ;;
  status)
    "$TS" serve status; echo; echo "This Mac's tailnet name: $(name)" ;;
  *) echo "usage: $0 on|off|status"; exit 2 ;;
esac
