#!/usr/bin/env bash
set -euxo pipefail

export DEBIAN_FRONTEND=noninteractive

echo "==> [STEP 1/9] Installing Headless Base Tools & Python"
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
  ripgrep fonts-noto-color-emoji ffmpeg imagemagick gifsicle webp bubblewrap libseccomp2   # @SEARCH; emoji in @SHOT; media tools; codex sandbox + syscall policy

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

echo "==> [STEP 2/9] Installing GitHub CLI (gh) & Tailscale"
sudo mkdir -p -m 755 /etc/apt/keyrings
GH_HOST="cli.github.com"
curl -fsSL "https://${GH_HOST}/packages/githubcli-archive-keyring.gpg" | sudo tee /etc/apt/keyrings/githubcli-archive-keyring.gpg >/dev/null
sudo chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://${GH_HOST}/packages stable main" | sudo tee /etc/apt/sources.list.d/github-cli.list >/dev/null
sudo apt-get update && sudo apt-get install -y gh

# Tailscale (official apt repo): "Connect Tailscale" in the web UI's settings puts the VM on the user's own tailnet.
# Not connected until the user signs in. The VM's user is its operator, so the orchestrator needs no sudo.
TS_CODENAME="$(. /etc/os-release && echo "$VERSION_CODENAME")"
curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${TS_CODENAME}.noarmor.gpg" | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${TS_CODENAME}.tailscale-keyring.list" | sudo tee /etc/apt/sources.list.d/tailscale.list >/dev/null
sudo apt-get update && sudo apt-get install -y tailscale
sudo systemctl enable --now tailscaled
sudo tailscale set --operator=aiuser || echo "   (tailscale operator not set: run 'sudo tailscale set --operator=aiuser' later)"

echo "==> [STEP 3/9] Installing Node.js 22 LTS"
NS_HOST="deb.nodesource.com"
curl -fsSL "https://${NS_HOST}/gpgkey/nodesource-repo.gpg.key" | sudo gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg
echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://${NS_HOST}/node_22.x nodistro main" | sudo tee /etc/apt/sources.list.d/nodesource.list >/dev/null
sudo apt-get update && sudo apt-get install -y nodejs

echo "==> [STEP 4/9] Installing Google Chrome Stable & Shared Puppeteer"
GC_HOST="dl.google.com"
curl -fsSL "https://${GC_HOST}/linux/linux_signing_key.pub" | sudo gpg --dearmor -o /etc/apt/keyrings/google-chrome.gpg
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/google-chrome.gpg] https://${GC_HOST}/linux/chrome/deb/ stable main" | sudo tee /etc/apt/sources.list.d/google-chrome.list >/dev/null
sudo apt-get update && sudo apt-get install -y google-chrome-stable

cat << 'INNER_EOF' | sudo tee -a /etc/environment >/dev/null
PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true
PUPPETEER_EXECUTABLE_PATH=/usr/bin/google-chrome-stable
CHROME_DEBUG_URL=http://127.0.0.1:9222
INNER_EOF

sudo npm install -g puppeteer-core chrome-devtools-mcp

# Browser egress boundary (#34): Chrome reaches the network only through this proxy (orchestrator/egress.py), which
# refuses private, link-local and other non-public addresses at connection time and dials the address it checked.
# If it is not running, Chrome reaches nothing (fail closed).
# It runs as its own user from a root-owned copy in the image (#36), so neither the Goobers (aiuser) nor anything that
# can write the 9p-mounted source tree can change or stop it. Changing the proxy needs a rebuild.
sudo useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin goober-egress
sudo install -d -o root -g root -m 0755 /usr/local/lib/goober
sudo install -o root -g root -m 0644 /tmp/egress.py /usr/local/lib/goober/egress.py
rm -f /tmp/egress.py
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/goober-egress.service >/dev/null
[Unit]
Description=Goober browser egress proxy
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=goober-egress
Group=goober-egress
ExecStart=/usr/bin/python3 -I /usr/local/lib/goober/egress.py --port 5763
Restart=always
RestartSec=1
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
ProtectProc=invisible
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
RestrictNamespaces=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service

[Install]
WantedBy=multi-user.target
INNER_EOF
sudo systemctl enable goober-egress.service

# Sandboxed commands (#33): with Settings → Sandbox on, a Goober's @RUN/@SERVE runs as goober-task (no login, no
# home, no groups, no sudo) in bubblewrap, on a private copy of the repo, from root-owned files in the image. Only
# aiuser may talk to it (the socket's folder is goober-task:aiuser 0750, and the runner checks SO_PEERCRED). Its own
# delegated cgroup gives every sandbox memory, CPU and process limits; without it the runner refuses to run anything.
sudo useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin goober-task
for f in task_runner.py task_transfer.py sandbox_inner.py repo_snapshot.py seccomp_policy.py sandbox_cgroup.py; do
  sudo install -o root -g root -m 0644 "/tmp/goober-task/$f" "/usr/local/lib/goober/$f"
