## Why every platform question starts with the VM {#why}

The orchestrator and every agent CLI live inside an Ubuntu 24.04 VM that Packer builds on the user's machine
(`packer/ai-vm.pkr.hcl`, `./vm.sh build`). The host-facing surface is deliberately tiny:

| The host must provide | Why |
|---|---|
| bash + coreutils | `vm.sh`, the AppImage launcher (`scripts/appimage/AppRun`), `scripts/provision.sh` |
| QEMU with KVM (`/dev/kvm`) | `vm.sh up` runs `-enable-kvm -cpu host`; without KVM nothing is accelerated |
| Packer, xorriso, python3, curl | `./vm.sh build` assembles the base image (Ubuntu 24.04 + cloud-init) |
| ~25 GB free disk, 20-60 minutes once | the first build; after that runs reuse the base image plus a session overlay |
| a browser | the entire UI is the web app on `127.0.0.1:5700`; the AppImage only opens it in `--app` mode |

Everything else — agent CLIs, headless Chrome, git, the workspace, the swarm itself — belongs to the VM. That is
the right trade: agent `goober_run` calls execute in a disposable sandbox, logins and workspaces survive in an
overlay disk, and the host never runs model CLIs directly. It is also exactly what makes non-Linux hosts hard:
`vm.sh` is a bash script tuned for apt, QEMU/KVM, 9p virtfs and `/dev/kvm`.

