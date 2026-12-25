#!/usr/bin/env bash
# The VM's firewall (#347), run as root at boot by goober-firewall.service, before the network and the swarm start.
#
# The users that run Goober work reach nothing but this machine. Their way out is the egress proxy (orchestrator/egress.py),
# which decides per site and writes the log. If the proxy is down, nothing gets out; if this can't be loaded, the swarm
# doesn't start. Who may do what:
#   aiuser         the orchestrator, the AI CLIs, git, Chrome: loopback only. Web connections and DNS questions from programs
#                  that ignore HTTPS_PROXY are turned to the proxy's own ports; anything else is refused.
#   goober-task    the command sandbox's service: the proxy's sandbox port and nothing else
#   goober-egress  the proxy, and goober-search (SearXNG): public addresses, never private ones
#   goober-link    the Gooberverse: any address (it finds friends directly, also at home), but not this computer's host
#   root           Tailscale, updates and the system's own services: not limited
# Every other user is refused. What the kernel sends for itself (no user: neighbour discovery, resets) passes. Answers to connections that came in (the web app's port) always pass.
set -euo pipefail

system=(root)
for u in systemd-resolve systemd-network systemd-timesync _apt; do id "$u" >/dev/null 2>&1 && system+=("$u"); done
system+=(${GOOBER_FIREWALL_ALLOW:-})   # only root can set it, in the service: more users without limits (our CI's own user)
public=(goober-egress); search=""
if id goober-search >/dev/null 2>&1; then   # its installer can be skipped
  public+=(goober-search); search="meta skuid goober-search tcp dport != { 80, 443 } reject"
fi
join() { local IFS=,; echo "$*"; }

nft -f - <<EOF
table inet goober
delete table inet goober
table inet goober {
  set private4 {
    type ipv4_addr; flags interval
    elements = { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 169.254.0.0/16, 172.16.0.0/12, 192.0.0.0/24, 192.168.0.0/16, 198.18.0.0/15, 224.0.0.0/3 }
  }
  set private6 {
    type ipv6_addr; flags interval
    elements = { ::/3, fc00::/7, fe80::/10, fec0::/10, ff00::/8 }
  }
  chain turn {
    type nat hook output priority dstnat; policy accept;
    meta skuid aiuser udp dport 53 redirect to :5765
    fib daddr type local return
    meta skuid aiuser meta nfproto ipv4 tcp dport { 80, 443 } redirect to :5766
  }
  chain out {
    type filter hook output priority filter; policy accept;
    ct direction reply accept
    ip daddr 127.0.0.0/8 tcp dport 5768 meta skuid != { root, goober-task } reject
    meta skuid goober-task ip daddr 127.0.0.1 tcp dport 5768 accept
    meta skuid goober-task reject
    meta skuid aiuser tcp dport 53 reject
    fib daddr type local accept
    meta skuid { $(join "${system[@]}") } accept
    meta skuid goober-link ip daddr 10.0.2.0/24 reject
    meta skuid goober-link accept
    meta skuid { $(join "${public[@]}") } ip daddr @private4 reject
    meta skuid { $(join "${public[@]}") } ip6 daddr @private6 reject
    $search
    meta skuid { $(join "${public[@]}") } accept
    meta skuid 0-4294967294 counter reject
  }
}
EOF
echo "[firewall] loaded: Goober work leaves this machine only through the egress proxy"
