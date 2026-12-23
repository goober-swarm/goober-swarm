#!/usr/bin/env bash
# Build dist/GooberSwarm-macos-arm64.tar.gz: "Goober Swarm.app" for Apple silicon Macs (#274). Like the AppImage it
# carries only this repo's scripts; the VM is built on the user's Mac on first run. Nothing is compiled, so this runs on
# Linux and macOS. Usage: scripts/build_macos_app.sh [version]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-$(git -C "$ROOT" describe --tags --always --dirty 2>/dev/null || echo dev)}"
APP="$ROOT/dist/macos/Goober Swarm.app" OUT="$ROOT/dist/GooberSwarm-macos-arm64.tar.gz"
SHARE="$APP/Contents/Resources/goober-swarm"

rm -rf "$ROOT/dist/macos"
mkdir -p "$SHARE" "$APP/Contents/MacOS"
# Only files tracked by git, the same set as the AppImage.
git -C "$ROOT" ls-files -z -- vm.sh orchestrator packer scripts README.md LICENSE \
  | (cd "$ROOT" && xargs -0 tar cf -) | tar xf - -C "$SHARE"
echo "$VERSION" > "$SHARE/VERSION"
cp "$ROOT/scripts/macos/GooberSwarm.icns" "$APP/Contents/Resources/"
cp "$ROOT/scripts/macos/launcher" "$APP/Contents/MacOS/goober-swarm"
chmod +x "$APP/Contents/MacOS/goober-swarm" "$SHARE/vm.sh"

# macOS wants a plain x.y.z number; build-... versions (a release run by hand) become 0.0.0.
NUMBER="$(sed -nE 's/^v?([0-9]+(\.[0-9]+){0,2}).*/\1/p' <<<"$VERSION")"
# LSArchitecturePriority: without it, macOS offers to install Rosetta for an app whose program is a script.
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Goober Swarm</string>
  <key>CFBundleIdentifier</key><string>io.github.goober-swarm.app</string>
  <key>CFBundleExecutable</key><string>goober-swarm</string>
  <key>CFBundleIconFile</key><string>GooberSwarm</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${NUMBER:-0.0.0}</string>
  <key>CFBundleVersion</key><string>${NUMBER:-0.0.0}</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string></array>
  <key>LSRequiresNativeExecution</key><true/>
  <key>LSUIElement</key><true/>
</dict>
</plist>
PLIST

rm -f "$OUT"
tar -czf "$OUT" -C "$ROOT/dist/macos" "Goober Swarm.app"
rm -rf "$ROOT/dist/macos"
echo "[+] $OUT ($(du -h "$OUT" | cut -f1))"
