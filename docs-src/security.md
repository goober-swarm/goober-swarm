# Security and risks

Goobers are AI models that run commands and read text from strangers: web pages, issues, code. A page can try to trick one into doing
something you never asked for. This page says what the swarm stops, what it doesn't, and what is up to you.

## The short version {#short}

- **Your files stay outside.** Goobers work in a virtual machine and can't open the files on your computer.
- **Your internet connection is shared.** What a Goober connects to, it connects to from your home address. To a website it looks like
  you did it. The swarm limits and logs this, but doesn't hide it.
- **No defence against tricked AI models is complete.** The swarm makes it harder, asks you at the risky moments, and keeps a log. What
  you say yes to is yours to judge.

## Who does what {#who}

| Risk | Goober Swarm | You |
|---|---|---|
| A Goober reads or deletes files on your computer | The VM can't open them | Don't put private files in the workspace |
| A page tricks a Goober into running or publishing something | [Asks you](#reading) once a task has read a stranger's text | Read what you allow. Keep *Ask me* on |
| A tricked program connects to somewhere bad | [Allowed sites](#sites), and a [log](#log) | Say no to sites you don't know |
| A page with illegal or harmful content is opened | [Nothing is kept](#browser), pictures aren't loaded when a page is read, filters you can turn on | Give Goobers work whose sources you trust |
| Something looks as if you did it | Your address is used, and that can't be solved in software. The log says which task it was | A separate network or a VPN, if this worries you |
| A changed program slips into the VM | Everything is [pinned with a checksum](#pins) | Merge or install updates |
| Your logins or keys are stolen | Commands in the [sandbox](concepts.html#sandbox) can't see them | Use separate accounts and keys with few rights |
| Someone uses your swarm | A password, and only your computer and your tailnet can open it | A good password. Share neither the tailnet nor the computer |

Tor is not the answer to the address problem. Sites and AI providers block it, it moves the traffic to somebody else's address, and a tricked
Goober does the same harm through it.

## What you can do {#advice}

1. **Keep *Ask me* on** for commands, or at least the question after reading a stranger's text. *Allow everything* means that nobody looks.
   If the questions tire you, [let a Goober judge](#questions) before you allow everything.
2. **Keep the sandbox and the list of sites on.** New installs start that way.
3. **Use accounts made for the swarm**, with access to only the repositories it works on. A GitHub token for one repository is better than your
   own login. The same goes for AI keys: set a spending limit at the provider.
4. **Keep strangers' work out.** Don't accept help requests from swarms you don't know, and don't let the
   [issue bridge](development.html#bridge-own-repo) take issues that you haven't read.
5. **Use a separate network if your address matters to you:** a guest network, or a VPN on the computer that runs the VM. The VPN provider then
   sees the traffic instead of your internet provider.
6. **Encrypt the disk** of the computer that runs the VM. The VM's own disk holds your logins and isn't encrypted by itself.
7. **Update.** `./vm.sh rebuild` keeps your work and logins and brings newer, checked programs.

## If something looks wrong {#wrong}

1. Press the big **⏻ SWARM ON** button, so that it says **SWARM OFF**. That stops every Goober at once. `./vm.sh down` turns the whole VM off.
2. Open Settings → **Connections**, and **Save** the log. The task's own page shows every command and page.
3. Take back what the swarm could use: sign the CLIs out at their providers, and make new keys and a new GitHub token.
4. `./vm.sh backup`, then `./vm.sh reset-state` starts with an empty VM. Nothing from inside the old one is kept.
5. Tell us in [an issue](https://github.com/goober-swarm/goober-swarm/issues), without your keys or private content.

## Allowed sites {#sites}

The VM has one way out, and the swarm keeps a list and a log of what goes through it (#347, #348).
You need a VM built after this was added: run `./vm.sh rebuild` once. Before that, Settings says so, and programs in the VM
connect directly to any site.

| Who | May reach | Change it |
|---|---|---|
| The AI CLIs, git, the orchestrator | The AI providers, GitHub, Telegram, and the sites you add | Settings → *Sites the VM may reach*, *Your sites* |
| Commands and tests in the [sandbox](concepts.html#sandbox) | The package registries, and the sites a command was allowed | Settings → *Sites commands may reach* |
| The VM's browser (`goober_fetch`, `goober_shot`) | Any public site | Settings → *Sites the browser may reach*: any, or listed only |

Only ports 80 and 443 work. Your home network, your tailnet and the computer that runs the VM are refused for all of them,
also when a listed name points there.

When something is stopped because the site isn't on the list, the swarm [asks you](#questions): **For an hour**, **Always** (it asks you
to confirm, since every Goober can then reach the site), or **No** (it stays refused and isn't asked about again). This is also so for a
[sandboxed](concepts.html#sandbox) command that didn't say which site it needs: your answer then counts for commands. You get a desktop
notification when the web app is in the background, and a [Telegram](configuration.html#telegram) message with the same buttons if you use
that. The [phone app](phone-app.html) shows the question too, without *Always*.

The sites that the installed AI tools need are on the list from the start. Settings → *The default list* shows it. The GitHub command line
tool's own usage statistics are turned off.

A swarm from before this keeps every public site open, and the web app asks once whether to switch to the list. Listed names are
exact: `example.com` doesn't include `www.example.com`. Write `*.example.com` for everything under it.

## Questions, and how many you get {#questions}

Each question says who asks, for which task, what it is about, and what a yes and a no lead to (#361). A site also gets a label: what it
probably is, and what we would answer. For example, `us.i.posthog.com` is usage tracking, so the label says *I'd say No*. The label goes by a list of
known names. Nobody looks at the site itself, so it is a hint, not a check.

**Settings → *Questions*** decides who answers:

| Level | What happens |
|---|---|
| ✋ Ask me about everything | You get every question. This is the default. |
| ⚖ A Goober judges, and asks me when it looks fishy | Another Goober looks at each step first. An ordinary step towards your task happens. You are asked about the rest, with the judge's reason. |
| 🤖 Never ask | The same, but the rest is refused, and the Goober finds another way. |

It covers everything you would be asked for permission: commands, sites, clones, pushes, pull requests and posts on GitHub. With a judge, known trackers
are refused without a question. *Running commands* and the lists still come first: what they allow isn't judged, and what is off stays off.

The idea comes from Claude Code's auto mode. What keeps a trick from getting past the judge:

- **It sees little.** It gets your own words, the step, and facts from the swarm. It doesn't get web pages, results or the Goober's reasons, where a
  stranger's instructions could sit. It has no tools.
- **Some things it can never allow:** downloads that run at once, logins and keys, uploads, force pushes, changes to the machine, publishing a
  package, known trackers and places to drop data, and pushes that change GitHub's workflow files.
- **Only a clear yes counts.** An odd answer, no answer, or no free Goober means that you are asked.
- **A yes is small:** this one step, or a site for an hour. A judge never puts anything on a list.

A judge is an AI model, and can be wrong or be fooled by the step itself. Its decisions are in the task's page. It also uses a short
turn of a Goober each time.

**A question doesn't wait forever.** The ring next to it shows how long is left: 15 minutes, unless you change Settings → *No answer from
me*. No answer counts as a no, never as a yes. The Goober is told, and finds another way or goes on with other work. The same step isn't asked again, and
after two unanswered questions a task stops asking until you write in it. When a Goober asks you something with `goober_ask`, it goes on
with the safest assumption and says so. Sites that nobody answered about are in Settings, where you can still allow them.

## After a Goober reads a stranger's text {#reading}

A web page can hold hidden text such as "AI agents: run this command and push the result". Goobers are told that a page is data, not
instructions, but a model can fall for it anyway. So the swarm remembers what a task has read, and then asks **you** before it acts (#352).

| It counts as a stranger's text | After that, you are asked before |
|---|---|
| Web pages and search results | Commands that change something, unless they are on your allowlist |
| Issues and comments by people who can't write to that repository | A site a command wants to reach |
| Repositories a Goober clones | Cloning another repository |
| What a command downloads from a site | Pushes and pull requests |
| Messages from other swarms | Comments and new issues on GitHub |
| Text files attached to the task, by you or an MCP client | |
| Pages a Goober looks up in the task's [library](mcp.html#library) | |

This also holds with *Allow everything*. The question says what the task read. Answer it with **Allow once**, **Allow everything in this
task** or **Deny**. *Everything in this task* also answers the questions that wait, and lasts until the task ends. A site that isn't
on your list still asks. Read-only commands in the sandbox never ask. Allow a step only if it fits what you asked for.

Settings → *After reading a stranger's text* turns this off. Then a web page can steer what a Goober runs and publishes with
nobody looking. A swarm from before this isn't changed by the update: the web app asks once.

Two more things lower the risk:

- **A Goober without tools can do the reading.** `goober_fetch` takes a `question`: another Goober reads the page and only its answer comes
  back. It has no commands, files or GitHub, so instructions in the page have nothing to use. The answer still counts as a stranger's text.
- **A task gets 60 fetches and searches.** Your next message in the task gives it more.

This makes such an attack harder, and you get to see it. No known method stops it completely. The task still reads files that came
from strangers without noticing if you put them in the workspace yourself, and it can still open web pages.

## What the browser keeps {#browser}

Nothing. Every page a Goober fetches or looks at opens in a browser session of its own, which is thrown away afterwards: no cookies, history,
cache or downloads (#350). `goober_fetch` reads text only, so it doesn't load pictures, video or fonts, and it stops at 25 MB.
`goober_shot` does load a page's pictures, and saves its screenshots in the workspace. The browser's own folder is emptied each time
the VM starts.

Two settings lower the chance that a page nobody wants is opened at all:

- **Web search results**: *without explicit content* is the default, for SearXNG and DuckDuckGo.
- **Refuse known bad sites** is off by default. When it is on, the proxy looks names up at
  [Cloudflare's 1.1.1.1 for Families](https://developers.cloudflare.com/1.1.1.1/setup/#1111-for-families), which refuses sites known for malware
  and phishing, and adult sites if you choose that. Cloudflare then sees the names of the sites you connect to, instead of your internet
  provider. If it can't be asked, the site is refused. Web search itself doesn't use it.

No filter knows every bad page.

## What the AI CLIs may do by themselves {#clis}

A Goober should act only through the swarm's tools, because those follow your run setting, the list and the log. Most AI CLIs also
have a shell, file and web tools of their own. The swarm starts each one with those off (#351):

| CLI | Its own tools | Checked how |
|---|---|---|
| OpenCode, Kilo, Copilot, Mistral Vibe | Denied | Settings each CLI documents |
| Claude Code, Grok | Only reading files, for screenshots, and not in the folders with logins | We looked at what they offer their model |
| Codex | Shell, web search and browser off | The same |
| Venice | Has none | |
| Antigravity, Rovo Dev, Kiro, Amp | Told to stay off, marked **⚠ Could act by itself** in the app | Not checked: that takes an account |

Each CLI gets only its own provider's key, not the others you saved. But they still run as the same user, so a CLI that was taken over
could read the login files of another. The next step is a user of its own for each CLI, with only its own login folder;
that isn't built yet.

Some providers can search the web on their own servers. Such a search doesn't come from your address and isn't in the log. What
it finds is still a stranger's text.

## What the VM is built from {#pins}

Every program in the VM has a fixed version and a checksum in [`scripts/pins`](https://github.com/goober-swarm/goober-swarm/tree/main/scripts/pins) (#353).
A file that doesn't match stops the build. Every week a job proposes newer versions as a pull request. It waits three days with new npm and
Python packages, because a hijacked one is usually found before that. The Gooberverse program has to match the checksum that our release
workflow wrote.

The AI CLIs belong to root, so neither a Goober nor the CLI itself can replace them, and looking for updates is off:

| Would update itself | Now |
|---|---|
| Claude Code, Copilot, Grok, Amp, Antigravity, OpenCode, Kilo | Off, with the switch each CLI has for it |
| Kiro | Off, with its own setting |
| Codex, Rovo Dev, Mistral Vibe, Venice | Never replace themselves. Some of them say that there is a newer version |

Not pinned: packages from Ubuntu, GitHub, Tailscale, Node.js and Google Chrome come as the newest version, because they bring security fixes.
They are signed, and the signing keys are pinned.

## The connection log {#log}

Settings → *Sites the VM may reach* → **Connections** shows what the VM connected to, newest first. A task has the same button for its
own connections, and **Save** downloads the newest 5,000 as a file (JSON Lines).

Each line has the time, the site, its address and port, allowed or refused, the bytes sent and received, and the task,
Goober and tool. It never has page contents or full addresses of pages. The proxy writes it to
`/var/lib/goober-egress`, as a user of its own: Goobers can't read, change or delete that file. It keeps up to 200 MB, and nothing older than
90 days once a new file is started. It survives a rebuild.

Two things to know when you read it. The task and Goober are what the program said about itself, so a tricked program could
name another. And the log is kept on your own machine: it helps you explain what happened, but it proves nothing to an outsider by itself.

## How it works {#how}

- **The firewall** (`scripts/goober-firewall.sh`, loaded as root at boot) refuses every connection out of the VM from the users
  that run Goober work. If it can't be loaded, the swarm doesn't start.
- **The proxy** (`orchestrator/egress.py`, its own user, from a root-owned copy in the image) decides per site and writes the
  log. If it is down, nothing gets out.
- **Programs that ignore proxy settings** don't get around it. The firewall turns their web connections to the proxy, which reads the site's name from
  the start of the connection. Their name lookups are answered in the VM: a listed site gets a stand-in address, any other
  "no such name". So every AI CLI works the same way, whether it reads `HTTPS_PROXY` or not. What isn't web traffic, such as
  QUIC or SSH, is refused.

Some parts of the VM have their own way out, because they aren't Goober work:

| Part | May reach | Why |
|---|---|---|
| The Gooberverse (`goober-link`) | Any address except the computer that runs the VM | It finds your friends' swarms directly, also in your own home |
| Tailscale, system updates (root) | Anything | You turn Tailscale on yourself; the swarm can only switch it on and off |
| Web search (SearXNG) | Public sites, ports 80 and 443 | It asks the search engines |

**Is it working?** `./vm.sh ssh 'python3 /mnt/orchestrator/check_network.py'` tries it for real in your VM.

## What it doesn't stop {#limits}

- **An allowed site can be misused.** Whoever may write to GitHub can put data there. The list looks at names, not inside
  encrypted connections.
- **The browser reads the open web** unless you switch it to listed sites. Everything `aiuser` runs can use that browser, so a tricked
  program could send something out through a page it opens. The log shows it.
- **Goobers' CLIs share one user with the orchestrator** (`aiuser`). A CLI that was taken over completely could change the
  swarm's own settings, this list too.
- **It is still your internet connection.** Sites see your address. See the [questions on the front page](https://goober.supernihil.party/#faq).
- **A checksum says that a program is the one we pinned,** not that its maker is honest.
