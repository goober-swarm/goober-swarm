**Linux** (Ubuntu, Linux Mint and other Debian-based distros on x86_64, with KVM): download `GooberSwarm-x86_64.AppImage`, then

```bash
chmod +x GooberSwarm-x86_64.AppImage
./GooberSwarm-x86_64.AppImage
```

**macOS on Apple silicon** (M1 or newer, **experimental**: not yet fully run on a real Mac): paste in Terminal

```bash
curl -fsSL https://github.com/goober-swarm/goober-swarm/releases/latest/download/install-macos.sh | bash
```

Both are small launchers. On first run they:

1. install the host tools they need (QEMU, Packer, xorriso; may ask for your password in a terminal),
2. build the Goober Swarm VM on your computer (20-60 min, about 25 GB of disk; no VM images are downloaded from here),
3. start the VM and open the web app. Closing the window (Mac: Cmd-Q) shuts the VM down.

After that it starts in about a minute. Your logins and workspace are kept in `~/.local/share/goober-swarm`.

Install, update and remove, step by step: https://goober-swarm.github.io/docs/install.html · Like it? ☕ https://buymeacoffee.com/sloev
