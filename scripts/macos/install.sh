#!/bin/bash
# Installs or updates Goober Swarm on an Apple silicon Mac (#274):
#   curl -fsSL https://github.com/goober-swarm/goober-swarm/releases/latest/download/install-macos.sh | bash
# Downloads the app, puts it in Applications and opens it. No sudo. Your VM, logins and work are not touched: they are
# in ~/.local/share/goober-swarm. GOOBER_VERSION=<tag> picks one release; GOOBER_NO_OPEN=1 only installs.
set -euo pipefail

main() {
  if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
    echo "[!] This installs Goober Swarm on Macs with Apple silicon (M1 or newer)."
    echo "    On Linux, use the AppImage: https://supernihil.party/sites/goober/#download"
    exit 1
  fi
  if (( $(sw_vers -productVersion | cut -d. -f1) < 15 )); then
    echo "[!] Goober Swarm needs macOS 15 or newer. This Mac has $(sw_vers -productVersion)."
    exit 1
  fi
  if pgrep -f "Goober Swarm.app/Contents/" >/dev/null; then
    echo "[!] Goober Swarm is running. Quit it and stop the swarm, then run this again."
    exit 1
  fi
  local base="https://github.com/goober-swarm/goober-swarm/releases/latest/download"
  if [[ -n "${GOOBER_VERSION:-}" ]]; then
    base="https://github.com/goober-swarm/goober-swarm/releases/download/$GOOBER_VERSION"
  fi
  local apps=/Applications
  [[ -w "$apps" ]] || { apps="$HOME/Applications"; mkdir -p "$apps"; }
  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

  echo "[*] Downloading Goober Swarm..."
  curl -fsSL -o "$tmp/app.tar.gz" "${GOOBER_APP_URL:-$base/GooberSwarm-macos-arm64.tar.gz}"
  tar -xzf "$tmp/app.tar.gz" -C "$tmp"
  [[ -x "$tmp/Goober Swarm.app/Contents/MacOS/goober-swarm" ]] || { echo "[!] The download is not a complete app."; exit 1; }
  rm -rf "$apps/Goober Swarm.app"
  mv "$tmp/Goober Swarm.app" "$apps/"
  echo "[+] Installed: $apps/Goober Swarm.app"
  if [[ "${GOOBER_NO_OPEN:-0}" != "1" ]]; then open "$apps/Goober Swarm.app"; fi
}

main   # in a function, so a download that stops halfway runs nothing
