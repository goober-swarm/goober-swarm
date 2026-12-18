#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_IMG="$ROOT_DIR/images/base/base-ai.qcow2"
# The OS layer (packer/os.pkr.hcl) the base image is built on, and the hash of the inputs it was built from.
OS_IMG="$ROOT_DIR/images/os/os-ai.qcow2"
OS_STAMP="$ROOT_DIR/images/os-layer.sha256"
STATE_IMG="$ROOT_DIR/images/session-overlay.qcow2"
ORCH_DIR="$ROOT_DIR/orchestrator"
PID_FILE="/tmp/ai-orchestrator-vm.pid"
QMP_SOCK="/tmp/ai-orchestrator-qmp.sock"
# The VM's SSH key (#36): made once, kept outside the repository, baked into the image at build time.
KEY_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/goober"
SSH_KEY="$KEY_DIR/vm_ed25519"
KNOWN_HOSTS="$KEY_DIR/vm_known_hosts"

mkdir -p "$ROOT_DIR/images" "$ORCH_DIR"

# ---------- host dependencies ----------
# apt packages providing what this script needs on the host (packer comes from HashiCorp's apt repo).
HOST_PKGS=(qemu-system-x86 qemu-utils xorriso python3 curl gpg wmctrl tigervnc-viewer)

