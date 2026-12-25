#!/usr/bin/env bash
# The CLI layer of the VM image (packer/ai-vm.pkr.hcl), run on top of the OS layer that scripts/provision-os.sh built:
# agent CLIs, the swarm's services and its root-owned files, then cleanup. The OS layer already set the dpkg no-docs
# rules, purged snapd and installed the apt packages, Node.js, Chrome and uv.
set -euxo pipefail
source /tmp/pins/install.sh   # versions and checksums: scripts/pins (#353)

export DEBIAN_FRONTEND=noninteractive

echo "==> [STEP 1/7] Installing Shared Puppeteer, Egress Proxy, Task Runner & Chrome Service"

# Persistent state (#171): the data disk (images/data.qcow2, kept by `./vm.sh rebuild`) holds /home/aiuser,
# /var/lib/goober-link, /var/lib/goober-task and /var/lib/goober-egress. goober-persist mounts it before anything uses those folders, and the
# swarm's services require it: if a data disk is there but can't be mounted, they don't start on an empty home.
sudo install -o root -g root -m 0755 /tmp/goober-persist.sh /usr/local/sbin/goober-persist
rm -f /tmp/goober-persist.sh
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/goober-persist.service >/dev/null
[Unit]
Description=Goober Swarm persistent state (data disk)
DefaultDependencies=no
After=local-fs.target
Before=systemd-user-sessions.service ssh.service ssh.socket ai-orchestrator.service chrome-headless.service goober-link.service goober-task.service goober-egress.service
Wants=local-fs.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/goober-persist

[Install]
WantedBy=multi-user.target
INNER_EOF
sudo systemctl enable goober-persist.service
# Every npm program in the VM, from one lock file with the checksum of each package they pull in. Root owns them, so they
# can't be changed by the Goobers or update themselves.
sudo install -d -o root -g root -m 0755 /opt/goober-npm
sudo install -o root -g root -m 0644 "$PINS/package.json" "$PINS/package-lock.json" /opt/goober-npm/
(cd /opt/goober-npm && sudo npm ci --no-audit --no-fund)
sudo chmod -R a+rX /opt/goober-npm
for bin in claude copilot kilo codex amp grok opencode venice chrome-devtools-mcp; do
  sudo ln -sfn "/opt/goober-npm/node_modules/.bin/$bin" "/usr/local/bin/$bin"
done
sudo ln -sfn /opt/goober-npm/node_modules/puppeteer-core /usr/lib/node_modules/puppeteer-core   # where browser.py and shared-browser look

# Egress boundary (#34, #347): everything Goobers do on the network goes through this proxy (orchestrator/egress.py), which
# allows only listed sites, refuses private and other non-public addresses, dials the address it checked, and writes a
# log of every connection (#348) that aiuser can't change. The firewall below refuses every other way out.
# If it is not running, nothing gets out (fail closed).
# It runs as its own user from a root-owned copy in the image (#36), so neither the Goobers (aiuser) nor anything that
# can write the 9p-mounted source tree can change or stop it. Changing the proxy needs a rebuild.
sudo useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin goober-egress
sudo install -d -o root -g root -m 0755 /usr/local/lib/goober
sudo install -o root -g root -m 0644 /tmp/egress.py /usr/local/lib/goober/egress.py
rm -f /tmp/egress.py
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/goober-egress.service >/dev/null
[Unit]
Description=Goober egress proxy
Requires=goober-persist.service goober-firewall.service
After=goober-persist.service goober-firewall.service network-online.target
Wants=network-online.target

[Service]
Type=simple
User=goober-egress
Group=goober-egress
ExecStart=/usr/bin/python3 -I /usr/local/lib/goober/egress.py
StateDirectory=goober-egress
StateDirectoryMode=0700
ReadWritePaths=/run/goober-egress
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
echo "d /run/goober-egress 0750 goober-egress aiuser -" | sudo tee /etc/tmpfiles.d/goober-egress.conf >/dev/null
sudo systemctl enable goober-egress.service

# The firewall (#347): see scripts/goober-firewall.sh. The swarm's services require it, so they don't run without it. It is
# not loaded while the image is built (the build itself downloads as aiuser).
sudo install -o root -g root -m 0755 /tmp/goober-firewall.sh /usr/local/sbin/goober-firewall
rm -f /tmp/goober-firewall.sh
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/goober-firewall.service >/dev/null
[Unit]
Description=Goober firewall: work leaves the VM only through the egress proxy
DefaultDependencies=no
After=local-fs.target systemd-modules-load.service
Before=network-pre.target shutdown.target
Wants=network-pre.target
Conflicts=shutdown.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/goober-firewall

