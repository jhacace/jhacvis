#!/bin/sh
# Installs/uninstalls Jhacvis background jobs. Usage: ./install_schedule.sh [install|uninstall]
set -e
case "${1:-install}" in install|uninstall) ;; *) echo "usage: $0 install|uninstall"; exit 2;; esac
ROOT="$(cd "$(dirname "$0")" && pwd)"
D="$HOME/Library/LaunchAgents"; mkdir -p "$D" "$ROOT/logs"
# brief, wrap and qa are no longer scheduled (qa runs only when the Today page is being looked at): they run only on request (menu bar, web quick actions, or `proactive.py brief|wrap`).
for j in brief wrap qa; do
  P="$D/com.jhacvis.$j.plist"; launchctl bootout "gui/$(id -u)" "$P" 2>/dev/null || true; rm -f "$P"
done
for j in reflect watch prep slackai meetings meetalert calsync slack discord; do
  P="$D/com.jhacvis.$j.plist"
  launchctl bootout "gui/$(id -u)" "$P" 2>/dev/null || true
  if [ "${1:-install}" = "install" ]; then
    sed "s#__JHACVIS_HOME__#$ROOT#g; s#__HOME__#$HOME#g" "$ROOT/launchd/com.jhacvis.$j.plist" > "$P"
    plutil -lint "$P" >/dev/null
    launchctl bootstrap "gui/$(id -u)" "$P"; echo "installed $j"
  else rm -f "$P"; echo "removed $j"; fi
done
