#!/usr/bin/env bash
# Build dist/GooberSwarm-macos-arm64.tar.gz: "Goober Swarm.app" for Apple silicon Macs (#274). Runs on an Apple silicon Mac
# with Apple's command line tools and Homebrew's QEMU (`brew install qemu`), which it copies into the app, so the
# person who installs it needs neither. Usage: scripts/build_macos_app.sh [version]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-$(git -C "$ROOT" describe --tags --always --dirty 2>/dev/null || echo dev)}"
MIN_MACOS=15.0   # Homebrew's oldest QEMU build is for macOS 15
APP="$ROOT/dist/macos/Goober Swarm.app" OUT="$ROOT/dist/GooberSwarm-macos-arm64.tar.gz"
RES="$APP/Contents/Resources" SHARE="$APP/Contents/Resources/goober-swarm"

rm -rf "$ROOT/dist/macos"
mkdir -p "$SHARE" "$APP/Contents/MacOS"
# Only files tracked by git, the same set as the AppImage.
git -C "$ROOT" ls-files -z -- vm.sh orchestrator packer scripts README.md LICENSE \
  | (cd "$ROOT" && xargs -0 tar cf -) | tar xf - -C "$SHARE"
echo "$VERSION" > "$SHARE/VERSION"
chmod +x "$SHARE/vm.sh"
cp "$ROOT/scripts/macos/GooberSwarm.icns" "$ROOT/scripts/macos/app/setup.html" "$RES/"
sips -Z 264 "$ROOT/brand/logo-dark.png" --out "$RES/logo.png" >/dev/null

echo "[*] Compiling the app..."
swiftc -O -swift-version 5 -target "arm64-apple-macos$MIN_MACOS" -o "$APP/Contents/MacOS/goober-swarm" "$ROOT/scripts/macos/app/main.swift"
echo "[*] Adding QEMU..."
python3 "$ROOT/scripts/macos/bundle_qemu.py" "$RES/tools"

# macOS wants a plain x.y.z number; build-... versions (a release run by hand) become 0.0.0.
NUMBER="$(sed -nE 's/^v?([0-9]+(\.[0-9]+){0,2}).*/\1/p' <<<"$VERSION")"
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
  <key>LSMinimumSystemVersion</key><string>$MIN_MACOS</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict>
</plist>
PLIST

# Ad hoc: not from a known developer, but whole, which Apple silicon requires. QEMU was signed with its entitlement above.
codesign --force --sign - "$APP"
codesign --verify --deep --strict "$APP"
rm -f "$OUT"
tar -czf "$OUT" -C "$ROOT/dist/macos" "Goober Swarm.app"
rm -rf "$ROOT/dist/macos"
echo "[+] $OUT ($(du -h "$OUT" | cut -f1))"