[Install]
WantedBy=multi-user.target
INNER_EOF
sudo systemctl enable goober-firewall.service
# Two root services would connect or look names up for whoever asks them. aiuser can't ask them (#347):
# Tailscale, whose control socket could dial any address, answers only the four words the web app needs...
sudo mkdir -p /etc/systemd/system/tailscaled.service.d /etc/systemd/system/systemd-resolved.service.d
printf '[Service]\nRuntimeDirectoryMode=0700\n' | sudo tee /etc/systemd/system/tailscaled.service.d/goober.conf >/dev/null
cat << 'INNER_EOF' | sudo tee /usr/local/sbin/goober-tailscale >/dev/null
#!/bin/bash
# One request on stdin (a word), its output and then its exit code on stdout. Started by goober-tailscale.socket.
read -r -t 10 word || exit 0
case "$word" in
  status) tailscale status --json 2>&1 ;;
  up)     tailscale up --hostname=goober-swarm --accept-dns=false 2>&1 ;;
  down)   tailscale down 2>&1 ;;
  logout) tailscale logout 2>&1 ;;
  *)      echo "unknown request"; false ;;
esac
code=$?
printf '\n%s\n' "$code"
INNER_EOF
sudo chmod 0755 /usr/local/sbin/goober-tailscale
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/goober-tailscale.socket >/dev/null
[Unit]
Description=Tailscale on and off for the web app

[Socket]
ListenStream=/run/goober-tailscale.sock
SocketUser=aiuser
SocketMode=0600
Accept=yes
MaxConnections=16

[Install]
WantedBy=sockets.target
INNER_EOF
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/goober-tailscale@.service >/dev/null
[Unit]
Description=One Tailscale request from the web app

[Service]
ExecStart=/usr/local/sbin/goober-tailscale
StandardInput=socket
StandardOutput=socket
StandardError=journal
RuntimeMaxSec=1800
INNER_EOF
sudo systemctl enable goober-tailscale.socket
# ...and the system's name service answers aiuser only through DNS, which the firewall turns to the proxy.
printf '[Service]\nExecStartPost=+/bin/sh -c "chmod 0600 /run/systemd/resolve/io.systemd.Resolve || true"\n' |
  sudo tee /etc/systemd/system/systemd-resolved.service.d/goober.conf >/dev/null
cat << 'INNER_EOF' | sudo tee /etc/dbus-1/system.d/goober-resolve.conf >/dev/null
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-BUS Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><policy user="aiuser"><deny send_destination="org.freedesktop.resolve1"/></policy></busconfig>
INNER_EOF

# @WEB's own search engine (#97): a private SearXNG on 127.0.0.1:8888, its own user, from root-owned files.
sudo bash /tmp/install-searxng.sh
rm -f /tmp/install-searxng.sh

# Sandboxed commands (#33, the default since #349): a Goober's @RUN/@SERVE and the commit gates' tests run as goober-task
# (no login, no home, no groups, no sudo) in bubblewrap, on a private copy of the repo, from root-owned files in the image.
# Only aiuser may talk to it (the socket's folder is goober-task:aiuser 0750, and the runner checks SO_PEERCRED). Its own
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
Requires=goober-persist.service goober-firewall.service
After=goober-persist.service goober-firewall.service goober-egress.service
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=goober-task
Group=goober-task
ExecStart=/usr/bin/python3 -I /usr/local/lib/goober/task_runner.py --socket /run/goober-task/runner.sock --client aiuser
Environment="GOOBER_TASK_STATE=/var/lib/goober-task"
# ProtectSystem=strict makes /run read-only too: the runner's socket folder (made by tmpfiles, goober-task:aiuser 0750)
# must stay writable, or the runner can't listen and restarts forever.
ReadWritePaths=/run/goober-task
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
Requires=goober-persist.service goober-firewall.service
After=goober-persist.service goober-firewall.service
After=network.target goober-egress.service
Wants=goober-egress.service

[Service]
Type=simple
User=aiuser
Environment="HOME=/home/aiuser"
# Nothing the browser saw stays (#350). goober_fetch and goober_shot leave nothing here; other tools use this profile.
ExecStartPre=/bin/rm -rf /home/aiuser/.chrome-shared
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
  --disk-cache-size=1 \
  --media-cache-size=1 \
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



echo "==> [STEP 2/7] Installing the Orchestrator's Python Dependencies"
# Orchestrator runtime. mcp>=2.3 is required (MCPServer API); uvicorn[standard] brings websockets for the terminals.
sudo pip3 install --break-system-packages --ignore-installed --only-binary :all: --require-hashes -r "$PINS/orchestrator.txt"
python3 -c "import fastapi, uvicorn, websockets, pydantic; from mcp.server.mcpserver import MCPServer" \
  || { echo "[!] Orchestrator Python dependencies are broken"; exit 1; }

