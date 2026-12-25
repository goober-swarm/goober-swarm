#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_IMG="$ROOT_DIR/images/base/base-ai.qcow2"
# The OS layer (packer/os.pkr.hcl) the base image is built on, and the hash of the inputs it was built from.
OS_IMG="$ROOT_DIR/images/os/os-ai.qcow2"
OS_STAMP="$ROOT_DIR/images/os-layer.sha256"
STATE_IMG="$ROOT_DIR/images/session-overlay.qcow2"
# The data disk (#171): /home/aiuser, the Gooberverse key and the sandbox runner's state live here, so logins, Settings,
# the app password, tasks and workspace clones survive `./vm.sh rebuild`. Standalone, not backed by the base image.
DATA_IMG="$ROOT_DIR/images/data.qcow2"
DATA_SIZE="${GOOBER_DATA_SIZE:-64G}"
BACKUP_DIR="$ROOT_DIR/images/state-backups"
ORCH_DIR="$ROOT_DIR/orchestrator"
PID_FILE="/tmp/ai-orchestrator-vm.pid"
QMP_SOCK="/tmp/ai-orchestrator-qmp.sock"
# The VM's SSH key (#36): made once, kept outside the repository, baked into the image at build time.
KEY_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/goober"
SSH_KEY="$KEY_DIR/vm_ed25519"
KNOWN_HOSTS="$KEY_DIR/vm_known_hosts"

mkdir -p "$ROOT_DIR/images" "$ORCH_DIR"

# ---------- this machine ----------
# Runs on Linux (x86_64, KVM) and on Apple silicon Macs (Hypervisor.framework, #274). The guest always has the host's
# architecture. macOS ships bash 3.2 and BSD tools, so this script avoids mapfile, declare -A and GNU-only flags.
HOST_OS="$(uname -s)"
case "$(uname -m)" in
  arm64|aarch64) GUEST_ARCH=arm64; QEMU=qemu-system-aarch64 ;;
  *)             GUEST_ARCH=amd64; QEMU=qemu-system-x86_64 ;;
esac
if [[ "$HOST_OS" == "Darwin" ]]; then
  ACCEL="${GOOBER_ACCEL:-hvf}"
  # Goober Swarm.app brings its own QEMU and writes where it is to .app-tools, so this script also finds it when it is
  # run by hand. Without the app (from source), QEMU comes from Homebrew. Packer is downloaded into .host-tools.
  MAC_TOOLS="${GOOBER_TOOLS:-$(cat "$ROOT_DIR/.app-tools" 2>/dev/null || true)}"
  export PATH="${MAC_TOOLS:+$MAC_TOOLS/bin:}$ROOT_DIR/.host-tools/bin:$PATH:/opt/homebrew/bin"
else
  ACCEL="${GOOBER_ACCEL:-kvm}"
fi
# GOOBER_ACCEL=tcg emulates the CPU in software. It is for tests on machines without virtualization: far too slow to use.
if [[ "$ACCEL" == "tcg" ]]; then CPU_MODEL=max; else CPU_MODEL=host; fi

find_firmware() {  # prints the UEFI firmware an arm64 VM boots with (amd64 uses QEMU's own BIOS: prints nothing)
  [[ "$GUEST_ARCH" == "arm64" ]] || return 0
  local f
  for f in "${GOOBER_FIRMWARE:-}" "${MAC_TOOLS:-}/share/qemu/edk2-aarch64-code.fd" /opt/homebrew/share/qemu/edk2-aarch64-code.fd /usr/share/AAVMF/AAVMF_CODE.fd \
           /usr/share/qemu-efi-aarch64/QEMU_EFI.fd; do
    if [[ -n "$f" && -f "$f" ]]; then echo "$f"; return 0; fi
  done
  return 1
}

sha256() { if command -v sha256sum >/dev/null 2>&1; then sha256sum; else shasum -a 256; fi; }

# ---------- host dependencies ----------
# apt packages providing what this script needs on the host (packer comes from HashiCorp's apt repo).
if [[ "$GUEST_ARCH" == "arm64" ]]; then QEMU_PKGS=(qemu-system-arm qemu-efi-aarch64); else QEMU_PKGS=(qemu-system-x86); fi
HOST_PKGS=("${QEMU_PKGS[@]}" qemu-utils xorriso python3 curl gpg wmctrl tigervnc-viewer)

