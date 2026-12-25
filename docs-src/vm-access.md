# The VM: access, recovery and keys

The swarm runs in a QEMU/KVM virtual machine on your computer. Since #36 it has no passwords: you log in with an SSH
key that `vm.sh` makes for you, and neither the orchestrator nor any Goober can become root.

## What a rebuild keeps {#volatile}

The VM has two disks. The **session disk** (`images/session-overlay.qcow2`) sits on the base image and holds the
system; `./vm.sh rebuild` throws it away with the old image. The **data disk** (`images/data.qcow2`, #171) holds the
swarm's state, and a rebuild keeps it:

- `/home/aiuser`: every Goober's sign-in, the web app password, Settings (with the run allow list), the task database
  and the workspace clones, so tasks in progress and unpushed work carry on after a rebuild;
- `/var/lib/goober-link`: the swarm's Gooberverse ID;
- `/var/lib/goober-task`: the sandbox runner's state.

At boot, `goober-persist.service` mounts the data disk and puts those folders in place before the swarm starts. Files the
image ships in the home folder (CLI configs, `~/.local/bin`) are updated when the new image's copy is newer.

| Command | Session disk | Data disk |
|---|---|---|
| `./vm.sh rebuild` | new | kept |
| `./vm.sh backup` | - | copied to `images/state-backups/<time>/` (VM running; holds logins: keep it private) |
| `./vm.sh reset-state` | new | **wiped** (sign in again) |

**A VM from before the data disk** keeps its state on the session disk. Its first `./vm.sh rebuild` backs it up over
SSH first, builds the data disk from that backup, and only then starts the new image, so nothing is lost. The
Gooberverse ID is in that backup only on a `GOOBER_DEV_ADMIN=1` build (it is root-only); otherwise friends see a new
swarm ID once. Pushing work somewhere outside the VM is still the only real backup.

## Signing in to the web app {#web-login}

The first time you open the swarm on the computer it runs on, it asks you to **choose a password**. That's the only
place it can be chosen: a phone on your tailnet, a Goober or a web page in the VM can't. After that the password
works everywhere, and a login lasts 30 days. Settings → Swarm password changes it and signs out everything else.

**Forgot it?** Remove it from inside the VM, then choose a new one on your computer. Every old login ends:

```bash
./vm.sh ssh -t 'cd /mnt/orchestrator && python3 auth_cli.py reset-password'
```

`./vm.sh reset-state` also starts without a password (a rebuild keeps it).

**Token leaked?** Scripts and MCP clients use a bearer token (`auth_cli.py show-token` shows it). If it ended up somewhere
it shouldn't, make a new one. The old token stops working and every browser login ends; your password stays the same:

```bash
./vm.sh ssh -t 'cd /mnt/orchestrator && python3 auth_cli.py rotate-token'
```

## Logging in to the VM {#login}

```bash
./vm.sh ssh                                   # aiuser: the account the orchestrator and Goobers run as
./vm.sh ssh journalctl -u ai-orchestrator -f  # run one command
./vm.sh ssh -L 9222:127.0.0.1:9222            # tunnel to Chrome's DevTools, only while you need it
./vm.sh ssh admin                             # goober-admin, only on GOOBER_DEV_ADMIN=1 builds
```

The first `./vm.sh build` creates the key pair `~/.config/goober/vm_ed25519` (mode 0600, never in the repository) and
bakes its public half into the image. `vm.sh ssh` pins the VM's host key in `~/.config/goober/vm_known_hosts` and forgets
it after each build, because a new image has a new host key.

## Who can do what {#accounts}

| Account | Logs in | sudo | Runs |
|---|---|---|---|
| `aiuser` | SSH key | **no** | the orchestrator, Chrome, every Goober's CLI (commands run as `goober-task`, in the [sandbox](concepts.html#sandbox)) |
| `goober-egress` | no | no | the [proxy](security.html#how) everything goes out through, and its log, from a root-owned copy in `/usr/local/lib/goober/` |
| `goober-admin` | SSH key | yes | nothing; exists only in `GOOBER_DEV_ADMIN=1` builds, for development |
| `root` | no (locked, no SSH) | | |

Every password is locked, SSH takes keys only (no password, keyboard-interactive or root logins), and cloud-init is
turned off after the build so it can't add users later. The build checks all of this in `scripts/finalize-image.sh`
before it saves the image, and refuses to save one that fails.

Without sudo, `aiuser` can't stop or change the proxy or the firewall, install system packages, or read other accounts' files.
It sees the host's `orchestrator/` folder read-only: you change the code on your computer, and the swarm reloads it. The proxy
runs from a copy in the image, so changing `egress.py` takes a rebuild.

### Developing with root {#dev-admin}

The default build, and the one the AppImage makes, has no sudo for anyone: to change the system, change
`scripts/provision.sh` and rebuild. For development, build with a separate admin:

```bash
GOOBER_DEV_ADMIN=1 ./vm.sh rebuild
./vm.sh ssh admin sudo systemctl restart goober-egress
```

`goober-admin` uses the same key. The Goobers run as `aiuser` and cannot use it.

## Recovery {#recovery}

There is no console password, so a broken SSH setup can't be fixed from inside the VM. You don't need one: the disk
belongs to your computer.

1. **Fresh disk (the normal way).** `./vm.sh reset-state` throws away the session disk and boots a new one from the
   base image, which nothing in the VM can change. Your key works again. Anything not pushed is lost.
2. **Lost or deleted key.** Move `~/.config/goober/vm_ed25519*` aside and run `./vm.sh rebuild`: it makes a new key
   and a new image.
3. **Repair in place (keeps the disk).** With the VM stopped, mount the overlay from the host as root, fix the file
   and unmount:
   ```bash
   ./vm.sh down
   sudo modprobe nbd && sudo qemu-nbd -c /dev/nbd0 images/session-overlay.qcow2
   sudo mount /dev/nbd0p1 /mnt && sudoedit /mnt/home/aiuser/.ssh/authorized_keys
   sudo umount /mnt && sudo qemu-nbd -d /dev/nbd0
   ```
   This path has not been exercised yet; options 1 and 2 have.

## Rotating the key {#rotation}

The public key is in the base image, so rotating means a rebuild (and a fresh disk):

```bash
mv ~/.config/goober/vm_ed25519 ~/.config/goober/vm_ed25519.old
mv ~/.config/goober/vm_ed25519.pub ~/.config/goober/vm_ed25519.old.pub
./vm.sh rebuild            # makes a new key; the old one no longer opens the new image
rm ~/.config/goober/vm_ed25519.old*
```

If the key may have leaked, also think about what it could reach: the VM's SSH port is forwarded to `127.0.0.1:2222`
only, so another program or user on your own computer would need the key to use it.

## Updating a VM built before #36 {#migration}

Older images have the password `aiuser` and passwordless sudo. There is nothing to migrate in place: push any work you
want to keep, then `./vm.sh rebuild` (answer `y`, or set `GOOBER_YES=1`). The rebuild makes the key, builds the new
image and starts a fresh session disk; the swarm's state moves to the data disk ([above](#volatile)). `vm.sh rebuild` no longer stacks the old session
disk on the new base image: the old disk's blocks belong to the old image and would corrupt the new one.
