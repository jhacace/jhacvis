#!/bin/sh
# Builds Jhacvis.app (a Dock/Spotlight launcher) into ~/Applications. Re-run any time; it replaces the old copy.
#   ./make_app.sh            build and install    |    ./make_app.sh remove    delete it
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"; APP="$HOME/Applications/Jhacvis.app"
[ "$1" = "remove" ] && { rm -rf "$APP"; echo "removed $APP"; exit 0; }
[ -x "$ROOT/.venv/bin/python" ] || { echo "no .venv in $ROOT"; exit 1; }
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" "$HOME/Applications"
# icon: icon.png -> icns
IS="$(mktemp -d)/Jhacvis.iconset"; mkdir -p "$IS"
for s in 16 32 64 128 256 512; do
  sips -z $s $s "$ROOT/icon.png" --out "$IS/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$ROOT/icon.png" --out "$IS/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$IS" -o "$APP/Contents/Resources/Jhacvis.icns"
cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Jhacvis</string><key>CFBundleDisplayName</key><string>Jhacvis</string>
<key>CFBundleIdentifier</key><string>com.jhacvis.launcher</string><key>CFBundleExecutable</key><string>Jhacvis</string>
<key>CFBundleIconFile</key><string>Jhacvis</string><key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>1</string><key>LSMinimumSystemVersion</key><string>12.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSLocationWhenInUseUsageDescription</key><string>Jhacvis uses this Mac's location for directions, maps and "near me" when you use Jhacvis on this Mac.</string>
<key>NSMicrophoneUsageDescription</key><string>Jhacvis listens through this Mac's microphone when you tap the mic or talk to it.</string>
<key>NSLocationUsageDescription</key><string>Jhacvis uses this Mac's location for directions, maps and "near me" when you use Jhacvis on this Mac.</string>
</dict></plist>
PL
# real executable: a tiny native stub that hosts Python, so macOS gives "Jhacvis" its own permissions (Location etc.).
# It points at THIS folder, so moving the project means re-running make_app.sh
PYBASE="$("$ROOT/.venv/bin/python" -c 'import sys;print(sys.base_prefix)')"
clang -O2 -o "$APP/Contents/MacOS/Jhacvis" "$ROOT/launcher_stub.c" \
  -DPYLIB="\"$PYBASE/Python\"" -DPYBIN="\"$ROOT/.venv/bin/python\"" -DSCRIPT="\"$ROOT/launcher.py\"" -DROOT="\"$ROOT\""
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
echo "Built $APP  (open it from Spotlight, or drag it to the Dock)"
