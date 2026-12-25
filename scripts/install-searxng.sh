#!/usr/bin/env bash
# The swarm's own web search (#97): a private SearXNG inside the VM, on 127.0.0.1:8888 only, which @WEB asks first
# (orchestrator/websearch.py). SearXNG sends each query to several engines (Google, DuckDuckGo, Brave, Wikipedia...)
# and keeps what answers, so one engine's bot check no longer leaves the swarm without search.
#
# Runs as root. scripts/provision.sh runs it while building the image; on a running VM built with GOOBER_DEV_ADMIN=1,
# `./vm.sh searxng` runs it over SSH (no rebuild). Other VMs get it with `./vm.sh rebuild`. Safe to run again: it reinstalls only when the pin changes
# and keeps the settings file (and its secret): delete /etc/goober-searxng/settings.yml to get a new default one.
#
# Set up like SearXNG's own container image (container/Dockerfile): a venv, served by granian, settings from
# SEARXNG_SETTINGS_PATH. It runs as its own user, with no home, read-only system, and no way to reach the orchestrator's
# files; the limiter is off because the only client is the orchestrator on loopback.
set -euo pipefail

SEARXNG_REV="8394d4f5bd83c6ef9487d03c2eace3f5b71047f7"   # searxng/searxng master, 2026-12-16
GRANIAN_VERSION="2.8.10"                                  # what that revision's requirements-server.txt pins (with [pname])
PREFIX=/opt/goober-searxng
CONF_DIR=/etc/goober-searxng
PORT=8888

[[ $EUID -eq 0 ]] || { echo "[!] run as root (sudo)"; exit 1; }
export DEBIAN_FRONTEND=noninteractive
command -v python3 >/dev/null && python3 -c "import venv, ensurepip" 2>/dev/null \
  || { apt-get update && apt-get install -y --no-install-recommends python3-venv; }

id goober-search >/dev/null 2>&1 || \
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin goober-search

VENV="$PREFIX/$SEARXNG_REV"   # one venv per pin, so a failed install never breaks the one in use
if [[ ! -f "$VENV/.complete" ]]; then
  echo "==> Installing SearXNG ${SEARXNG_REV:0:7}"
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  git -c init.defaultBranch=main init -q "$tmp/src"
  git -C "$tmp/src" fetch -q --depth 1 https://github.com/searxng/searxng.git "$SEARXNG_REV"
  git -C "$tmp/src" -c advice.detachedHead=false checkout -q FETCH_HEAD
  rm -rf "$VENV" && install -d -m 0755 "$PREFIX" && python3 -m venv "$VENV"
  pip=("$VENV/bin/pip" install --no-cache-dir --disable-pip-version-check -q)
  "${pip[@]}" --only-binary :all: --require-hashes -r "${PINS:-/tmp/pins}/searxng.txt"   # made by pins/update.py (#353)
  # The same steps as SearXNG's own install script (utils/searxng.sh), but not editable: the source goes away.
  "${pip[@]}" --use-pep517 --no-build-isolation --no-deps "$tmp/src"
  "$VENV/bin/python" -c "import searx, granian"
  chown -R root:root "$VENV" && chmod -R go-w "$VENV"
  touch "$VENV/.complete"
fi
ln -sfn "$VENV" "$PREFIX/current"
find "$PREFIX" -mindepth 1 -maxdepth 1 -type d ! -name "$SEARXNG_REV" -exec rm -rf {} +   # older pins

install -d -o root -g goober-search -m 0750 "$CONF_DIR"
if [[ ! -f "$CONF_DIR/settings.yml" ]]; then
  secret=$(python3 -c "import secrets; print(secrets.token_hex(32))")
  cat > "$CONF_DIR/settings.yml" << EOF
# The swarm's private SearXNG (scripts/install-searxng.sh). Only the orchestrator, on loopback, uses it.
# Everything not set here comes from SearXNG's defaults: https://docs.searxng.org/admin/settings/
use_default_settings: true
general:
  instance_name: "goober-search"
  enable_metrics: false
search:
  safe_search: 2   # the default; the orchestrator says what the person chose with every search (#350)
  formats: [html, json]     # @WEB reads JSON
server:
  bind_address: "127.0.0.1"
  port: $PORT
  secret_key: "$secret"
  limiter: false            # no public clients to limit; it needs Valkey otherwise
  public_instance: false
  image_proxy: false
valkey:
  url: false
outgoing:
  request_timeout: 4.0
  max_request_timeout: 8.0
# SearXNG's own defaults for "general" are only DuckDuckGo and Google CSE: from the VM, DuckDuckGo answers with a
# CAPTCHA and Google CSE often times out, so @WEB found nothing. These answered from the VM on 2026-12-18.
engines:
  - name: brave
    disabled: false
  - name: bing
    disabled: false
  - name: yandex
    disabled: false
EOF
  chown root:goober-search "$CONF_DIR/settings.yml" && chmod 0640 "$CONF_DIR/settings.yml"
fi

cat > /etc/systemd/system/goober-searxng.service << EOF
[Unit]
Description=Goober web search (SearXNG on 127.0.0.1:$PORT)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=goober-search
Group=goober-search
Environment="SEARXNG_SETTINGS_PATH=$CONF_DIR/settings.yml"
Environment="GRANIAN_PROCESS_NAME=searxng" "GRANIAN_INTERFACE=wsgi" "GRANIAN_HOST=127.0.0.1" "GRANIAN_PORT=$PORT"
Environment="GRANIAN_WEBSOCKETS=false" "GRANIAN_BLOCKING_THREADS=4" "GRANIAN_WORKERS_KILL_TIMEOUT=30s"
ExecStart=$PREFIX/current/bin/granian searx.webapp:app
Restart=always
RestartSec=3
MemoryMax=600M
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
InaccessiblePaths=-/mnt -/run/goober -/run/goober-task
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
RestrictNamespaces=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service

[Install]
WantedBy=multi-user.target
EOF

if [[ -d /run/systemd/system ]]; then
  systemctl daemon-reload
  systemctl enable goober-searxng.service
  systemctl restart goober-searxng.service   # and check it answers, in the image build too
  for _ in $(seq 1 60); do
    if curl -fsS -o /dev/null "http://127.0.0.1:$PORT/healthz"; then echo "[+] SearXNG answers on 127.0.0.1:$PORT"; exit 0; fi
    sleep 1
  done
  journalctl -u goober-searxng --no-pager -n 30 || true
  echo "[!] SearXNG did not answer on 127.0.0.1:$PORT"; exit 1
fi
echo "[+] SearXNG installed (goober-searxng.service)"
