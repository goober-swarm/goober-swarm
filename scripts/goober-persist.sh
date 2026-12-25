#!/usr/bin/env bash
# The swarm's persistent state (#171), run as root at boot by goober-persist.service, before the swarm's services.
#
# The VM has two disks: the session disk (an overlay on the base image, thrown away by `./vm.sh rebuild`) and the data
# disk (images/data.qcow2, which a rebuild keeps). This mounts the data disk and bind-mounts the folders that hold the
# swarm's state from it, so logins, Settings, the app password, tasks, workspace clones and the Gooberverse identity
# survive a new image:
#   /home/aiuser          every Goober's sign-in, ~/.config/goober (password, Settings, allow list), the workspace + task DB
#   /var/lib/goober-link  the swarm's Gooberverse key
#   /var/lib/goober-task  the sandbox runner's state
#   /var/lib/goober-egress  the allowed sites and the connection log (#348)
# Files the image ships in those folders (CLI configs, ~/.local/bin) are copied over when the image's copy is newer,
# so a rebuild still updates them; anything the image doesn't ship (logins, state) is left alone.
# No data disk (a VM started by an older vm.sh): nothing changes and the state stays on the session disk.
set -euo pipefail

DEV="${GOOBER_DATA_DEV:-/dev/disk/by-id/virtio-goober-data}"
MNT="${GOOBER_DATA_MNT:-/var/lib/goober-data}"

for _ in $(seq 1 50); do [[ -e "$DEV" ]] && break; sleep 0.2; done
if [[ ! -e "$DEV" ]]; then
  echo "[persist] no data disk: state stays on the session disk, which a rebuild wipes"
  exit 0
fi

# Format only a disk that is blank (its first MiB all zero): never one that merely failed to probe.
if [[ -z "$(blkid -p -o value -s TYPE "$DEV" 2>/dev/null || true)" ]]; then
  if cmp -s -n 1048576 "$DEV" /dev/zero; then
    echo "[persist] blank data disk: formatting"
    mkfs.ext4 -q -L goober-data -m 0 "$DEV"
  else
    echo "[persist] the data disk has no file system but is not blank: refusing to format it" >&2
    exit 1
  fi
fi

mkdir -p "$MNT"
if ! mountpoint -q "$MNT"; then
  rc=0; e2fsck -p "$DEV" || rc=$?
  (( rc < 4 )) || { echo "[persist] e2fsck could not repair the data disk (exit $rc)" >&2; exit 1; }
  mount -o noatime,discard "$DEV" "$MNT"
fi
chown root:root "$MNT"; chmod 0711 "$MNT"   # each owner reaches only its own folder

keep() {  # usage: keep <folder> <name on the data disk> <owner>
  local src="$1" dest="$MNT/$2" owner="$3" first=0
  mountpoint -q "$src" && return 0
  mkdir -p "$src"
  [[ -d "$dest" ]] || { mkdir -p "$dest"; first=1; }
  chown root:root "$(dirname "$dest")"; chmod 0711 "$(dirname "$dest")"
  # A backup restored on the host, or a user id that changed between images: give the folder back to its owner.
  # (chown -R does not follow symlinks.)
  if [[ "$(stat -c %U:%G "$dest")" != "$owner" ]]; then
    chown -R "$owner" "$dest"
  fi
  # Copy as the folder's owner, never as root: a symlink a Goober left in its home must not let root write elsewhere.
  # Image files newer than the saved copy (a rebuild) win; everything else (logins, state) stays.
  if [[ -n "$(ls -A "$src" 2>/dev/null)" ]]; then
    runuser -u "${owner%%:*}" -- cp -a -u "$src/." "$dest/" \
      || echo "[persist] $src: some image files could not be copied to the data disk" >&2
  fi
  mount --bind "$dest" "$src"
  if (( first )); then echo "[persist] $src: first boot with a data disk, started from the image's copy"
  else echo "[persist] $src kept on the data disk"; fi
}

keep /home/aiuser home/aiuser aiuser:aiuser
id goober-link >/dev/null 2>&1 && keep /var/lib/goober-link goober-link goober-link:goober-link
id goober-task >/dev/null 2>&1 && keep /var/lib/goober-task goober-task goober-task:goober-task
id goober-egress >/dev/null 2>&1 && keep /var/lib/goober-egress goober-egress goober-egress:goober-egress
exit 0
