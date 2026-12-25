#!/usr/bin/env bash
# The OS layer of the VM image (packer/os.pkr.hcl): Ubuntu packages, gh, Tailscale, Node.js, Chrome and uv. These
# change rarely, so vm.sh build reuses this layer and only re-runs scripts/provision.sh (agent CLIs, services, the
# orchestrator's own files) on top of it. Anything that changes often belongs in provision.sh, not here.
set -euxo pipefail
source /tmp/pins/install.sh   # versions and checksums: scripts/pins (#353)

export DEBIAN_FRONTEND=noninteractive

echo "==> [STEP 1/5] Installing Headless Base Tools & Python"
# No docs, man pages or translations in the image (#61), for every package installed from here on. Copyright files stay.
cat << 'INNER_EOF' | sudo tee /etc/dpkg/dpkg.cfg.d/01-goober-nodoc >/dev/null
path-exclude=/usr/share/doc/*
path-include=/usr/share/doc/*/copyright
path-exclude=/usr/share/man/*
path-exclude=/usr/share/info/*
path-exclude=/usr/share/locale/*
path-include=/usr/share/locale/locale.alias
path-exclude=/usr/share/lintian/*
INNER_EOF
# The minimal image still ships snapd; nothing here uses snaps.
sudo apt-get purge -y --auto-remove snapd || true
sudo rm -rf /snap /var/snap /var/lib/snapd /var/cache/snapd /home/*/snap
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  python3 python3-pip python3-venv git curl wget jq unzip ca-certificates gnupg less fonts-liberation \
  ripgrep fonts-noto-color-emoji ffmpeg imagemagick librsvg2-bin gifsicle webp bubblewrap libseccomp2 nftables   # @SEARCH; emoji in @SHOT; media tools (librsvg2-bin: ImageMagick reads SVG); codex sandbox + syscall policy

# Codex sandboxes its commands with bubblewrap, which needs user namespaces; Ubuntu 24.04 restricts those through
# AppArmor, so allow them for bwrap only (not system-wide).
sudo tee /etc/apparmor.d/bwrap >/dev/null <<'BWRAP_EOF'
abi <abi/4.0>,
include <tunables/global>

profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
  include if exists <local/bwrap>
}
BWRAP_EOF
sudo apparmor_parser -r /etc/apparmor.d/bwrap || true

echo "==> [STEP 2/5] Installing GitHub CLI (gh) & Tailscale"
sudo mkdir -p -m 755 /etc/apt/keyrings
GH_HOST="cli.github.com"
apt_key github-cli "https://${GH_HOST}/packages/githubcli-archive-keyring.gpg" /etc/apt/keyrings/githubcli-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://${GH_HOST}/packages stable main" | sudo tee /etc/apt/sources.list.d/github-cli.list >/dev/null
sudo apt-get update && sudo apt-get install -y gh

# Tailscale (official apt repo): "Connect Tailscale" in the web UI's settings puts the VM on the user's own tailnet.
# Not connected until the user signs in. provision.sh adds the small root helper the orchestrator controls it with.
TS_CODENAME="$(. /etc/os-release && echo "$VERSION_CODENAME")"
apt_key tailscale "https://pkgs.tailscale.com/stable/ubuntu/${TS_CODENAME}.noarmor.gpg" /usr/share/keyrings/tailscale-archive-keyring.gpg
echo "deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/ubuntu ${TS_CODENAME} main" | sudo tee /etc/apt/sources.list.d/tailscale.list >/dev/null
sudo apt-get update && sudo apt-get install -y tailscale
sudo systemctl enable --now tailscaled

echo "==> [STEP 3/5] Installing Node.js 22 LTS"
NS_HOST="deb.nodesource.com"
apt_key nodesource "https://${NS_HOST}/gpgkey/nodesource-repo.gpg.key" /etc/apt/keyrings/nodesource.gpg
echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://${NS_HOST}/node_22.x nodistro main" | sudo tee /etc/apt/sources.list.d/nodesource.list >/dev/null
sudo apt-get update && sudo apt-get install -y nodejs

echo "==> [STEP 4/5] Installing Google Chrome Stable"
GC_HOST="dl.google.com"
apt_key google-chrome "https://${GC_HOST}/linux/linux_signing_key.pub" /etc/apt/keyrings/google-chrome.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/google-chrome.gpg] https://${GC_HOST}/linux/chrome/deb/ stable main" | sudo tee /etc/apt/sources.list.d/google-chrome.list >/dev/null
sudo apt-get update && sudo apt-get install -y google-chrome-stable

cat << 'INNER_EOF' | sudo tee -a /etc/environment >/dev/null
PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true
PUPPETEER_EXECUTABLE_PATH=/usr/bin/google-chrome-stable
CHROME_DEBUG_URL=http://127.0.0.1:9222
INNER_EOF

echo "==> [STEP 5/5] Installing Python uv"
sudo pip3 install --break-system-packages --only-binary :all: --require-hashes -r "$PINS/uv.txt"

echo "==> Installing minimal stable Rust toolchain"
# rustup compares what it downloads with the checksums in that version's manifest.
pinned_file rustup-init /tmp/rustup-init
chmod +x /tmp/rustup-init
sudo env RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/usr/local/cargo /tmp/rustup-init -y --profile minimal --default-toolchain "$(pin rust)"
sudo ln -sf /usr/local/cargo/bin/* /usr/local/bin/
cat << 'INNER_EOF' | sudo tee -a /etc/environment >/dev/null
RUSTUP_HOME=/usr/local/rustup
CARGO_HOME=/var/cache/goober/cargo
CARGO_TARGET_DIR=/var/cache/goober/cargo-target
INNER_EOF
sudo rm -rf /usr/local/cargo/registry /usr/local/cargo/git
# Cargo's download and build caches live outside the toolchain; any user that runs the push gate may write them.
sudo install -d -m 1777 /var/cache/goober /var/cache/goober/cargo /var/cache/goober/cargo-target

# Leave no download leftovers in the OS layer either: the CLI layer starts from a copy of it.

sudo apt-get autoremove -y
sudo apt-get clean
sudo rm -rf /var/lib/apt/lists/* /root/.cache /tmp/* /var/tmp/*