done
rm -rf /tmp/goober-task
echo "d /run/goober-task 0750 goober-task aiuser -" | sudo tee /etc/tmpfiles.d/goober-task.conf >/dev/null
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/goober-task.service >/dev/null
[Unit]
Description=Goober task runner (sandboxed @RUN and @SERVE)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=goober-task
Group=goober-task
ExecStart=/usr/bin/python3 -I /usr/local/lib/goober/task_runner.py --socket /run/goober-task/runner.sock --client aiuser
Environment="GOOBER_TASK_STATE=/var/lib/goober-task"
Environment="GOOBER_SANDBOX_CGROUP_ROOT=/sys/fs/cgroup/system.slice/goober-task.service"
StateDirectory=goober-task
StateDirectoryMode=0700
Delegate=cpu memory pids
DelegateSubgroup=manager
Restart=always
RestartSec=2
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
# No ProtectKernelTunables/ProtectKernelLogs here: they mount over parts of /proc, and the kernel then refuses the
# fresh /proc each bwrap sandbox mounts ("Can't mount proc on /newroot/proc: Operation not permitted"). The runner
# has no capabilities, so it can't write kernel tunables anyway; every sandbox gets its own read-only view.
ProtectKernelModules=yes
ProtectClock=yes
LockPersonality=yes
RestrictSUIDSGID=yes
# Aggregate ceilings for every sandbox together (each one also has its own cgroup limits).
MemoryHigh=4G
MemoryMax=5G
TasksMax=2600
CPUQuota=300%

[Install]
WantedBy=multi-user.target
INNER_EOF
sudo systemctl enable goober-task.service

cat << 'INNER_EOF' | sudo tee /etc/systemd/system/chrome-headless.service >/dev/null
[Unit]
Description=Shared Headless Chrome Daemon for AI Agents
After=network.target goober-egress.service
Wants=goober-egress.service

[Service]
Type=simple
User=aiuser
Environment="HOME=/home/aiuser"
ExecStart=/usr/bin/google-chrome-stable \
  --headless=new \
  --no-sandbox \
  --disable-dev-shm-usage \
  --disable-gpu \
  --remote-debugging-address=127.0.0.1 \
  --remote-debugging-port=9222 \
  --proxy-server=http://127.0.0.1:5763 \
  --proxy-bypass-list=<-loopback> \
  --disable-quic \
  --force-webrtc-ip-handling-policy=disable_non_proxied_udp \
  --user-data-dir=/home/aiuser/.chrome-shared
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
INNER_EOF

sudo systemctl enable chrome-headless.service

# Older images exposed Chrome's raw DevTools Protocol through a guest-wide TCP proxy.
# Goober tools already connect to Chrome on guest loopback, so remove that proxy entirely.
sudo systemctl disable --now chrome-cdp-proxy.service 2>/dev/null || true
sudo rm -f /etc/systemd/system/chrome-cdp-proxy.service
sudo systemctl daemon-reload



echo "==> [STEP 5/9] Installing Python uv & Orchestrator Python Dependencies"
UV_HOST="astral.sh"
curl -LsSf "https://${UV_HOST}/uv/install.sh" | sudo env UV_INSTALL_DIR="/usr/local/bin" sh
# Orchestrator runtime. mcp>=2.3 is required (MCPServer API); uvicorn[standard] brings websockets for the terminals.
sudo pip3 install --break-system-packages --ignore-installed fastapi "uvicorn[standard]" "mcp>=2.3,<3" pydantic
python3 -c "import fastapi, uvicorn, websockets, pydantic; from mcp.server.mcpserver import MCPServer" \
  || { echo "[!] Orchestrator Python dependencies are broken"; exit 1; }

echo "==> [STEP 6/9] Installing Free AI CLIs Globally"
# One package per npm call so a single failure doesn't skip the rest.
# opencode-ai provides the `opencode` launcher; @xai-official/grok is xAI's Grok Build (published by xai-security).
# Paid-only (optional, unused until signed in): @anthropic-ai/claude-code, @sourcegraph/amp, veniceai-cli
for pkg in @openai/codex opencode-ai @github/copilot @kilocode/cli @xai-official/grok @anthropic-ai/claude-code @sourcegraph/amp veniceai-cli; do
  sudo npm install -g "$pkg" || echo "[!] npm install $pkg failed"
done
# Mistral Vibe (Python): shared, world-readable tool dir so aiuser can run it (not root's ~/.local)
sudo env UV_TOOL_DIR=/opt/uv-tools UV_TOOL_BIN_DIR=/usr/local/bin UV_PYTHON_INSTALL_DIR=/opt/uv-python \
  uv tool install --python 3.12 mistral-vibe || echo "[!] mistral-vibe install failed"
