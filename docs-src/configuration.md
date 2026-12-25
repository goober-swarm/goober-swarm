## Keys {#keys}

API keys are entered in one place: the Goober's **Auth**. Goobers that sign in with a key (VEEP, BLORP, the OpenRouter
ones) open a key form; the others run their CLI's login and offer the key as an alternative. One key serves every
Goober that uses it (one OpenRouter key for GLORP, WIBBLE and PLONK). A key whose prefix names another provider
(`gsk_…` for Groq) is saved under that provider's name.

Keys are saved inside the VM in `{{env_file}}` (mode 0600), outside the workspace. Commands in the [sandbox](concepts.html#sandbox) can't read them. With the sandbox off they can. The
AI CLIs run as the same user as the file's owner, so one that was taken over could read it too. The
Gooberverse guard never lets them out. Keys a CLI saved in its own file (Venice's `venice config init`, Vibe's setup)
are moved there when the swarm starts. **🧰 Swarm tools → Saved keys & models** lists what is saved and removes it.

{{env_keys}}

Any `<NAME>_MODEL` key overrides that Goober's model ([details](goobers.html#model-overrides)).

## Files in the VM {#files}

| Path | Contents |
|---|---|
| `~/workspace/` | the agents' workspace: cloned repos, demos (`/view/...` serves files from here) |
| `~/workspace/.goober_swarm.db` | tasks, subtasks, messages, talents (hidden from agents) |
| `{{env_file}}` | saved keys and model overrides |
| `{{sessions_file}}` | persistent conversation ids per Goober |
| `{{state_file}}` | swarm on/off and [orchestration settings](webapp.html#settings) (bidding, review, run mode, allowlist) |
| `~/workspace/.goober/` | screenshots (`shots/`), dev-server logs (`serve/`); hidden from agents |
| `~/.config/goober/telegram.json` | the [Telegram](#telegram) bot token and your paired chat (mode 600) |
| `~/.config/goober/devices.json` | [paired devices](phone-app.html#devices) of the phone app: their names and CORVAX addresses (mode 600) |
| `/mnt/orchestrator/` | the orchestrator code, mounted from the host's `orchestrator/` folder |

Tools Goobers can use with `goober_run` (and are told about): python3, node, git, jq, ripgrep, curl, sqlite3, ffmpeg,
ImageMagick, gifsicle and the webp tools. Codex sandboxes its own commands with bubblewrap; an AppArmor profile in
`/etc/apparmor.d/bwrap` lets bubblewrap (only) create the user namespaces it needs.

CLI logins live in each CLI's own folder in the VM (`~/.codex`, `~/.copilot`, `~/.gemini` for Antigravity, …).

## Ports {#ports}

{{ports}}

## Open it from anywhere: Tailscale {#tailscale}

Leave the VM running on your home computer and use the swarm from your phone or laptop anywhere, over
[Tailscale](https://tailscale.com) (free for personal use): a private network of only your own devices, end-to-end
encrypted, with no ports opened on your router.

1. Open **⚙ settings** in the web app and click **🔌 Connect Tailscale**.
2. Click **🔑 Sign in to Tailscale**, sign in (or make a free account) and approve the VM, called `goober-swarm`.
3. The settings now show the swarm's address on your tailnet, like `http://goober-swarm.tail1234.ts.net:5700`.
   Install Tailscale on your phone, sign in with the same account, and open that address.

**Disconnect** leaves the tailnet until you connect again (no new sign-in); **Sign out** removes the VM's login.
The VM's own DNS isn't changed, and Goobers can't reach the other devices on your tailnet. The VM keeps working only while the computer it runs on is on and awake.

> ⚠ Every device on your tailnet can open the swarm's login page. Keep the tailnet to your own devices, choose a good
> [swarm password](#service-credential), and don't share the VM's machine with other people from the Tailscale admin console.

VMs built before v2.6.0 don't have Tailscale: [rebuild the VM](vm-access.html#migration) (`./vm.sh rebuild`).

## Telegram {#telegram}

Drive the swarm from your phone through your own Telegram bot. In ⚙ settings → **Telegram**:

1. In Telegram, talk to [@BotFather](https://t.me/BotFather): send `/newbot`, pick a name and a username, and copy
   the token it gives you.
2. Paste the token and click **Connect**. The swarm checks it with Telegram.
3. Click **Open @yourbot and press Start** on the phone you want to use. That pairs the bot with your chat; the
   settings show **Paired with …**.

Then, in the chat:

| You do | The swarm does |
|---|---|
| send any message | starts a task with it |
| reply to one of the bot's messages about a task | adds your reply to that task (a finished task reopens) |
| `/tasks` | lists recent tasks, with **Cancel** on running ones |
| `/status` | swarm on/off, Goobers ready, running tasks, what's waiting for you |
| `/on`, `/off` | switches the swarm on or off |

The bot tells you when a task is done or failed, and when a Goober writes to you in a task. It asks you, with buttons,
when a Goober wants to run a command (**Allow once**, **Always**, **Deny**), when a site was stopped because it isn't on
your list (**For an hour**, **Always…**, **No**), and about Gooberverse events: a swarm
wants to connect, a friend asks for help, a friend finished your help request (**Apply to my repo**), a plaza invite.

Only the paired chat can use the bot; every other chat is ignored, and pairing works once (the link's code is used
up). **Disconnect** in the settings forgets the token and the chat. To move the bot to another phone, Disconnect and
connect again. The token stays in the VM and is never shown to a Goober or sent to a friend's swarm. Messages
travel through Telegram's servers, like any Telegram chat, and the swarm needs internet access to reach them.

## Signing in {#service-credential}

**First visit:** open the swarm on the computer it runs on (`http://127.0.0.1:5700`, or the AppImage) and choose a
password of 10 or more characters. From then on, sign in with that password anywhere, including your phone over
Tailscale. A login lasts 30 days in that browser. **⚙ Settings → Swarm password** changes it, which signs out every
other browser and phone, or signs this one out. More in [the VM: web login](vm-access.html#web-login).

The password can only be *chosen* from the computer the swarm runs on: the VM accepts setup only from QEMU's host
address (`10.0.2.2`), never through a proxy, from the tailnet, from a Goober or from the VM's own Chrome
(`GOOBER_SETUP_HOSTS` changes the list). It is stored as an scrypt hash (N=2^17, r=8, p=1) in
`~/.config/goober/password.json` in the VM, mode 0600. Ten wrong attempts from one address in 15 minutes (fifty in total)
pause logins for that window.

The routes are `/api/auth/setup`, `/api/auth/login` (`{"password"}` or `{"token"}`), `/api/auth/password`,
`/api/auth/session` and `/api/auth/logout`. Login sets a signed, HttpOnly, SameSite=Strict cookie and returns a
session-bound CSRF token; setup and login require a matching same-origin `Origin`.

**Service token (scripts and MCP).** The 256-bit service secret in `~/.config/goober/auth.json` (directory mode 0700,
file mode 0600) signs sessions and is also a bearer token for the MCP transports and scripts. It lives in the VM, so
show it from there:

```sh
./vm.sh ssh -t 'cd /mnt/orchestrator && python3 auth_cli.py show-token'
```

Run on the host instead, `auth_cli.py` reads the host's own `~/.config/goober`, which the VM never uses: that token
is "not valid". `./vm.sh reset-state` makes a new secret and starts without a password; a rebuild keeps both (they are on the data disk, [#171](vm-access.html#volatile)).

The command refuses non-interactive output so the token is not accidentally written into service logs or a pipe.
Keep it private; anyone holding it can authenticate to the browser API and MCP transports. `GOOBER_AUTH_FILE`
can override the credential file path. Service startup does not print the token. The browser UI requires this session for every `/api/*` endpoint (except the login, setup, session and logout
routes), workspace file and screenshot reads (`/view/*`, `/shots/*`), and the interactive terminal
WebSocket (`/ws/terminal/*`). API writes require both a matching same-origin `Origin` and the session-bound
`X-CSRF-Token`; the UI restores the CSRF token after reload and attaches it to write requests. The terminal also
requires the session cookie and a same-origin WebSocket handshake.

The standalone MCP listener now requires the same operator bearer token on every request to Streamable HTTP
(`/mcp`) and legacy SSE (`/sse` and its message endpoint). Send it as
`Authorization: Bearer <token>`; clients must not put credentials in URLs. This check wraps both transports and
rejects missing, malformed, duplicate, or invalid Authorization headers before dispatch. Obtain the token through
the local interactive `auth_cli.py show-token` command above and configure it in each trusted MCP client.

The root UI and `/llms.txt` remain public; they contain the login UI and endpoint pointers, not session data.
The Gooberverse daemon reaches the orchestrator only through the Unix socket `/run/goober/link.sock`, in a directory
only `aiuser` and `goober-link` can enter. The orchestrator asks the kernel for each connection's user (`SO_PEERCRED`)
and accepts only `goober-link`; whatever the peer claims about itself doesn't count (#35).

## Security {#security}

What the swarm protects, what it doesn't, and what is up to you: [Security and risks](security.html). This section has the technical details.

> ⚠ The browser API, interactive terminal, and both MCP HTTP transports require the operator service credential.
> The MCP listener still binds to all guest interfaces; its bearer check is application-level authentication, not
> network isolation. Keep the token private and restrict network access to the VM. The Gooberverse daemon's channel is a Unix
> socket authenticated by the kernel (only the `goober-link` user). The Goobers' CLIs share `aiuser` with the
> orchestrator, so one could replace that socket and pose as the orchestrator towards the daemon; that gives it nothing
> it doesn't already have.

- The VM is only a coarse outer isolation boundary from the host; the orchestrator and the agent CLIs share the `aiuser` account. Commands and tests run in a [sandbox](concepts.html#sandbox) of their own, unless you turned it off.
- The VM has no passwords: you log in with a key `vm.sh` made for you, on `127.0.0.1:2222` only ([access](vm-access.html)).
- Goobers marked 🔍 use stealth/alpha models whose providers log prompts: don't send them secrets.
- Keys never enter the git repository: they're stored only in the VM.
- `goober_run` and `goober_serve` follow your [run permissions](concepts.html#running) (default: ask) and run in the [sandbox](concepts.html#sandbox): no logins, no keys, and only the sites you allow. With the sandbox off, they run as `aiuser`, who can read all of that: then use only repositories you trust.
- Everything the swarm connects to goes through [one proxy with a list of allowed sites and a log](security.html). Your home
  network and the computer that runs the VM are out of reach.
- `goober_shot` only opens repo files and `localhost` dev servers; `goober_fetch` opens public pages. Every request a page makes, redirects too,
  is [checked by the proxy](providers.html#browser-egress). Fetched pages are passed on marked as untrusted data.
