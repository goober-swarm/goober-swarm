Your swarm, in your pocket. The Goobers work on your computer at home; you start tasks, answer their questions and allow a command from your phone. The two talk **peer to peer, encrypted from end to end**: no account, no port forwarding, no cloud in the middle.

The app is at **[goober-swarm.github.io/app](https://goober-swarm.github.io/app/)**. You can install it on the phone like any app, or try it first with sample data. It shows your tasks and the Gooberverse, and nothing else.

> This is new. It has been paired with a real swarm on a real Android phone. Use on mobile data, and with the phone locked for hours, is still being tested. [Tell us how it goes](https://github.com/goober-swarm/goober-swarm/issues).

## What you need {#needs}

- **The CORVAX app** on the same device. It finds your swarm and keeps the connection private. It is out for [Android](https://github.com/sloev/CORVAX/releases/download/android/corvax.apk); the one for Linux is on its way.
- **Chrome** or another Chromium browser. The first time, it asks if the site may reach apps on your device.
- **Not on iPhone or iPad yet.** Safari doesn't let a website reach another app. The swarm's own phone view at `/m` still works there, through Tailscale.
- **A swarm that knows about devices.** If **Settings → Paired devices** says that your VM is too old, run `./vm.sh rebuild` once. Your work, logins and settings stay.

## Pairing {#pairing}

1. In your swarm's web app: **Settings → Paired devices → Pair a device**.
2. Scan the QR code, or open the link on the device. A link works once, and for 10 minutes.
3. CORVAX asks if this website may reach your swarm. Say yes.
4. Your swarm shows the device's name and a code. If the device shows the same code, click **Allow**.

After that the app connects by itself when you open it. You don't have to be on the same network. The computer that runs your swarm must be on.

## How the private connection works {#private}

```
 your phone                                               your computer
 Goober Swarm app ── CORVAX app ══════ encrypted ══════ your swarm, in its VM
```

- **The keys are the addresses.** Your phone and your swarm each make their own key, and that key is their address in [CORVAX](https://github.com/sloev/CORVAX). There is nothing to register. Both sides prove that they hold their key every time they connect, so nobody can pose as your swarm or as your phone.
- **Straight to each other.** To find each other, the two use CORVAX *anchors*: servers that introduce them, and never carry what you send. Then they connect directly, also through most home routers, without opening a port.
- **A relay only when it must.** Some networks allow no direct connection. Then the packets go through a relay, still encrypted (QUIC with TLS 1.3, by [iroh](https://github.com/n0-computer/iroh)). The relay can't read them.
- **You decide who gets in.** The link in the QR code works once, for 10 minutes, and isn't enough: you also compare the code on both screens and click **Allow**. After that, the swarm accepts that phone's key, and no other.
- **The website only delivers the app.** goober-swarm.github.io serves the app's files. Your tasks and messages don't go there.

What this is about is the way between your phone and your swarm. The Goobers themselves still use their AI services, as they do when you sit at the computer. See [free or paid](goobers.html#cost).

### Or Tailscale {#tailscale}

The app is for tasks and the Gooberverse. For the *full* web app on another computer, or a phone view on an iPhone, put the VM on your own [Tailscale network](configuration.html#tailscale). That needs a Tailscale account and its app on both.

## What a paired device can do {#can}

| Area | It can | It can't |
|---|---|---|
| Tasks | see them, start one, write in it, answer a question, pause, resume, cancel | delete them |
| Commands waiting for you | allow once, or deny | always allow |
| Sites that were stopped | allow for an hour, or keep refused | always allow |
| Gooberverse | answer what needs you, read and write in conversations, answer a help request there, look at the changes that came back and apply them | change your profile, invite or remove friends |
| Everything else | nothing | settings, keys, logins, Goobers, files |

The swarm checks this itself, whatever the app asks for. What a device starts, writes in or decides is marked with its name in the task.

## Your devices {#devices}

**Settings → Paired devices** in the swarm shows every device, when it was last there, and whether it is connected. You can rename one, or remove it. A removed device is disconnected at once, and needs a new link to come back. Lost your phone? Remove it here. A link you made and don't need can be cancelled. Up to 20 devices can be paired.

## When something doesn't get through {#offline}

A message the swarm didn't confirm stays on the screen as **Not delivered**, with **Try again**. Trying again never runs it twice. The app opens without a network too, but it keeps no copy of your tasks or conversations. It does keep what you wrote and couldn't send, until it is delivered or you delete it.

## For developers {#developers}

The app is in `orchestrator/static/phone/`, and `python3 scripts/build_phone_app.py OUT` builds it.

| File | What |
|---|---|
| `screens.js`, `screens.css` | the screens, shared with `/m`. They never fetch anything themselves |
| `http.js` | the connection of `/m`: HTTP with the owner's session |
| `corvax.js` | the way through the CORVAX app (CORVAX SPEC §17) |
| `device.js` | a device's side of the messages below |
| `sample.js` | a made-up swarm that answers them, for the sample data and the tests |
| `app.js` | pairing, status and updates |

The swarm's side is `orchestrator/devices.py`: who is paired, what a device sees (`snapshot`) and what it may do (`ACTIONS`). The list of devices is in `~/.config/goober/devices.json` in the VM; pairing links are kept there only as a hash. `link/src/devices.rs` is the way in. It gives the swarm a CORVAX address just for its devices, apart from the one for the Gooberverse, and passes on nothing from an address that isn't paired, unless the owner is pairing a device at that moment.

### Messages: `goober-app/1` {#messages}

Every message is one JSON object, sent as text over CORVAX. A message from a device is at most 256 KiB.

| The device sends | |
|---|---|
| `{t:"hello", v:1, name, secret?, rev?}` | first, on every new connection. `secret` comes from the pairing link. `rev` is the last state it has |
| `{t:"do", id, a, args}` | do action `a`. The same `id` again gets the first answer, and doesn't run twice |
| `{t:"resync"}` | send the whole state |

| The swarm answers | |
|---|---|
| `{t:"waiting", code}` | the owner is asked. Nothing else is sent until they allow it |
| `{t:"denied"}`, `{t:"expired"}`, `{t:"unknown"}` | the owner said no · the link is used or too old · this device isn't paired, or was removed |
| `{t:"update", side:"app" or "swarm", v}` | that side should update |
| `{t:"welcome", v, swarm:{name}}` | paired, and connected |
| `{t:"state", rev, d}` | the whole state |
| `{t:"state", rev, base, d}` | what changed since `base`, as a JSON merge patch (RFC 7396) |
| `{t:"ok", id, d}` or `{t:"no", id, why}` | the answer to a `do` |

Actions that read: `messages {tid, since}`, `thread {id, most}` (the end of a conversation with the help in it: `{n, entries, more?}`), `room {id, since}` (only what was said, for apps from before v2.13), `result {req, changes?}` (with `changes`, diffs instead of whole files), `image {src, from, size}` (a picture, video or sound in pieces). `messages` and `room` answer `{messages, more?}`; with `more`, ask again from the last one's time. Actions that change something: `task.start {goal}`, `task.write {tid, text}`, `task.pause`, `task.resume`, `task.cancel {tid}`, `run.allow`, `run.deny {rid}`, `site.allow` (for an hour), `site.deny {host}`, `verse.accept`, `verse.decline`, `invite.accept`, `invite.decline {id}`, `help.accept`, `help.decline`, `ask.apply`, `ask.dismiss {req}`, `ask.back {req, comment}`, `room.start {friend, topic}`, `room.say {id, text}`. Anything else is refused.

What waits for the person is in the state, with everything needed to answer it:

| | |
|---|---|
| `runs[rid]` | `{tid, agent, goal, cmd, at, expires?, why?, fishy?, yes, no}`: a command, push or post that waits. `why`: what the task has read. `fishy`: the judge's doubt |
| `sites[host]` | `{at, expires?, agent?, tid?, goal?, by, cmd?, what, means, suggest?, fishy?, yes, no}`: a site that was stopped. `what` and `suggest` (`deny`, `once`, `always`) are the label |
| `tasks[tid].asking` | `{agent, text, at, expires?}`: a Goober's question. The next `task.write` answers it |

`yes` and `no` say what each answer leads to. `at` and `expires` are seconds since 1970; without `expires` the question waits until it is answered. After
`expires` it counts as a no and leaves the state. An app must not take a missing answer for a yes.
