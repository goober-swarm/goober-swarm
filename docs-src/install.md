Goober Swarm runs its agents in a virtual machine (VM) that is built on your own computer the first time you start it.
So the download is small, and the first start takes 20-60 minutes. After that it starts in about a minute.

| | Linux | macOS (experimental) |
|---|---|---|
| Computer | x86_64 with virtualization on (KVM) | Apple silicon, M1 or newer. Not Intel Macs |
| System | Ubuntu, Linux Mint or another Debian-based distro | macOS 13 or newer |
| Memory | 16 GB recommended (the VM uses 8 GB) | 16 GB recommended (the VM uses 8 GB) |
| Free disk | about 25 GB | about 25 GB |
| You get | an AppImage | `Goober Swarm.app` |

## Linux: the AppImage {#linux}

**1. Download** [GooberSwarm-x86_64.AppImage](https://github.com/goober-swarm/goober-swarm/releases/latest/download/GooberSwarm-x86_64.AppImage).

**2. Make it executable and run it.** In a terminal, in the folder you downloaded it to:

```bash
chmod +x GooberSwarm-x86_64.AppImage
./GooberSwarm-x86_64.AppImage
```

Or right-click the file, open *Properties*, allow it to run as a program, and double-click it.

**3. Say yes to the two questions of the first start.** It installs the tools it needs (QEMU, Packer, xorriso; a terminal
asks for your password), then builds the VM. If it says you were added to the `kvm` group, log out and in, and start it again.

**4. The app opens in its own window.** Choose a password, then [sign in to your Goobers](webapp.html#auth).

**Stop:** close the window. The VM shuts down, and your logins and work are kept.

If the file doesn't start at all, try `./GooberSwarm-x86_64.AppImage --appimage-extract-and-run`, which works without FUSE.

## macOS: Apple silicon (experimental) {#macos}

> ⚠ The Mac version is experimental: nobody has done a full run on a real Mac yet, so expect rough edges. The Linux
> version is the tested one. [Tell us how it goes](https://github.com/goober-swarm/goober-swarm/issues/274).

**1. Open Terminal** (press Cmd-Space, type *Terminal*) and paste:

```bash
curl -fsSL https://github.com/goober-swarm/goober-swarm/releases/latest/download/install-macos.sh | bash
```

This puts **Goober Swarm** in your Applications folder and opens it.

**2. Click *Install*.** A Terminal window installs QEMU, Packer and xorriso with [Homebrew](https://brew.sh). If you
don't have Homebrew, its own installer runs first and asks for your password.

**3. Click *Build*.** This builds the VM. Keep the Mac plugged in, with the lid open.

**4. The app opens in its own window** if you have Chrome, Chromium, Brave or Edge, and otherwise in your normal
browser. Choose a password, then [sign in to your Goobers](webapp.html#auth).

**Stop:** quit the window with Cmd-Q (closing it with the red button leaves the VM running). In your normal browser,
click *Stop the VM* in the dialog instead. Your logins and work are kept.

**Start again:** open Goober Swarm from Applications or Spotlight.

Why a Terminal command and not a download button? macOS blocks downloaded apps that Apple hasn't notarized, and this one
isn't yet. The [install script](https://github.com/goober-swarm/goober-swarm/blob/main/scripts/macos/install.sh) is short
and doesn't use `sudo`.

## From source {#source}

Works on both systems:

```bash
git clone https://github.com/goober-swarm/goober-swarm
cd goober-swarm
./vm.sh deps     # host tools (Linux: apt and KVM access, asks for sudo; macOS: Homebrew)
./vm.sh build    # the VM image with every CLI (takes a while)
./vm.sh up       # start the VM
```

Open **http://127.0.0.1:5700**. `./vm.sh down` stops the VM. See [all commands](index.html#vm-commands).

## Update {#update}

Quit Goober Swarm first. On Linux, download the new AppImage and run it. On a Mac, run the install command again.
That updates the app. To also get the newest agent CLIs, rebuild the VM; your logins, settings and work are kept:

```bash
cd ~/.local/share/goober-swarm && ./vm.sh rebuild
```

## Remove {#remove}

Everything, including the VM with your logins and work, is in one folder. Stop the swarm, then delete:

- `~/.local/share/goober-swarm` (the VM and your work) and `~/.config/goober` (the VM's SSH key)
- the AppImage file, or `Goober Swarm` in Applications

## If something goes wrong {#trouble}

| Problem | Try |
|---|---|
| The build stopped | Start Goober Swarm again; it continues with a fresh build. The log is `~/.local/share/goober-swarm/images/build.log` |
| Linux: no access to `/dev/kvm` | Turn on virtualization (VT-x or AMD-V) in the BIOS, then log out and in |
| macOS: the VM did not start | Read `~/.local/share/goober-swarm/images/vm.log` |
| The page never appears | Check that nothing else uses port 5700, then stop and start again |
| The VM is still running and you want it off | `cd ~/.local/share/goober-swarm && ./vm.sh down` |