echo "==> [STEP 3/7] Installing Free AI CLIs Globally"
# The npm ones came with step 1 (scripts/pins/package.json).
# opencode-ai provides the `opencode` launcher; @xai-official/grok is xAI's Grok Build (published by xai-security).
# Paid-only (optional, unused until signed in): @anthropic-ai/claude-code, @sourcegraph/amp, veniceai-cli
# Mistral Vibe (Python): its own world-readable environment, so aiuser can run it
sudo uv venv --python /usr/bin/python3 /opt/goober-vibe
sudo uv pip install --python /opt/goober-vibe/bin/python --only-binary :all: --require-hashes -r "$PINS/vibe.txt"
sudo chmod -R a+rX /opt/goober-vibe
sudo ln -sfn /opt/goober-vibe/bin/vibe /usr/local/bin/vibe
# Three that come as one program each. If a publisher takes a version away the image is built without it; one with a
# wrong checksum stops the build.
dl=$(mktemp -d)
# Atlassian CLI (Rovo Dev lives under `acli rovodev`)
if pinned_file acli "$dl/acli.deb"; then
  dpkg-deb -x "$dl/acli.deb" "$dl/acli" && sudo install -o root -g root -m 0755 "$dl/acli/usr/bin/acli" /usr/local/bin/acli
fi
# Antigravity CLI (agy), Google's successor to the deprecated Gemini CLI. It keeps its state in ~/.gemini/.
if pinned_file agy "$dl/agy.tgz"; then
  tar -xzf "$dl/agy.tgz" -C "$dl" antigravity && sudo install -o root -g root -m 0755 "$dl/antigravity" /usr/local/bin/agy
fi
# Kiro CLI (ex Amazon Q Developer)
if pinned_file kiro-cli "$dl/kiro.zip"; then
  unzip -q "$dl/kiro.zip" -d "$dl" && sudo install -o root -g root -m 0755 "$dl/kirocli/bin/kiro-cli" /usr/local/bin/kiro-cli
fi
rm -rf "$dl"
for bin in codex opencode copilot kilo grok vibe acli claude amp venice agy kiro-cli; do
  command -v "$bin" >/dev/null || echo "[!] MISSING CLI: $bin"
done

echo "==> [STEP 4/7] Preparing Workspace & Mounting Host Orchestrator via VirtFS 9p"
mkdir -p /home/aiuser/workspace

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

# Kiro CLI has no switch in its environment for this (orchestrator/agents.py: NO_UPDATES has the others)
sudo -u aiuser -H kiro-cli settings app.disableAutoupdates true || echo "[!] kiro-cli setting failed"

# agy (DERP) manages its own MCP config (~/.gemini/config/mcp_config.json)
sudo -u aiuser -H agy mcp add chrome -- chrome-devtools-mcp --browserUrl http://127.0.0.1:9222 \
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

echo "==> [STEP 5/7] Creating Systemd Service for In-VM Orchestrator"
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/ai-orchestrator.service >/dev/null
[Unit]
Description=Goober Multi-AI Swarm Orchestrator
Requires=goober-persist.service goober-firewall.service
After=goober-persist.service goober-firewall.service goober-egress.service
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
Environment="HTTP_PROXY=http://127.0.0.1:5767" "HTTPS_PROXY=http://127.0.0.1:5767"
Environment="http_proxy=http://127.0.0.1:5767" "https_proxy=http://127.0.0.1:5767"
Environment="NO_PROXY=localhost,127.0.0.1,::1" "no_proxy=localhost,127.0.0.1,::1" "NODE_USE_ENV_PROXY=1"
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

echo "==> [STEP 6/7] Installing the Gooberverse Link"
# The Gooberverse link (other swarms, over iroh): a prebuilt goober-link from the latest release. It reads messages
# from the internet, so it runs as its own user (#35), locked down: no new privileges, read-only system, writes only its
# own state folder (the swarm's identity key). It reaches the orchestrator only through /run/goober/link.sock, where the
# orchestrator accepts nothing but this user's UID (SO_PEERCRED): a Goober can't pose as the daemon.
# It has to match SHA256SUMS, which the release workflow writes next to it (#353); if it doesn't, the build stops.
LINK_URL="https://github.com/goober-swarm/goober-swarm/releases/latest/download"
if curl -fsSL --retry 3 -o /tmp/SHA256SUMS "$LINK_URL/SHA256SUMS" && curl -fsSL --retry 3 -o /tmp/goober-link "$LINK_URL/goober-link-$(uname -m)"; then
  matches /tmp/goober-link sha256 "$(awk -v f="goober-link-$(uname -m)" '$2 == f {print $1}' /tmp/SHA256SUMS)"
  sudo install -o root -g root -m 0755 /tmp/goober-link /usr/local/bin/goober-link
else
  echo "    (goober-link not downloaded: the Gooberverse stays off until it's installed)"
fi
rm -f /tmp/SHA256SUMS /tmp/goober-link
sudo useradd --system --no-create-home --home-dir /var/lib/goober-link --shell /usr/sbin/nologin goober-link
# The socket's directory: the orchestrator (aiuser) creates the socket, the daemon's group may enter, nobody else.
echo "d /run/goober 0750 aiuser goober-link -" | sudo tee /etc/tmpfiles.d/goober.conf >/dev/null
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/goober-link.service >/dev/null
[Unit]
Description=Goober Swarm Gooberverse link (iroh)
Requires=goober-persist.service
After=goober-persist.service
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

echo "==> [STEP 7/7] Cleanup"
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
