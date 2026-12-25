#!/usr/bin/env bash
# Last step of the image build (#36), run by Packer as its shutdown command: `sudo /usr/local/sbin/goober-finalize-image`.
# Removes the provisioning sudo rule from aiuser, stops cloud-init from changing users on later boots, checks the
# result and powers off. Any failed check exits before poweroff: Packer then times out and saves no image.
set -euo pipefail

fail() { echo "[finalize] FAILED: $*" >&2; exit 1; }

# aiuser runs the orchestrator and every Goober: no sudo, no admin groups, no password.
rm -f /etc/sudoers.d/90-cloud-init-users
for group in sudo adm lxd; do gpasswd -d aiuser "$group" >/dev/null 2>&1 || true; done
passwd -l aiuser >/dev/null

# GOOBER_DEV_ADMIN=1 builds only: goober-admin keeps sudo, through its own rule.
if getent passwd goober-admin >/dev/null; then
  install -m 0440 -o root -g root /dev/stdin /etc/sudoers.d/50-goober-admin <<<"goober-admin ALL=(ALL) NOPASSWD:ALL"
  passwd -l goober-admin >/dev/null
fi
visudo -c >/dev/null || fail "sudoers does not parse"

# cloud-init already did its one job (users, keys, network). It must not re-run user setup on a later boot.
touch /etc/cloud/cloud-init.disabled

# --- checks: refuse to save an image that breaks the identity rules ---
[[ -z "$(getent passwd ubuntu)" ]] || fail "the ubuntu user exists"
[[ "$(id -Gn aiuser)" == "aiuser" ]] || fail "aiuser has supplementary groups: $(id -Gn aiuser)"
sudo -l -U aiuser 2>/dev/null | grep -q "may run the following" && fail "aiuser still has a sudo rule"
grep -rqs "aiuser" /etc/sudoers /etc/sudoers.d && fail "a sudoers file still names aiuser"
if ! getent passwd goober-admin >/dev/null; then  # the distributed image: nobody may have a sudo rule
  grep -rqsE '^[^#].*ALL' /etc/sudoers.d && fail "a sudo rule exists in /etc/sudoers.d without a dev admin"
fi
for user in $(getent passwd | awk -F: '$3 == 0 || $3 >= 1000 && $3 < 60000 {print $1}'); do
  status="$(passwd -S "$user" | awk '{print $2}')"
  [[ "$status" == "L" ]] || fail "$user has a password or an empty one ($status)"
done
# sshd -T needs its privilege-separation directory, which only exists while ssh.service runs (it is socket-activated).
install -d -m 0755 /run/sshd
sshd_config="$(sshd -T 2>&1)" || fail "sshd -T could not read the SSH configuration: $sshd_config"
grep -qx "passwordauthentication no" <<<"$sshd_config" || fail "SSH password login is on"
grep -qx "kbdinteractiveauthentication no" <<<"$sshd_config" || fail "SSH keyboard-interactive login is on"
grep -qx "permitrootlogin no" <<<"$sshd_config" || fail "SSH root login is on"
[[ -s /home/aiuser/.ssh/authorized_keys ]] || fail "aiuser has no SSH key: nobody could log in"
[[ "$(stat -c %U /usr/local/lib/goober/egress.py)" == "root" ]] || fail "egress.py is not root-owned"
[[ "$(systemctl show -p User --value goober-egress.service)" == "goober-egress" ]] || fail "goober-egress does not run as goober-egress"
[[ "$(stat -c %U:%a /usr/local/sbin/goober-firewall)" == "root:755" ]] || fail "goober-firewall is not root's"
systemctl is-enabled --quiet goober-firewall.service || fail "the firewall does not start at boot"
for s in goober-egress goober-task chrome-headless ai-orchestrator; do
  systemctl show -p Requires --value "$s.service" | grep -qw goober-firewall.service || fail "$s starts without the firewall"
done
grep -qx "d /run/goober-egress 0750 goober-egress aiuser -" /etc/tmpfiles.d/goober-egress.conf || fail "/run/goober-egress is not goober-egress:aiuser 0750"
[[ "$(systemctl show -p User --value goober-link.service)" == "goober-link" ]] || fail "goober-link does not run as goober-link"
[[ "$(stat -c %U /usr/local/lib/goober/task_runner.py)" == "root" ]] || fail "task_runner.py is not root-owned"
[[ "$(systemctl show -p User --value goober-task.service)" == "goober-task" ]] || fail "goober-task.service does not run as goober-task"
[[ "$(id -G goober-task | wc -w)" -eq 1 ]] || fail "goober-task is in extra groups"
grep -qx "d /run/goober-task 0750 goober-task aiuser -" /etc/tmpfiles.d/goober-task.conf || fail "/run/goober-task is not goober-task:aiuser 0750"
grep -qx "d /run/goober 0750 aiuser goober-link -" /etc/tmpfiles.d/goober.conf || fail "/run/goober is not aiuser:goober-link 0750"

echo "[finalize] identity checks passed; powering off"
rm -f /usr/local/sbin/goober-finalize-image
# Hand freed blocks back to the qcow2 so the saved image holds only live data (#61).
sync; fstrim -av || true
shutdown -P now