sudo chmod -R a+rX /opt/uv-tools; [ -d /opt/uv-python ] && sudo chmod -R a+rX /opt/uv-python
# Atlassian CLI (Rovo Dev lives under `acli rovodev`): official static Linux binary
curl -fsSLo /tmp/acli "https://acli.atlassian.com/linux/latest/acli_linux_amd64/acli" \
  && sudo install -o root -g root -m 0755 /tmp/acli /usr/local/bin/acli && rm -f /tmp/acli \
  || echo "[!] acli install failed"
for bin in codex opencode copilot kilo grok vibe acli claude amp venice; do
  command -v "$bin" >/dev/null || echo "[!] MISSING CLI: $bin"
done

# Antigravity CLI (agy), Google's successor to the deprecated Gemini CLI. Installed as aiuser into
# ~/.local/bin (already on the orchestrator's PATH) so its background self-updater can write to it.
# The installer verifies the binary's sha512 against Google's manifest. agy keeps its state in ~/.gemini/.
sudo -u aiuser -H bash -c 'curl -fsSL https://antigravity.google/cli/install.sh | bash' || echo "[!] agy install failed"
# Kiro CLI (ex Amazon Q Developer): self-updating, installs per-user into ~/.local/bin
sudo -u aiuser -H bash -c 'curl -fsSL https://cli.kiro.dev/install | bash' || echo "[!] kiro-cli install failed"
for bin in agy kiro-cli; do sudo -u aiuser -H test -x "/home/aiuser/.local/bin/$bin" || echo "[!] MISSING CLI: $bin"; done

echo "==> [STEP 7/9] Preparing Workspace & Mounting Host Orchestrator via VirtFS 9p"
mkdir -p /home/aiuser/workspace /home/aiuser/.chrome-shared

cat << 'INNER_EOF' | sudo tee /usr/local/bin/shared-browser >/dev/null
#!/usr/bin/env node
const puppeteer = require('/usr/lib/node_modules/puppeteer-core');

(async () => {
  const [, , mode = 'text', url, arg = ''] = process.argv;
  if (!url) {
    console.error('Usage: shared-browser <text|html|eval> <url> [js_expr]');
    process.exit(1);
  }
  const browser = await puppeteer.connect({
    browserURL: process.env.CHROME_DEBUG_URL || 'http://127.0.0.1:9222',
  });
  const context = await browser.createBrowserContext();
  try {
    const page = await context.newPage();
    await page.setViewport({ width: 1280, height: 800 });
    await page.goto(url, { waitUntil: 'networkidle2', timeout: 30000 });
    if (mode === 'html') {
      console.log(await page.content());
    } else if (mode === 'eval') {
      const res = await page.evaluate((code) => eval(code), arg || 'document.title');
      console.log(typeof res === 'string' ? res : JSON.stringify(res, null, 2));
    } else {
      console.log(await page.evaluate(() => document.body.innerText));
    }
  } finally {
    await context.close();
    await browser.disconnect();
  }
})().catch((err) => {
  console.error(err.message || err);
  process.exit(1);
});
INNER_EOF
sudo chmod +x /usr/local/bin/shared-browser

# Pre-register chrome-devtools-mcp (connected to shared 127.0.0.1:9222 Chrome) for all AI CLIs
mkdir -p /home/aiuser/.codex /home/aiuser/.config/opencode

# agy (DERP) manages its own MCP config (~/.gemini/config/mcp_config.json)
sudo -u aiuser -H /home/aiuser/.local/bin/agy mcp add chrome -- chrome-devtools-mcp --browserUrl http://127.0.0.1:9222 \
  || echo "[!] agy mcp add chrome failed"

cat << 'INNER_EOF' > /home/aiuser/.codex/config.toml
[mcp_servers.chrome]
command = "chrome-devtools-mcp"
args = ["--browserUrl", "http://127.0.0.1:9222"]
INNER_EOF

cat << 'INNER_EOF' > /home/aiuser/.config/opencode/opencode.json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "chrome": {
      "type": "local",
      "command": ["chrome-devtools-mcp", "--browserUrl", "http://127.0.0.1:9222"],
      "enabled": true
    }
  }
}
INNER_EOF

chown -R aiuser:aiuser /home/aiuser
sudo mkdir -p /mnt/orchestrator
# Read-only: vm.sh also shares it readonly=on. The swarm runs this code; Goobers must not edit it in place.
# Only aiuser (and root) can reach the 9p-mounted source tree; other service and task users can't even look (#36).
sudo chown root:aiuser /mnt && sudo chmod 0750 /mnt
echo "orchestrator /mnt/orchestrator 9p trans=virtio,version=9p2000.L,ro,_netdev 0 0" | sudo tee -a /etc/fstab