check_deps() {  # usage: check_deps cmd...   -> exit with a hint if any is missing
  local missing=()
  for c in "$@"; do command -v "$c" >/dev/null 2>&1 || missing+=("$c"); done
  if (( ${#missing[@]} )); then
    echo "[!] Missing host tools: ${missing[*]}"
    echo "    Run './vm.sh deps' to install everything this project needs."
    exit 1
  fi
  if [[ ! -r /dev/kvm || ! -w /dev/kvm ]]; then
    echo "[!] No access to /dev/kvm. Enable virtualization in the BIOS, then: sudo usermod -aG kvm \$USER (and log in again)."
    exit 1
  fi
}

cmd_deps() {
  echo "[*] Installing host dependencies (sudo)..."
  sudo apt-get update
  sudo apt-get install -y "${HOST_PKGS[@]}"
  if ! command -v packer >/dev/null 2>&1; then
    echo "[*] Adding HashiCorp apt repository for packer..."
    curl -fsSL https://apt.releases.hashicorp.com/gpg | sudo gpg --dearmor --yes -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
    echo "deb [signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") main" \
      | sudo tee /etc/apt/sources.list.d/hashicorp.list >/dev/null
    sudo apt-get update && sudo apt-get install -y packer
  fi
  if ! id -nG | grep -qw kvm; then
    sudo usermod -aG kvm "$USER"
    echo "[!] Added $USER to the 'kvm' group: log out and back in before './vm.sh build'."
  fi
  (cd "$ROOT_DIR/packer" && packer init ai-vm.pkr.hcl)
  echo "[+] Host dependencies installed. Next: ./vm.sh build && ./vm.sh up"
}

ensure_key() {
  if [[ ! -f "$SSH_KEY" ]]; then
    echo "[*] Creating the VM's SSH key at $SSH_KEY (no password logins in the VM)..."
    (umask 077; mkdir -p "$KEY_DIR"; ssh-keygen -q -t ed25519 -N '' -C goober-vm -f "$SSH_KEY")
  fi
}

# Everything the OS layer is built from: a change to any of these rebuilds it.
os_layer_hash() {
  cat "$ROOT_DIR/packer/os.pkr.hcl" "$ROOT_DIR/scripts/provision-os.sh" "$ROOT_DIR/packer/cloud-init/user-data.tftpl" \
    "$SSH_KEY.pub" | sha256sum | cut -d' ' -f1 | tr -d '\n'
  echo "-dev_admin=$PKR_VAR_dev_admin"
}

cmd_build() {
  check_deps qemu-system-x86_64 qemu-img packer xorriso python3 ssh-keygen
  ensure_key
  export PKR_VAR_ssh_public_key; PKR_VAR_ssh_public_key="$(cat "$SSH_KEY.pub")"
  export PKR_VAR_ssh_private_key_file="$SSH_KEY"
  export PKR_VAR_dev_admin=false
  if [[ "${GOOBER_DEV_ADMIN:-0}" == "1" ]]; then
    PKR_VAR_dev_admin=true
    echo "[*] GOOBER_DEV_ADMIN=1: adding goober-admin (sudo) for development. Goobers still get no sudo."
  fi
  cd "$ROOT_DIR/packer"
  packer init os.pkr.hcl
  packer init ai-vm.pkr.hcl
  # Two layers: the OS layer (apt packages, Node.js, Chrome) is slow and changes rarely, so it is reused while its
  # inputs are unchanged and it is younger than GOOBER_OS_MAX_AGE_DAYS (default 7, so security updates still land).
  # GOOBER_REBUILD_OS=1 forces it. The CLI layer (agent CLIs, services, the orchestrator's files) is always rebuilt.
  local os_hash reason=""
  os_hash="$(os_layer_hash)"
  if [[ "${GOOBER_REBUILD_OS:-0}" == "1" ]]; then reason="GOOBER_REBUILD_OS=1"
  elif [[ ! -f "$OS_IMG" ]]; then reason="no OS layer yet"
  elif [[ "$(cat "$OS_STAMP" 2>/dev/null)" != "$os_hash" ]]; then reason="its inputs changed"
  elif [[ -n "$(find "$OS_IMG" -mtime +"${GOOBER_OS_MAX_AGE_DAYS:-7}" 2>/dev/null)" ]]; then
    reason="it is older than ${GOOBER_OS_MAX_AGE_DAYS:-7} days"
  fi
  if [[ -n "$reason" ]]; then
    echo "[*] Building the OS layer ($reason)..."
    rm -f "$OS_STAMP"
    python3 "$ROOT_DIR/scripts/build_progress.py" os.pkr.hcl os-ai.qcow2
    echo "$os_hash" > "$OS_STAMP"
  else
    echo "[*] Reusing the OS layer at $OS_IMG (GOOBER_REBUILD_OS=1 rebuilds it)."
  fi
  echo "[*] Building the base image on the OS layer..."
  export PKR_VAR_os_image="$OS_IMG"
  python3 "$ROOT_DIR/scripts/build_progress.py" ai-vm.pkr.hcl base-ai.qcow2
  # A new image has a new SSH host key.
  [[ -f "$KNOWN_HOSTS" ]] && ssh-keygen -q -R "[127.0.0.1]:2222" -f "$KNOWN_HOSTS" >/dev/null 2>&1 || true
  echo "[+] Base image ready at $BASE_IMG"
}

cmd_init_state() {
  if [[ ! -f "$BASE_IMG" ]]; then
    echo "[!] Base image missing. Run './vm.sh build' first."
    exit 1
  fi
  if [[ ! -f "$STATE_IMG" ]]; then
    echo "[*] Creating persistent session overlay disk..."
    qemu-img create -f qcow2 -b "$BASE_IMG" -F qcow2 "$STATE_IMG"
  fi
}

cmd_up() {
  if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    echo "[!] VM is already running (PID $(cat "$PID_FILE"))."
    exit 0
  fi

  check_deps qemu-system-x86_64 qemu-img python3
  cmd_init_state
  # GOOBER_HEADLESS=1: no VM console window (the AppImage uses this; everything happens in the web app)
  local display="gtk,gl=on"
  [[ "${GOOBER_HEADLESS:-0}" == "1" ]] && display="none"
  echo "[*] Starting AI Orchestrator VM (display: $display)..."
  # The source tree is shared read-only: the swarm runs it (and hot-reloads it) but a Goober's own CLI tools,
  # which run as aiuser, must not be able to change the running orchestrator (a stray test file landed there once).
  qemu-system-x86_64     -name "ai-orchestrator"     -enable-kvm     -cpu host     -smp 4     -m 8192     -drive file="$STATE_IMG",format=qcow2,if=virtio     -vga virtio     -display "$display"     -netdev user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=tcp:127.0.0.1:5700-:5700,hostfwd=tcp:127.0.0.1:5762-:5762     -device virtio-net-pci,netdev=net0     -virtfs local,path="$ORCH_DIR",mount_tag=orchestrator,security_model=mapped-xattr,readonly=on     -daemonize     -qmp unix:"$QMP_SOCK",server=on,wait=off     -pidfile "$PID_FILE"

  # Move and maximize VM window on Host Virtual Desktop 2 (index 1)
  if [[ "$display" == "none" ]]; then
    :
  elif command -v wmctrl >/dev/null 2>&1; then
    for _ in {1..15}; do
      if wmctrl -l | grep -q "ai-orchestrator"; then
        wmctrl -r "ai-orchestrator" -t 1 || true
        wmctrl -r "ai-orchestrator" -b add,maximized_vert,maximized_horz || true
        break
      fi
      sleep 0.5
    done
  else
    echo "[!] Tip: './vm.sh deps' installs wmctrl, which auto-places the VM window on Desktop 2."
  fi

  echo "[+] VM running${GOOBER_HEADLESS:+ (headless)}!"
  echo "    Web UI / HTTP API : http://127.0.0.1:5700"
  echo "    MCP Server        : http://127.0.0.1:5762/mcp  (legacy SSE: /sse)"
  echo "    SSH into VM       : ./vm.sh ssh   (key only; './vm.sh ssh admin' on GOOBER_DEV_ADMIN=1 builds)"
  echo "    Chrome debugging  : use an SSH tunnel only when needed: ./vm.sh ssh -L 9222:127.0.0.1:9222"
}

# Send a QMP command over the monitor socket (no SSH / password needed).
qmp() {
  python3 - "$QMP_SOCK" "$1" <<'PY'
import json, socket, sys
s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(sys.argv[1])
f = s.makefile("rw")
f.readline()  # greeting
for cmd in ("qmp_capabilities", sys.argv[2]):
    f.write(json.dumps({"execute": cmd}) + "\n"); f.flush(); f.readline()
PY
}

cmd_down() {
  if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    local pid; pid="$(cat "$PID_FILE")"
    echo "[*] Shutting down VM gracefully (ACPI power button)..."
    if [[ -S "$QMP_SOCK" ]] && qmp system_powerdown 2>/dev/null; then :; else
      echo "[!] No QMP socket (VM started by an older vm.sh); sending SIGTERM."
      kill "$pid" 2>/dev/null || true
    fi
    for _ in {1..60}; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    if kill -0 "$pid" 2>/dev/null; then
      echo "[!] Guest did not power off in 60s; terminating QEMU."
      kill "$pid" 2>/dev/null || true; sleep 3; kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$PID_FILE" "$QMP_SOCK"
    echo "[+] VM stopped. All CLI logins & workspace repos saved in $STATE_IMG."
  else
    echo "[*] VM is not running."
    rm -f "$PID_FILE" "$QMP_SOCK"
  fi
}

cmd_rebuild() {
  # A new base image starts a fresh session disk: the old overlay's blocks belong to the old base and would corrupt
  # the new one. Everything inside the VM is volatile: push work somewhere before rebuilding.
  echo "[!] Rebuild wipes the VM's session disk: CLI logins, workspace clones and anything not pushed."
  if [[ "${GOOBER_YES:-0}" != "1" ]]; then
    if [[ -t 0 ]]; then
      read -r -p "    Continue? [y/N] " answer
      [[ "$answer" == [yY]* ]] || { echo "[*] Nothing changed."; exit 1; }
    else
      echo "    Not a terminal: set GOOBER_YES=1 to confirm."; exit 1
    fi
  fi
  cmd_down
  cmd_build
  rm -f "$STATE_IMG"
  cmd_up
}

cmd_reset_state() {
  echo "[!] Wiping persistent session state..."
  cmd_down
  rm -f "$STATE_IMG"
  cmd_init_state
  echo "[+] Fresh session state initialized."
}

cmd_clean() {
  echo "[*] Cleaning up disused caches, temp files, and compacting overlay..."
  cmd_down
  rm -rf "$ROOT_DIR/packer/packer_cache" /tmp/packer* "$PID_FILE"
  if [[ -f "$STATE_IMG" ]]; then
    qemu-img convert -O qcow2 "$STATE_IMG" "${STATE_IMG}.tmp" && mv "${STATE_IMG}.tmp" "$STATE_IMG"
  fi
  echo "[+] Cleanup complete."
}

cmd_ssh() {  # usage: vm.sh ssh [admin] [ssh args / command]
  local user=aiuser
  if [[ "${1:-}" == "admin" ]]; then user=goober-admin; shift; fi
  [[ -f "$SSH_KEY" ]] || { echo "[!] No VM key at $SSH_KEY: build the VM first (./vm.sh build)."; exit 1; }
  exec ssh -i "$SSH_KEY" -o IdentitiesOnly=yes -o UserKnownHostsFile="$KNOWN_HOSTS" \
    -o StrictHostKeyChecking=accept-new -p 2222 "$user@127.0.0.1" "$@"
}

cmd_searxng() {  # install or update @WEB's SearXNG in the running VM (#97); needs goober-admin (GOOBER_DEV_ADMIN=1)
  [[ -f "$SSH_KEY" ]] || { echo "[!] No VM key at $SSH_KEY: build the VM first (./vm.sh build)."; exit 1; }
  ssh -i "$SSH_KEY" -o IdentitiesOnly=yes -o UserKnownHostsFile="$KNOWN_HOSTS" -o StrictHostKeyChecking=accept-new \
    -p 2222 goober-admin@127.0.0.1 'sudo -n bash -s' < "$ROOT_DIR/scripts/install-searxng.sh" \
    || { echo "[!] Could not install over SSH as goober-admin (only GOOBER_DEV_ADMIN=1 builds have it). Use ./vm.sh rebuild."; exit 1; }
}

cmd_vnc() {
  ADDR=$(grep -o "127\.0\.0\.1:[0-9]*" "$ROOT_DIR/images/build.log" 2>/dev/null | tail -n 1 || true)
  if [[ -z "$ADDR" ]]; then echo "[!] No active Packer VNC session found in images/build.log"; exit 1; fi
  echo "[*] Connecting to $ADDR..."
  vncviewer "$ADDR" >/dev/null 2>&1 &
}

case "${1:-}" in
  deps)        cmd_deps ;;
  check)       check_deps qemu-system-x86_64 qemu-img packer xorriso python3; echo "[+] Host dependencies OK" ;;
  status)      if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then echo "running"; else echo "stopped"; exit 1; fi ;;
  vnc)         cmd_vnc ;;
  build)       cmd_build ;;
  up)          cmd_up ;;
  down)        cmd_down ;;
  rebuild)     cmd_rebuild ;;
  ssh)         shift; cmd_ssh "$@" ;;
  searxng)     cmd_searxng ;;
  reset-state) cmd_reset_state ;;
  clean)       cmd_clean ;;
  *)
    echo "Usage: $0 {deps|check|build|up|down|status|rebuild|reset-state|clean|ssh|searxng|vnc}"
    echo "  deps         install host tools (qemu, packer, xorriso, ...) and KVM access"
    echo "  check        only check that the host tools and KVM access are there"
    echo "  build        build the base VM image (Ubuntu 24.04 + every agent CLI), reusing the OS layer (GOOBER_REBUILD_OS=1: not)"
    echo "  up / down    start / gracefully stop the VM (GOOBER_HEADLESS=1 up: no console window)"
    echo "  status       is the VM running?"
    echo "  rebuild      rebuild the base image and start a fresh session disk (push your work first)"
    echo "  reset-state  wipe logins and workspace (fresh overlay disk)"
    echo "  clean        remove caches and compact the overlay disk"
    echo "  ssh [admin]  log in with the VM key (GOOBER_DEV_ADMIN=1 build: 'admin' gives sudo)"
    exit 1
    ;;
esac