# What each command needs. A Mac makes the cloud-init disk with its own hdiutil, and may have no python3.
if [[ "$HOST_OS" == "Darwin" ]]; then RUN_TOOLS=("$QEMU" qemu-img); BUILD_TOOLS=("${RUN_TOOLS[@]}" packer ssh-keygen)
else RUN_TOOLS=("$QEMU" qemu-img python3); BUILD_TOOLS=("${RUN_TOOLS[@]}" packer xorriso ssh-keygen); fi

check_deps() {  # usage: check_deps cmd...   -> exit with a hint if any is missing
  local missing=()
  for c in "$@"; do command -v "$c" >/dev/null 2>&1 || missing+=("$c"); done
  if (( ${#missing[@]} )); then
    echo "[!] Missing host tools: ${missing[*]}"
    echo "    Run './vm.sh deps' to install everything this project needs."
    exit 1
  fi
  if ! find_firmware >/dev/null; then
    echo "[!] No UEFI firmware for arm64 VMs found (it comes with QEMU). Run './vm.sh deps'."
    exit 1
  fi
  if [[ "$ACCEL" == "hvf" && "$(sysctl -n kern.hv_support 2>/dev/null)" != "1" ]]; then
    echo "[!] This Mac does not offer hardware virtualization (kern.hv_support is not 1), so the VM can't run here."
    exit 1
  fi
  if [[ "$ACCEL" == "kvm" ]] && [[ ! -r /dev/kvm || ! -w /dev/kvm ]]; then
    echo "[!] No access to /dev/kvm. Enable virtualization in the BIOS, then: sudo usermod -aG kvm \$USER (and log in again)."
    exit 1
  fi
}

require_supported_mac() {
  if [[ "$HOST_OS" == "Darwin" && "$GUEST_ARCH" != "arm64" ]]; then
    echo "[!] Goober Swarm needs a Mac with Apple silicon (M1 or newer). Intel Macs are not supported."
    exit 1
  fi
}

# The only tool a Mac with the app still downloads. Pinned, and checked before it is used.
PACKER_VERSION=1.16.3
PACKER_SHA256_DARWIN_ARM64=ff6184d8c9c633c177d6b6e96965cf735fdfb797d9401d14ab0d7644850a2e08

cmd_deps_macos() {
  if ! command -v packer >/dev/null 2>&1; then
    echo "[*] Downloading Packer $PACKER_VERSION from HashiCorp..."
    local bin="$ROOT_DIR/.host-tools/bin" zip="$ROOT_DIR/.host-tools/packer.zip"
    mkdir -p "$bin"
    curl -fsSL --retry 3 -o "$zip" "https://releases.hashicorp.com/packer/$PACKER_VERSION/packer_${PACKER_VERSION}_darwin_arm64.zip"
    if [[ "$(sha256 < "$zip" | cut -d' ' -f1)" != "$PACKER_SHA256_DARWIN_ARM64" ]]; then
      rm -f "$zip"; echo "[!] The Packer download is damaged (wrong checksum). Try again."; exit 1
    fi
    unzip -qo "$zip" packer -d "$bin"
    rm -f "$zip"
  fi
  if ! command -v qemu-system-aarch64 >/dev/null 2>&1; then
    if ! command -v brew >/dev/null 2>&1; then
      echo "[!] QEMU is missing. The easy way is the app, which brings it along: https://goober.supernihil.party/docs/install.html#macos"
      echo "    To run from source, install Homebrew (https://brew.sh) and run './vm.sh deps' again."
      exit 1
    fi
    echo "[*] Installing QEMU with Homebrew..."
    brew install qemu
  fi
  (cd "$ROOT_DIR/packer" && packer init ai-vm.pkr.hcl)
  echo "[+] Host dependencies installed. Next: ./vm.sh build && ./vm.sh up"
}

cmd_deps() {
  if [[ "$HOST_OS" == "Darwin" ]]; then cmd_deps_macos; return; fi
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
    "$ROOT_DIR/scripts/pins/install.sh" "$ROOT_DIR/scripts/pins/uv.txt" "$ROOT_DIR/scripts/pins/pins.json" \
    "$SSH_KEY.pub" | sha256 | cut -d' ' -f1 | tr -d '\n'
  echo "-dev_admin=$PKR_VAR_dev_admin"
}

run_packer() {  # usage: run_packer <build_progress.py> <template> <image name>
  # The Mac app draws its own progress from Packer's plain output. So does a Mac without Apple's command line tools,
  # where /usr/bin/python3 only opens a dialog that offers to install them.
  if [[ "$HOST_OS" == "Darwin" ]] && { [[ "${GOOBER_APP:-0}" == "1" ]] || ! xcode-select -p >/dev/null 2>&1; }; then
    packer build -color=false -force "$2" 2>&1 | tee "$ROOT_DIR/images/build.log"
  else
    python3 "$@"
  fi
}

cmd_build() {
  check_deps "${BUILD_TOOLS[@]}"
  ensure_key
  export PKR_VAR_ssh_public_key; PKR_VAR_ssh_public_key="$(cat "$SSH_KEY.pub")"
  export PKR_VAR_ssh_private_key_file="$SSH_KEY"
  export PKR_VAR_guest_arch="$GUEST_ARCH" PKR_VAR_accelerator="$ACCEL" PKR_VAR_firmware
  PKR_VAR_firmware="$(find_firmware)"
  if [[ -n "${GOOBER_VM_MEMORY:-}" ]]; then export PKR_VAR_vm_memory="$GOOBER_VM_MEMORY"; fi
  if [[ -n "${GOOBER_VM_CPUS:-}" ]]; then export PKR_VAR_vm_cpus="$GOOBER_VM_CPUS"; fi
  if [[ "$ACCEL" == "tcg" ]]; then export PKR_VAR_boot_timeout=40m; fi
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
    run_packer "$ROOT_DIR/scripts/build_progress.py" os.pkr.hcl os-ai.qcow2
    echo "$os_hash" > "$OS_STAMP"
  else
    echo "[*] Reusing the OS layer at $OS_IMG (GOOBER_REBUILD_OS=1 rebuilds it)."
  fi
  echo "[*] Building the base image on the OS layer..."
  export PKR_VAR_os_image="$OS_IMG"
  run_packer "$ROOT_DIR/scripts/build_progress.py" ai-vm.pkr.hcl base-ai.qcow2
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
    # A fresh session disk with no data disk is a fresh install: give it one (the VM formats it on first boot).
    # A VM from before #171 keeps its old session disk and gets its data disk at the next rebuild, from a backup.
    if [[ ! -f "$DATA_IMG" ]]; then
      echo "[*] Creating the data disk that keeps logins, settings and work across rebuilds..."
      qemu-img create -q -f qcow2 "$DATA_IMG" "$DATA_SIZE"
    fi
  fi
}

data_drive() {  # the -drive arguments for the data disk, when there is one
  # The serial (it names the disk /dev/disk/by-id/virtio-goober-data in the VM) belongs on -device: newer QEMU
  # refuses serial= on -drive. The system disk boots first (bootindex 0) so the BIOS never tries this one ("No bootable device").
  [[ -f "$DATA_IMG" ]] && printf '%s\n' \
    -drive "file=$DATA_IMG,format=qcow2,if=none,id=goober-data,discard=unmap" \
    -device "virtio-blk-pci,drive=goober-data,serial=goober-data"
  return 0
}

start_in_background() {  # macOS: QEMU's -daemonize forks, which Apple's frameworks don't survive
  local log="$ROOT_DIR/images/vm.log"
  rm -f "$PID_FILE" "$QMP_SOCK"
  nohup "$QEMU" "$@" >"$log" 2>&1 </dev/null &
  local pid=$!
  for _ in {1..40}; do
    kill -0 "$pid" 2>/dev/null || break
    [[ -S "$QMP_SOCK" && -s "$PID_FILE" ]] && return 0
    sleep 0.5
  done
  echo "[!] The VM did not start. From $log:"; tail -n 20 "$log"
  kill "$pid" 2>/dev/null || true
  return 1
}

cmd_up() {
  if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    echo "[!] VM is already running (PID $(cat "$PID_FILE"))."
    exit 0
  fi

  check_deps "${RUN_TOOLS[@]}"
  cmd_init_state
  # No VM console window by default: everything happens in the web app. With a GTK window, a switched-off or locked
  # screen can stall QEMU's main loop, which also serves the VM's disks and shared folder, so the app stops answering
  # (2026-12-23). GOOBER_WINDOW=1 (or GOOBER_HEADLESS=0) opens the window for debugging the VM's console.
  local display="none"
  if [[ "${GOOBER_WINDOW:-0}" == "1" || "${GOOBER_HEADLESS:-1}" == "0" ]]; then display="gtk,gl=on"; fi
  # On a Mac the VM never gets a console window: QEMU's Cocoa window can't run in the background.
  if [[ "$HOST_OS" == "Darwin" ]]; then display="none"; fi
  local data_args=() machine_args=() arg
  while IFS= read -r arg; do data_args+=("$arg"); done < <(data_drive)
  if [[ "$GUEST_ARCH" == "arm64" ]]; then
    machine_args=(-machine "virt,accel=$ACCEL" -bios "$(find_firmware)")
    [[ "$display" == "none" ]] || machine_args+=(-device virtio-gpu-pci -device qemu-xhci -device usb-kbd -device usb-tablet)
  else
    machine_args=(-accel "$ACCEL" -vga virtio)
  fi
  [[ ${#data_args[@]} -gt 0 ]] || echo "[!] No data disk yet: a rebuild would wipe logins and work. './vm.sh rebuild' makes one from a backup."
  echo "[*] Starting AI Orchestrator VM (display: $display)..."
  # The source tree is shared read-only: the swarm runs it (and hot-reloads it) but a Goober's own CLI tools,
  # which run as aiuser, must not be able to change the running orchestrator (a stray test file landed there once).
  local qemu_args=(
    -name "ai-orchestrator" "${machine_args[@]}" -cpu "$CPU_MODEL" -smp "${GOOBER_VM_CPUS:-4}" -m "${GOOBER_VM_MEMORY:-8192}"
    -drive "file=$STATE_IMG,format=qcow2,if=none,id=system"
    -device virtio-blk-pci,drive=system,bootindex=0
    ${data_args[@]+"${data_args[@]}"}
    -display "$display"
    -netdev "user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=tcp:127.0.0.1:5700-:5700,hostfwd=tcp:127.0.0.1:5762-:5762"
    -device virtio-net-pci,netdev=net0
    -virtfs local,path="$ORCH_DIR",mount_tag=orchestrator,security_model=mapped-xattr,readonly=on
    -qmp "unix:$QMP_SOCK,server=on,wait=off"
    -pidfile "$PID_FILE"
  )
  if [[ "$HOST_OS" == "Darwin" ]]; then
    start_in_background "${qemu_args[@]}"
  else
    "$QEMU" "${qemu_args[@]}" -daemonize
  fi

  # Move and maximize VM window on Host Virtual Desktop 2 (index 1)
  if [[ "$display" == "none" || "$HOST_OS" == "Darwin" ]]; then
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

  echo "[+] VM running$([[ "$display" == "none" ]] && echo " (no window)")!"
  echo "    Web UI / HTTP API : http://127.0.0.1:5700"
  echo "    MCP Server        : http://127.0.0.1:5762/mcp  (legacy SSE: /sse)"
  echo "    SSH into VM       : ./vm.sh ssh   (key only; './vm.sh ssh admin' on GOOBER_DEV_ADMIN=1 builds)"
  echo "    Chrome debugging  : use an SSH tunnel only when needed: ./vm.sh ssh -L 9222:127.0.0.1:9222"
}

# Send a QMP command over the monitor socket (no SSH / password needed).
qmp() {
  if [[ "$HOST_OS" == "Darwin" ]]; then   # no python3 on a Mac without Apple's command line tools
    local answers
    answers="$({ printf '{"execute":"qmp_capabilities"}\n'; sleep 0.5; printf '{"execute":"%s"}\n' "$1"; sleep 0.5; } | nc -U -w 2 "$QMP_SOCK" || true)"
    [[ "$(grep -c '"return"' <<<"$answers")" -ge 2 ]]; return
  fi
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
    if [[ -f "$DATA_IMG" ]]; then echo "[+] VM stopped. Logins, settings and work are kept in $DATA_IMG."
    else echo "[+] VM stopped. Logins and work are in $STATE_IMG (a rebuild moves them to a data disk)."; fi
  else
    echo "[*] VM is not running."
    rm -f "$PID_FILE" "$QMP_SOCK"
  fi
}

vm_ssh() {  # usage: vm_ssh <user> <command...>   (no prompts: fails instead)
  local user="$1"; shift
  ssh -i "$SSH_KEY" -o IdentitiesOnly=yes -o UserKnownHostsFile="$KNOWN_HOSTS" -o StrictHostKeyChecking=accept-new \
    -o BatchMode=yes -o ConnectTimeout=10 -p 2222 "$user@127.0.0.1" "$@"
}

vm_running() { [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; }

wait_ssh() {
  for _ in {1..90}; do vm_ssh aiuser true 2>/dev/null && return 0; sleep 2; done
  echo "[!] The VM did not answer SSH within 3 minutes."; return 1
}

# Streams aiuser's home as a tar: the task database as a consistent copy (sqlite's backup API), caches left out.
BACKUP_HOME_SCRIPT='set -euo pipefail
cd /home/aiuser
db=workspace/.goober_swarm.db
tmp=$(mktemp -d); trap "rm -rf $tmp" EXIT
extra=()
if [ -f "$db" ]; then
  python3 -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close()" "$db" "$tmp/db"
  extra=(-C "$tmp" db)
fi
rc=0
tar --transform "s,^db\$,./$db," --exclude=.cache --exclude=.npm --exclude="$db" --exclude="$db-journal" \
  --exclude="$db-wal" --exclude="$db-shm" -cf - . "${extra[@]}" || rc=$?
[ "$rc" -le 1 ]   # 1: a file changed while it was read (the swarm is running); everything else is an error'

cmd_backup() {  # save the VM's state to images/state-backups/<time>/ over SSH (the VM must be running)
  vm_running || { echo "[!] The VM is not running: './vm.sh up' first."; return 1; }
  [[ -f "$SSH_KEY" ]] || { echo "[!] No VM key at $SSH_KEY."; return 1; }
  local dir; dir="$BACKUP_DIR/$(date +%Y%m%d-%H%M%S)"
  (umask 077; mkdir -p "$dir")
  echo "[*] Backing up logins, settings, tasks and workspace to $dir ..."
  if ! vm_ssh aiuser 'bash -s' <<<"$BACKUP_HOME_SCRIPT" > "$dir/home.tar"; then
    rm -rf "$dir"; echo "[!] Backup over SSH failed: nothing was changed."; return 1
  fi
  # The Gooberverse key and the sandbox state are root-only: only a GOOBER_DEV_ADMIN=1 build can read them.
  if vm_ssh goober-admin 'sudo -n tar -C /var/lib -cf - goober-link goober-task 2>/dev/null' > "$dir/system.tar" 2>/dev/null; then
    echo "[+] Included the swarm's Gooberverse key (goober-admin)."
  else
    rm -f "$dir/system.tar"
    echo "[*] No goober-admin in this VM: the Gooberverse key is not in the backup (friends will see a new swarm ID)."
  fi
  chmod -R go-rwx "$dir"
  echo "[+] Backup saved: $dir ($(du -sh "$dir" | cut -f1)). It holds logins: keep it private."
  LAST_BACKUP="$dir"
}

make_data_disk() {  # usage: make_data_disk <backup dir>  -> images/data.qcow2 holding that backup (no root needed)
  local backup="$1" mkfs staging raw
  mkfs="$(command -v mkfs.ext4 || echo /usr/sbin/mkfs.ext4)"
  [[ -x "$mkfs" ]] || { echo "[!] mkfs.ext4 is missing: sudo apt-get install e2fsprogs"; return 1; }
  staging="$ROOT_DIR/images/data-staging"; raw="$ROOT_DIR/images/data.raw"
  rm -rf "$staging" "$raw"
  (umask 077; mkdir -p "$staging/home/aiuser")
  tar -xf "$backup/home.tar" -C "$staging/home/aiuser"
  [[ -f "$backup/system.tar" ]] && tar -xf "$backup/system.tar" -C "$staging"
  chmod -R u+rwX "$staging"    # mkfs reads every file as this user; owners are put right inside the VM at boot
  truncate -s "$DATA_SIZE" "$raw"
  "$mkfs" -q -F -L goober-data -m 0 -d "$staging" "$raw"
  qemu-img convert -q -f raw -O qcow2 "$raw" "$DATA_IMG.tmp"
  mv "$DATA_IMG.tmp" "$DATA_IMG"
  rm -rf "$staging" "$raw"
  echo "[+] Data disk ready at $DATA_IMG, from $backup."
}

cmd_rebuild() {
  # A new base image starts a fresh session disk: the old overlay's blocks belong to the old base and would corrupt
  # the new one. The data disk (#171) is kept, so logins, settings, tasks and workspace clones survive.
  # A VM from before the data disk: back it up first and build the data disk from that backup.
  local migrate=0
  if [[ ! -f "$DATA_IMG" && -f "$STATE_IMG" ]]; then
    migrate=1
    echo "[*] This VM has no data disk yet: its state will be backed up and moved to one, so nothing is lost."
  elif [[ -f "$DATA_IMG" ]]; then
    echo "[*] Rebuilding the image. Logins, settings, tasks and workspace stay on $DATA_IMG."
  fi
  if [[ "${GOOBER_YES:-0}" != "1" ]]; then
    if [[ -t 0 ]]; then
      read -r -p "    Continue? [y/N] " answer
      [[ "$answer" == [yY]* ]] || { echo "[*] Nothing changed."; exit 1; }
    else
      echo "    Not a terminal: set GOOBER_YES=1 to confirm."; exit 1
    fi
  fi
  if (( migrate )); then
    if ! vm_running; then GOOBER_HEADLESS=1 cmd_up; fi
    wait_ssh || { echo "[!] Nothing changed: start the VM and try again."; exit 1; }
    cmd_backup || exit 1
  fi
  cmd_down
  cmd_build
  if (( migrate )); then make_data_disk "$LAST_BACKUP"; fi
  rm -f "$STATE_IMG"
  cmd_up
}

cmd_reset_state() {
  echo "[!] Wiping persistent session state: the session disk and the data disk (logins, settings, tasks, work)..."
  cmd_down
  rm -f "$STATE_IMG" "$DATA_IMG"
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
    -p 2222 goober-admin@127.0.0.1 'd=$(mktemp -d) && tar -xf - -C "$d" && sudo -n env PINS="$d/pins" bash "$d/install-searxng.sh"; s=$?; rm -rf "$d"; exit $s' \
    < <(tar -cf - -C "$ROOT_DIR/scripts" install-searxng.sh pins/searxng.txt) \
    || { echo "[!] Could not install over SSH as goober-admin (only GOOBER_DEV_ADMIN=1 builds have it). Use ./vm.sh rebuild."; exit 1; }
}

cmd_vnc() {
  ADDR=$(grep -o "127\.0\.0\.1:[0-9]*" "$ROOT_DIR/images/build.log" 2>/dev/null | tail -n 1 || true)
  if [[ -z "$ADDR" ]]; then echo "[!] No active Packer VNC session found in images/build.log"; exit 1; fi
  echo "[*] Connecting to $ADDR..."
  vncviewer "$ADDR" >/dev/null 2>&1 &
}

require_supported_mac
case "${1:-}" in
  deps)        cmd_deps ;;
  check)       check_deps "${BUILD_TOOLS[@]}"; echo "[+] Host dependencies OK" ;;
  status)      if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then echo "running"; else echo "stopped"; exit 1; fi ;;
  vnc)         cmd_vnc ;;
  build)       cmd_build ;;
  up)          cmd_up ;;
  down)        cmd_down ;;
  rebuild)     cmd_rebuild ;;
  backup)      cmd_backup ;;
  ssh)         shift; cmd_ssh "$@" ;;
  searxng)     cmd_searxng ;;
  reset-state) cmd_reset_state ;;
  clean)       cmd_clean ;;
  *)
    echo "Usage: $0 {deps|check|build|up|down|status|rebuild|backup|reset-state|clean|ssh|searxng|vnc}"
    echo "  deps         install host tools (qemu, packer, xorriso, ...) and KVM access"
    echo "  check        only check that the host tools and hardware virtualization are there"
    echo "  build        build the base VM image (Ubuntu 24.04 + every agent CLI), reusing the OS layer (GOOBER_REBUILD_OS=1: not)"
    echo "  up / down    start / gracefully stop the VM (no window; GOOBER_WINDOW=1 up: with a console window)"
    echo "  status       is the VM running?"
    echo "  rebuild      rebuild the base image; logins, settings, tasks and work stay on the data disk"
    echo "  backup       save logins, settings, tasks and work to images/state-backups/ (VM running)"
    echo "  reset-state  wipe logins, settings, tasks and workspace (fresh session and data disks)"
    echo "  clean        remove caches and compact the overlay disk"
    echo "  ssh [admin]  log in with the VM key (GOOBER_DEV_ADMIN=1 build: 'admin' gives sudo)"
    exit 1
    ;;
esac
