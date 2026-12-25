#!/usr/bin/env bash
# Build dist/GooberSwarm-x86_64.AppImage: a launcher that carries this repo's scripts (no VM images; the VM is built
# on the user's machine on first run). Usage: scripts/build_appimage.sh [version]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${1:-$(git -C "$ROOT" describe --tags --always --dirty 2>/dev/null || echo dev)}"
TOOLS="$ROOT/.tools" APPDIR="$ROOT/dist/AppDir" OUT="$ROOT/dist/GooberSwarm-x86_64.AppImage"
PINS="$ROOT/scripts/pins"
source "$PINS/install.sh"   # versions and checksums (#353)
TOOL="$TOOLS/appimagetool-$(pin files appimagetool version)" RUNTIME="$TOOLS/runtime-$(pin files appimage-runtime version)"

mkdir -p "$TOOLS"
if [[ ! -x "$TOOL" || ! -f "$RUNTIME" ]]; then
  echo "[*] Downloading appimagetool..."
  pinned_file appimage-runtime "$RUNTIME"
  pinned_file appimagetool "$TOOL"
  chmod +x "$TOOL"
fi

echo "[*] Assembling AppDir ($VERSION)..."
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/share/goober-swarm"
# Only files tracked by git (never images/, .env or other local state); the website and docs are not needed.
git -C "$ROOT" ls-files -z -- vm.sh orchestrator packer scripts README.md LICENSE \
  | (cd "$ROOT" && xargs -0 tar cf -) | tar xf - -C "$APPDIR/usr/share/goober-swarm"
echo "$VERSION" > "$APPDIR/usr/share/goober-swarm/VERSION"
cp "$ROOT/scripts/appimage/goober-swarm.svg" "$APPDIR/usr/share/goober-swarm/"
cp "$ROOT/scripts/appimage/AppRun" "$APPDIR/AppRun"
cp "$ROOT/scripts/appimage/goober-swarm.desktop" "$APPDIR/goober-swarm.desktop"
cp "$ROOT/scripts/appimage/goober-swarm.svg" "$APPDIR/goober-swarm.svg"
ln -s goober-swarm.svg "$APPDIR/.DirIcon"
chmod +x "$APPDIR/AppRun"

echo "[*] Packing..."
rm -f "$OUT"
APPIMAGE_EXTRACT_AND_RUN=1 ARCH=x86_64 "$TOOL" --no-appstream --runtime-file "$RUNTIME" "$APPDIR" "$OUT" >/dev/null
rm -rf "$APPDIR"
echo "[+] $OUT ($(du -h "$OUT" | cut -f1))"
