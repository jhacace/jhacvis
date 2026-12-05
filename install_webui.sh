#!/bin/sh
# Keeps the Jhacvis web server running: starts at login, restarts itself if it stops, keeps the Mac awake while it runs.
# Usage: ./install_webui.sh [install|uninstall|status]
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
D="$HOME/Library/LaunchAgents"; P="$D/com.jhacvis.web.plist"; U="$(id -u)"; PORT="${JHACVIS_PORT:-8765}"
up() { lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; }
case "${1:-install}" in
  install)
    mkdir -p "$D" "$ROOT/logs"
    launchctl bootout "gui/$U" "$P" 2>/dev/null || true
    pkill -f "webui.py" 2>/dev/null || true; sleep 1          # stop a hand-started copy so the port is free
    sed "s#__JARVIS_HOME__#$ROOT#g" "$ROOT/launchd/com.jhacvis.web.plist" > "$P"
    plutil -lint "$P" >/dev/null
    launchctl bootstrap "gui/$U" "$P"
    for i in 1 2 3 4 5 6 7 8; do sleep 1; up && break; done
    if up; then echo "Jhacvis web server is running and will start at every login (logs: logs/web.log, logs/web.err)."
    else echo "It did not start. Look at logs/web.err"; exit 1; fi ;;
  uninstall)
    launchctl bootout "gui/$U" "$P" 2>/dev/null || true; rm -f "$P"
    echo "Removed. The web server no longer starts by itself (start it by hand: .venv/bin/python webui.py)." ;;
  status)
    if launchctl print "gui/$U/com.jhacvis.web" >/dev/null 2>&1; then echo "job: installed"; launchctl print "gui/$U/com.jhacvis.web" | grep -E "^\s*(state|pid|runs|last exit code) =" ; else echo "job: not installed"; fi
    up && echo "server: listening on 127.0.0.1:$PORT" || echo "server: NOT running"
    pmset -g assertions 2>/dev/null | grep -i "caffeinate" | head -2 || true ;;
  *) echo "usage: $0 install|uninstall|status"; exit 2 ;;
esac
