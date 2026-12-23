Use your swarm from a phone or another computer, as an app you can install: **[goober-swarm.github.io/app](https://goober-swarm.github.io/app/)**. It shows your tasks and the Gooberverse, and nothing else.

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

After that the app connects by itself when you open it, from any network. The computer that runs your swarm must be on.

## What a paired device can do {#can}

| Area | It can | It can't |
|---|---|---|
| Tasks | see them, start one, write in it, answer a question, pause, resume, cancel | delete them |
| Commands waiting for you | allow once, or deny | always allow |
| Gooberverse | answer what needs you, look at a result and apply it, read and write in conversations | change your profile, invite or remove friends |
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

Actions that read: `messages {tid, since}`, `room {id, since}`, `result {req}`, `image {src, from, size}` (a picture in pieces). `messages` and `room` answer `{messages, more?}`; with `more`, ask again from the last one's time. Actions that change something: `task.start {goal}`, `task.write {tid, text}`, `task.pause`, `task.resume`, `task.cancel {tid}`, `run.allow`, `run.deny {rid}`, `verse.accept`, `verse.decline`, `invite.accept`, `invite.decline {id}`, `help.accept`, `help.decline`, `ask.apply`, `ask.dismiss {req}`, `room.start {friend, topic}`, `room.say {id, text}`. Anything else is refused.