> ⚠ This page is the feasibility study behind gap 6 of the handover plan (issue #14), not a promise. Every route
> below names the spike that must pass before anything is announced or shipped. Nothing here changes the Linux
> AppImage. macOS on Apple silicon has graduated, as an [experimental version](install.html#macos) (#274).

## What works today: Linux x86_64 {#linux}

The [AppImage](development.html#appimage) carries the git-tracked scripts (no disk image); on first run it copies
them to `~/.local/share/goober-swarm`, installs host tools, builds the VM in a terminal window and opens the web
app in its own window. Two honest gaps already *on* Linux:

- `./vm.sh deps` is apt-only (`qemu-system-x86 qemu-utils xorriso ...` plus Packer from HashiCorp's apt repo).
  Fedora, Arch or NixOS users must install those by hand; `./vm.sh check` verifies them but cannot install them.
- there is no arm64 AppImage. The image itself builds for arm64 since #274, so an arm64 host can try it from source.

## Route 1: a remote swarm — works today, zero code {#remote}

The app is a web app, so the swarm does not have to live on the machine in front of you. This needs no
hypervisor on the device you are typing on, which is why it is first:

- **[Tailscale](configuration.html#tailscale) is already built in** (VMs from v2.6.0): the VM joins your tailnet,
  and any device you own opens `http://goober-swarm.<tailnet>:5700`. The swarm has no password of its own —
  the tailnet is the boundary, so keep it to your own devices.
- **plain SSH tunnel** for one machine: `ssh -L 5700:127.0.0.1:5700 user@vmhost`, then open
  `http://127.0.0.1:5700` locally. Zero changes; the MCP listener behaves the same (see `mcp.html` for the
  loopback Host/Origin rule).
- **a cloud or office server**: `vm.sh deps` + `vm.sh build` work on any Debian/Ubuntu x86_64 host with KVM.
  Honest caveat: most cloud x86 VMs cannot nest KVM, and QEMU without KVM (TCG emulation) turns the 20-60 minute
  build into many hours — use a bare-metal instance, a machine you control, or the VM-less variant below.
- **the VM-less variant**: `scripts/provision.sh` installs everything the orchestrator needs, so running it on a
  plain Ubuntu host skips QEMU entirely. That trades away the isolation sandbox — agent `goober_run` would execute on
  the host itself — so it is a documented option for people who already trust the machine, never the default.

What is missing is convenience, not capability: the web app always assumes it *is* the swarm. A first-class
"connect to a remote swarm" entry (URL field on the login screen) is the only code this route eventually needs.

## Route 2: Windows through WSL2 {#windows}

WSL2 is a real Ubuntu userland on a Linux kernel, so most of the stack ports for free: bash, apt (`vm.sh deps`),
9p virtfs, the Packer build. Two facts decide this route:

1. **`/dev/kvm` inside WSL2 (nested virtualization)** — recent WSL2 releases can expose it on x64 machines with
   virtualization enabled, but it is not universal. This is the make-or-break spike; without KVM the build falls
   back to TCG emulation and the first-run experience collapses into hours.
2. **localhost forwarding**: WSL2 forwards ports bound in Linux to Windows, so a Windows browser should reach
   `http://127.0.0.1:5700` running inside QEMU inside WSL2. Also part of the same spike.

```bash
# the spike, on a Windows 11 x64 machine:
wsl --install -d Ubuntu-24.04        # then, inside WSL:
./vm.sh deps && ./vm.sh check        # apt works; confirm /dev/kvm is readable
./vm.sh build                        # timed: must stay in the normal 20-60 min range, not TCG-slow
./vm.sh up                           # GOOBER_HEADLESS=1; then open http://127.0.0.1:5700 from Windows
```

If the spike passes, the deliverable is not an AppImage (Windows has no AppImage runtime) but a small zip +
PowerShell script that does what `AppRun` does: unpack scripts to `%LOCALAPPDATA%`, run the same `vm.sh` steps in
a visible terminal, and open the browser. WSLg supplies the GUI pieces zenity needs. If it fails, Windows waits
for Route 4 — say so honestly instead of shipping an emulator-slow experience.

## Route 3: macOS on Apple silicon {#macos}

Available as an experimental version since #274: [install it](install.html#macos). QEMU runs an arm64 build of the VM through
Hypervisor.framework (`-accel hvf`), Homebrew provides the host tools, and `Goober Swarm.app` does what the AppImage does.
How it is built and tested: [development](development.html#macos).

Still open: a first full run on a real Mac, because GitHub's Macs can't nest VMs, and an app notarized by Apple, which
needs a paid developer account and would allow a normal download. Intel Macs are not planned.

## Route 4: native Windows without WSL {#native-windows}

QEMU on Windows can accelerate through WHPX (Hyper-V platform), so the hypervisor is not the blocker. The
blockers are everything around it: no bash toolchain, no 9p virtfs on a Windows host (the hot-reload mount needs
a replacement), and Packer/xorriso plumbing to re-do. This route only starts if Route 2's spike fails *and*
someone actually needs it; until then it stays a paragraph, not a project.

## What we will not promise {#no-promises}

- No installer for a platform whose spike has not passed. Announcing a half-working build costs more trust than
  saying "Windows needs WSL2, here is the one command to check your machine".
- The VM stays the default isolation boundary. The VM-less variant in Route 1 is a documented escape hatch, not
  the product.
- The AppImage remains the Linux x86_64 artifact; other platforms get their own artifact when their route graduates.

## Order of attack {#order}

| Order | Route | First deliverable | Effort | Biggest risk |
|---|---|---|---|---|
| 1 | [Remote swarm](#remote) | a "connect to a remote swarm" doc + login-screen URL field | tiny | none: Tailscale already ships |
| 2 | [Windows / WSL2](#windows) | the spike above, then a zip + `goober-swarm.ps1` | small | `/dev/kvm` missing on some machines |
| 3 | [macOS / Apple silicon](#macos) | out, experimental: the app and the arm64 image | - | `hvf` not yet run on a real Mac |
| 4 | [Native Windows](#native-windows) | only if route 2 fails and demand exists | large | 9p replacement for hot reload |

Route 1 is doc-and-one-widget work and unblocks the most people; the Windows routes are each gated on one named spike.
Nothing here touches the orchestrator's code path, which is why this page is prose in `docs-src/` and not a
promise in a release note.

## Checking for updates {#update-check}

The *Updates* section in ⚙ Settings (#31) compares the running version with the latest GitHub release of this repo.
It is off by default, and switching it on is stored in `~/.config/goober/update_check.json`. It only compares
versions: nothing is downloaded or installed. The running version comes from `GOOBER_VERSION`, a `VERSION` file,
or `git describe --tags`, in that order. If GitHub can't be reached, the panel says *couldn't check*. API:
`GET /api/update`, `POST /api/update/config`, `POST /api/update/check`.
