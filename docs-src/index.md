Goober Swarm runs {{n_goobers}} AI coding command-line tools ("Goobers") side by side in a disposable virtual
machine. You give it real work; a lead Goober does it, handing genuinely independent parts to teammates whose talents
fit, and those parts are built **in parallel**. Almost everything runs on free tiers; the few paid-only CLIs (Claude Code, Amp, Venice) are optional and, by default, only used when no free Goober fits. See [Free or paid](goobers.html#cost).

> Looking for the friendly tour? See the [project page](../index.html). These docs are the manual.

## Install {#install}

- **Linux:** [download the AppImage](install.html#linux), make it executable and run it.
- **macOS on Apple silicon (experimental):** [paste one command in Terminal](install.html#macos).
- **From source, on either:** [three `vm.sh` commands](install.html#source).

The [install page](install.html) has every step, and how to update and remove it.

The app is at **http://127.0.0.1:5700**. In it:

1. Go to the **Goobers** tab and click **Auth** on the Goobers you want ([details](webapp.html#auth)).
2. Click **Ping all** (Goobers tab → 🧰 Swarm tools): working Goobers turn `[READY]`.
3. On the **Tasks** tab, try a **🎨 Demo task**, then give the swarm real work.

## Your swarm, in your pocket {#phone}

Pair your phone with your swarm, and start tasks, answer the Goobers' questions and allow a command from wherever you
are, while the swarm runs on your computer at home.

- **Peer to peer.** The phone and the swarm talk to each other over a connection that is encrypted from end to end, through [CORVAX](https://github.com/sloev/CORVAX). There is no account to make, no port to open, and no server of ours in the middle.
- **Paired in a minute.** Scan a QR code, check that both screens show the same code, and click **Allow**.
- **Limited on purpose.** A phone gets your tasks and the Gooberverse, never your settings, keys, logins or files. Remove it in the swarm and it is cut off at once.

It is new, and works on Android with Chrome. [Pair your phone](phone-app.html#pairing) ·
[how the connection works](phone-app.html#private) · [try the app with sample data](https://goober-swarm.github.io/app/)

## vm.sh commands {#vm-commands}

{{vm_commands}}

Logins, keys and the workspace live on the data disk (`images/data.qcow2`), so they survive `down`/`up` and
`rebuild` ([details](vm-access.html#volatile)).

## What the base image contains {#base-image}

Built in two layers. The OS layer (`packer/os.pkr.hcl`, `scripts/provision-os.sh`) is reused while its inputs are
unchanged and it is less than a week old; the CLI layer (`packer/ai-vm.pkr.hcl`, `scripts/provision.sh`) is rebuilt
every time. `GOOBER_REBUILD_OS=1 ./vm.sh build` rebuilds both. The steps, in order:

{{build_steps}}

## Where to go next {#next}

- [How the swarm works](concepts.html): leads, parallel parts, subtasks, on/off.
- [The web app](webapp.html): every button explained.
- [The phone app](phone-app.html): pair your phone with your swarm, peer to peer.
- [The Goobers](goobers.html): who's who, and how to sign each one in.
- [MCP server](mcp.html): drive the swarm from Claude or any MCP client, with context files and a library of background.
- [Security and risks](security.html): what the swarm protects, what it doesn't, and what is up to you.
- [Self-development](development.html#selfdev): let the swarm work on Goober Swarm itself.
- [Use cases](use-cases.html): what the built-in tools can and cannot do for marketing, design, docs, email and scheduling.