echo "==> [STEP 8/9] Creating Systemd Service for In-VM Orchestrator"
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/ai-orchestrator.service >/dev/null
[Unit]
Description=Goober Multi-AI Swarm Orchestrator
After=network-online.target mnt-orchestrator.mount chrome-headless.service
Wants=network-online.target chrome-headless.service

[Service]
Type=simple
User=aiuser
WorkingDirectory=/mnt/orchestrator
Environment="PATH=/usr/local/sbin:/usr/bin:/sbin:/bin:/usr/local/bin:/home/aiuser/.local/bin"
Environment="HOME=/home/aiuser"
Environment="PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true"
Environment="PUPPETEER_EXECUTABLE_PATH=/usr/bin/google-chrome-stable"
Environment="CHROME_DEBUG_URL=http://127.0.0.1:9222"
# 9p mounts don't deliver inotify events for host-side edits: poll so --reload sees them.
# Tests are excluded: adding or editing one on the host must not restart the swarm mid-task.
Environment="WATCHFILES_FORCE_POLLING=true"
Environment="GOOBER_SANDBOX_CGROUP_ROOT=/sys/fs/cgroup/system.slice/ai-orchestrator.service"
Delegate=cpu memory pids
DelegateSubgroup=manager
ExecStart=/usr/bin/python3 -m uvicorn main:app --host 0.0.0.0 --port 5700 --reload --reload-exclude /mnt/orchestrator/tests --timeout-graceful-shutdown 1
Restart=always
RestartSec=3
# Aggregate ceilings for the orchestrator and every child CLI/sandbox process.
# The VM is provisioned with 8 GiB RAM and 4 vCPUs; Chrome runs in its own service.
MemoryHigh=5G
MemoryMax=6G
TasksMax=512
CPUQuota=350%

[Install]
WantedBy=multi-user.target
INNER_EOF

sudo systemctl enable ai-orchestrator.service

# The Gooberverse link (other swarms, over iroh): a prebuilt goober-link from the latest release. It reads messages
# from the internet, so it runs as its own user (#35), locked down: no new privileges, read-only system, writes only its
# own state folder (the swarm's identity key). It reaches the orchestrator only through /run/goober/link.sock, where the
# orchestrator accepts nothing but this user's UID (SO_PEERCRED): a Goober can't pose as the daemon.
if sudo curl -fsSL -o /usr/local/bin/goober-link \
     https://github.com/goober-swarm/goober-swarm/releases/latest/download/goober-link-x86_64; then
  sudo chmod 755 /usr/local/bin/goober-link
else
  echo "    (goober-link not downloaded: the Gooberverse stays off until it's installed)"
fi
sudo useradd --system --no-create-home --home-dir /var/lib/goober-link --shell /usr/sbin/nologin goober-link
# The socket's directory: the orchestrator (aiuser) creates the socket, the daemon's group may enter, nobody else.
echo "d /run/goober 0750 aiuser goober-link -" | sudo tee /etc/tmpfiles.d/goober.conf >/dev/null
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/goober-link.service >/dev/null
[Unit]
Description=Goober Swarm Gooberverse link (iroh)
After=network-online.target ai-orchestrator.service
Wants=network-online.target
ConditionPathExists=/usr/local/bin/goober-link

[Service]
Type=simple
User=goober-link
Group=goober-link
StateDirectory=goober-link
StateDirectoryMode=0700
ExecStart=/usr/local/bin/goober-link daemon --key /var/lib/goober-link/link.key --socket /run/goober/link.sock
Restart=always
RestartSec=5
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
ProtectProc=invisible
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
RestrictNamespaces=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallArchitectures=native

[Install]
WantedBy=multi-user.target
INNER_EOF
sudo systemctl enable goober-link.service

echo "==> [STEP 9/9] Cleanup"
# Packer's shutdown command: removes aiuser's provisioning sudo, checks the identity rules, powers off (#36).
sudo install -o root -g root -m 0700 /tmp/goober-finalize-image /usr/local/sbin/goober-finalize-image
rm -f /tmp/goober-finalize-image
sudo apt-get autoremove -y
sudo apt-get clean
# Leave no caches or logs in the image (#61). Everything the CLIs need is installed; these are download leftovers.
sudo rm -rf /var/lib/apt/lists/* /root/.npm /root/.cache /home/aiuser/.npm /home/aiuser/.cache/pip /home/aiuser/.cache/uv \
  /tmp/* /var/tmp/*
sudo find /usr/share/doc -mindepth 1 -not -name copyright -not -type d -delete 2>/dev/null || true
sudo find /usr/share/man /usr/share/info /usr/share/locale -mindepth 1 -not -name locale.alias -delete 2>/dev/null || true
sudo journalctl --rotate && sudo journalctl --vacuum-time=1s
