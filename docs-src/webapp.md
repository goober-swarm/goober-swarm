The web app lives at **http://127.0.0.1:5700**. It has five tabs (Tasks, Activity, Goobers, Scout, Gooberverse); the **?** next to a control links to its section here.

## Header {#header}

- **📱 Simple**: a plain view for phones, with you and the swarm in one conversation (`/m`).
- **🐙 GitHub**: [sign in and choose the repo](#git).
- **N/{{n_goobers}} Goobers ready**: how many passed their last health ping.
- **⚙ Settings**: [settings](#settings), from any tab (or `/settings` in the chat).
- **⚠ N to approve**: commands waiting for your OK; click to jump there ([running commands](concepts.html#running)).
- **with … from supernihil**: who made this.
- **⏻ SWARM ON/OFF** {#swarm-switch-ui}: the global switch, see [Swarm on/off](concepts.html#swarm-switch). Switching
  off asks first, because it stops every running turn.

## Tasks tab {#tasks-tab}

### New task {#new-task}

Describe real work and press **🚀 Start task** (or Ctrl+Enter). You're taken to the task's page. **More ways to
start** folds out the rest: the **Lead** picker (with **🗳 Auto** the orchestrator chooses the lead,
[how](concepts.html#choosing); pick a Goober to make it lead instead), **🎨 Demo task**, **🗣 Conversation** and the
templates below.

### Templates {#templates}

Under **More ways to start**, one click for common jobs. The text in the box is added to the template:

| Button | The swarm will |
|---|---|
| 🧪 Fix failing tests | run the tests, fix the code, re-run until green |
| 📚 Write docs for… | write or update README and docstrings for what you typed |
| 🔎 Review the repo | fix clear bugs, list the rest in `REVIEW.md` |
| ✨ Add a feature… | build what you typed, with tests |
| 🎨 Design loop… | build the UI you typed, then screenshot, fix, repeat ([seeing the work](concepts.html#seeing)) |

### Marketing templates (draft-only) {#marketing-templates}

Five more templates under **More ways to start** draft marketing work for you to review — landing-page copy,
an SEO audit (via `goober_fetch`/`goober_shot` of a site you name: titles, meta descriptions, headings, links and speed hints
only), competitor research, social drafts kept within each platform's length limits, and a newsletter as both
Markdown and HTML.

Everything is written to `marketing/` in the repo, with an index at `marketing/README.md` linking each draft for
human review. Nothing is ever posted, sent or published, and nothing is spent: you read the drafts, edit them and
share them yourself. Competitor or statistic claims in a draft must cite their source URL, so you can check them
before anything goes out.

### Settings {#settings}

**⚙ Settings** (in the header, or `/settings` in the chat; saved in the VM). Its **Orchestration** section holds
the options below; further sections cover [paired devices](phone-app.html#devices) (the phone app), [Tailscale](configuration.html#tailscale), [Telegram](configuration.html#telegram),
**🛠 Self-development: issue bridge** (on/off, the Project #3 queue it reads — Ready work taken, In progress claimed,
In review reviewed — limits, preflight checks and recent events, see
[development](development.html)), **⬆ Updates** (looks for a new release when you switch it on), **AI clients (MCP)** (the address, **Copy MCP
JSON** and **Copy AI prompt**; the [token](mcp.html#connect) you add yourself) and the [swarm password](vm-access.html#web-login). Running
commands can also be switched with `/mode` in the chat.

- **Choosing who works**: *Bidding* asks candidates to score themselves; *Quick* uses talents and track record only
  ([details](concepts.html#choosing)).
- **Review before done**: a second Goober reviews changed files before a task finishes ([details](concepts.html#review)).
- **Running commands**: off / ask me / allow everything, plus the **always allowed** list; type a pattern and
  press Add, × removes one ([details](concepts.html#running)).
- **Questions**: ask me about everything, let a Goober judge and ask me when it looks fishy, or never ask. **No answer from me**: how long a question
  waits before it counts as a no ([details](security.html#questions)).
- **Sites the VM may reach**, **Sites the browser may reach**, **Your sites**, **Refuse known bad sites** and **Connections**: what the swarm may connect to, and
  the log of what it did ([details](security.html)).
- **Paid Goobers**: only when no free Goober fits (default), like any other, or never ([details](goobers.html#cost)).
- **📱 Open it from anywhere**: **Connect Tailscale** puts the VM on your own tailnet and shows the swarm's address
  there ([details](configuration.html#tailscale)).

### Demo task and Conversation {#demo-conversation}

**🎨 Demo task** and **🗣 Conversation** use the text in the box as theme or topic (or pick one if it's empty). See
[Demo tasks](concepts.html#demo) and [Conversations](concepts.html#conversation).

### Task cards {#task-cards}

Each card is an overview: status and goal; then the lead (or the conversation's participants), turns or messages,
subtasks done ▣, running ◐, queued ○ and blocked ✗, files changed, elapsed time, who is working right now, and whether
a Goober is waiting for your answer or a command for your approval; and the result. The bars after a Goober's name
are its [fuel gauge](#fuel-gauge). Filter with **all / active / finished**; **🗑 Clear
finished** deletes every finished task. Click a card to open its chat.

### Task controls {#task-controls}

- **⏸ Pause / ▶ Resume**: pause or resume this task (a finished conversation shows **▶ Restart**) ([details](concepts.html#pause-resume)).
- **Cancel**: stop it for good.
- **↻ Retry** (failed or stopped tasks): hand it to a different lead, continuing from the current state.
- **🗑**: delete the task and its messages, also while it runs or is paused (asks first, and cancels it). Files the swarm wrote stay in the workspace.
- **▶ Open**: view what a demo task built (served from the workspace at `/view/...`).
- **↻** on a subtask (open task): redo that part, with someone else.

### Files {#files}

In an open task, **Subtasks & files** (folded by default) lists the parts ([icons](concepts.html#subtasks), ↻ to redo
one) and the files it changed; click a file to open it in a new tab.

### Fuel gauge {#fuel-gauge}

The five little bars after a Goober's name show how it's doing on its free tier. Providers don't publish free
quotas, so the orchestrator **learns** them: it counts every request (work, chat, bids, probes) and, when a Goober hits
a rate limit, remembers how many of its requests had *worked* in the 24 hours before. Failed ones don't count: when a
free model is busy upstream for everyone, that says nothing about your quota. From then on the bars show what's left;
a day with more successes raises the limit again.

| Colour | Meaning |
|---|---|
| green | fine |
| yellow | over 70% of its learned limit, or 2 of its last 5 requests failed (timeouts, errors) |
| red | rate-limited right now, over 90%, or 3 of its last 5 failed |

Faded bars mean no limit has been learned yet. Hover for the numbers: requests today and this hour, the learned
limit, its last 10 results, and the cooldown.

## A task's page and the Activity tab {#chat-tab}

Opening a task from **Tasks** shows its page (the **Tasks** tab stays highlighted; ← or Back returns to the list).
**💬 Activity** shows everything the swarm says across all tasks; typing there starts a new task.

On a task's page: the task on top (with all its controls and subtasks), then its whole conversation: your messages on the
right, Goobers' on the left with their colour and avatar, and small grey lines for file reads/writes, searches, web
fetches and git. Code is shown as code. The chat stays pinned to the newest message until you scroll up; then a
**↓ new messages** button takes you back. With notifications allowed, the browser tells you when a task finishes or
needs you, and the tab title counts what you missed.

### Screenshots {#screenshots}

Every message has a **⧉ copy** button (top right, on hover). Failures the orchestrator already handled, like a
timeout that was handed to someone else, show as one quiet line.

📸 messages show what a Goober looked at with `goober_shot`: the page, the size, the steps it took, and the frames. Click an
image to enlarge it; **▶ play** runs a recording. Problems the layout check found are listed underneath
([seeing the work](concepts.html#seeing)). 🎞 messages are images, GIFs, videos or sound a Goober made and showed you with
`goober_show`.

**Show them yours** {#attach}: paste a file (Ctrl+V), drop some on the chat, or click **📎**. They wait above the box until you
press **Send**, and go with your text as one message. The lead gets them, or the Goober that asked you.

- **Images** (png, jpeg, webp, gif; 8 MB each, 6 in a message): Goobers that can see get the image itself.
- **Text and code files** (any UTF-8 text: `.py`, `.md`, `.csv`, …; 200 kB each, 20 files and 1 MB in a task): Goobers read them as
  `task-context/<name>`. They are kept outside the repository until you delete the task, and a new file with the same name replaces
  the old one. Reading one counts as [reading a stranger's text](security.html#reading), since you may have got it from someone.

Other files, such as PDFs and zip files, are refused with a message.

### Questions and approvals {#run-approvals}

- **❓ asks you**: a Goober needs something only you know. Your next message in the task goes to it.
- **wants to run**: a command waiting for your OK ([running commands](concepts.html#running)). **✓ Allow once**,
  **✓ Allow everything in this task** (this one, the others waiting and all that follow, until the task ends; `/allow all` does the
  same; a new site still asks, and this button on such a question allows that site for the task too), **✓ Always allow…** (edit the pattern, e.g. `npm test` or `pytest*`), or **✗ Deny**. Output shows up as ▶ lines. When it
  says "and let it reach example.com", you also allow that [site](concepts.html#sandbox): once, or always. When it says what the task read, see
  [after reading a stranger's text](security.html#reading).
- **The ring** shows how long the question waits. After that it counts as a no, and the Goober goes on ([details](security.html#questions)).

### Messaging {#messaging}

- In a task: your message goes to its **lead** as a follow-up (and reopens a finished task), or to the Goober that asked
  you a question.
- `@NAME message` talks to one Goober directly, outside the task {#direct-messages}.
- With no task selected, the chat shows all swarm activity and your message starts a new task.

### Chat commands {#chat-commands}

Type `/` or `+` to see them:

| Command | What it does |
|---|---|
| `+ text` | add a subtask; the orchestrator picks who does it |
| `+ @NAME text` | add a subtask for one Goober |
| `/retry s3` | redo subtask s3 (with someone else) |
| `/retry` | hand the task to a different lead |
| `/pause` · `/resume` | switch the task off / on |
| `/cancel` · `/delete` | cancel / delete the task |
| `/mode off` · `/mode ask` · `/mode all` | [running commands](concepts.html#running): off, ask me, allow all |
| `/allow all` | allow everything in this task until it ends, also the questions waiting now |
| `/allow pattern` | always allow commands like this, e.g. `/allow npm test*` |
| `/settings` | open the settings |
| `/clone owner/repo [branch]` | clone a repo and make the swarm work in it ([GitHub & repos](#git)) |
| `/repo name` · `/repo` | switch the active repo · open the GitHub dialog |
| `/push message` | commit and push the active repo |
| `/help` | list the commands |

## Goobers tab (the Goober-dex) {#terminals-tab}

A dex entry per Goober, Pokédex style. The red header shows how many are ready and has a search box (name, talent,
model), filters (ready, working, needs sign-in, sees) and sorting (reliability, speed, fuel, experience). The tab
itself shows ready/total. Each entry has:

- **number, avatar and colour**: the same everywhere in the app;
- **types**: its CLI and model, **👁 sees** if it passed the [vision check](concepts.html#talents), 🔍 if the
  provider logs prompts (its prompts are [scrubbed](gooberverse.html#privacy) first: secrets, emails and user names
  go out as placeholders), **● session** if it keeps one conversation across turns;
- **mood**: 😄 happy, 🤩 thriving, 🏃 working on a task (it says which), 🔎 busy with a background check or bid, ⌨️ chatting in its terminal, 😟 struggling (recent failures),
  🤕 benched, 😵 exhausted (rate-limited, with the time until it's back), 🔒 locked out (needs signing in),
  🥚 not hatched (CLI not installed) or untested;
- **talents** in its own words (from the talent probe), and what it worked on recently (👑 led, 🔧 helped,
  🔍 reviewed, 🗣 chatted in); click one to open that task;
- **stats**: reliability (parts done vs. blocked and failed), speed (average seconds per turn), stamina (free-tier
  fuel left, see the [fuel gauge](#fuel-gauge)) and experience (turns taken);
- **used resources**: requests today and this hour, tokens used (when the CLI reports them, like OpenCode and Codex),
  model time, context turns used before it rolls over, and its last 10 results (✓ ⌛ ⛽ 🔑 ✗).

**▶ Terminal** unfolds its **live terminal** (a real Linux terminal, streamed into the page); it opens by itself when
you press Auth, TUI or Shell, or when a Goober starts an interactive session.

### Buttons {#terminal-buttons}

| Button | What it does |
|---|---|
| **▶ Terminal** | show or hide its live terminal |
| **Auth** | runs the CLI's own login in this terminal ([signing in](#auth)) |
| **TUI** | opens the CLI's interactive UI on the *same* conversation the swarm uses (Antigravity & OpenCode Goobers) |
| **Shell** | a bash shell in the workspace |
| **Ping** | health check this Goober: `[READY]` or `[NEEDS_AUTH]` |
| **Kill** | stop whatever it's running (asks first) |
| **Reset** | forget its conversation and reset its turn counter (asks first) |
| **✨ Probe** | re-learn its talents and re-run the vision check |
| **💬 DM** | talk to it directly in the chat |

Above the terminal, its status line shows the state (`IDLE`, `RUNNING`, `INTERACTIVE`, `COOLDOWN`, `ERROR`), turns
used, `⌨ live` while a terminal session is open, and `● session` when a persistent conversation is running.

### Signing in {#auth}

Click **Auth** and follow what the CLI prints. The input box under the terminal is smart:

- **Device codes**: a **📋 code** button appears next to the 🔗 link; click to copy, then open the link.
- **API keys** you paste are recognised by prefix and saved as the right key (see [keys](configuration.html#keys)).
- **http://localhost:… callback URLs**: if a browser login ends on a localhost page that won't load, paste that URL;
  it's replayed inside the VM where the CLI is listening.
- Anything else is typed into the terminal followed by Enter.

You can also type straight into the terminal. Copy: select text (it's copied), or Ctrl+C with a selection; Ctrl+C
without one interrupts. Ctrl+Shift+C / Ctrl+Shift+V always copy / paste. Each Goober's sign-in steps are on
[The Goobers](goobers.html).

### Keys & models {#keys}

Save API keys (or `<NAME>_MODEL` overrides) into the VM. Values are masked once saved; an empty value deletes the
key. See [Configuration](configuration.html#keys).

### Swarm tools {#swarm-buttons}

Folded under **🧰 Swarm tools** at the top of the Goobers tab:

- **DM**: message one Goober directly.
- **Ping all** {#health-check}: ping every installed Goober and update `[READY]` / `[NEEDS_AUTH]`.
- **Probe all** {#probe-talents}: ask each ready Goober for its strengths and re-run the vision check now (the
  orchestrator also does this by itself, gently, in the background).

## Scout tab {#scout-tab}

Scout looks for new free models, and suggests Goobers that could run on them. **🔎 Scan catalogue now** reads OpenRouter's public list; it sends
no key and nothing of yours. Each find waits under **Candidate review** until you **approve** or **reject** it. An approved one joins the
Goobers the next time the orchestrator starts. Nothing is installed, and the prices and abilities in the list aren't checked, so **Ping** the
new Goober before you count on it.

Scheduled scans are off until you switch them on here: hourly, daily or weekly, with a limit on models and time. The mode says what a scan may do:
only report, suggest candidates (the default), or approve those that pass the strict checks by itself, marked `[EXPERIMENTAL]`. Details:
[Goober Scout](providers.html#scout).

## GitHub & repos {#git}

The **🐙 GitHub** button in the header (it shows your GitHub name and the active repo once set) opens:

- **Sign in to GitHub**: runs `gh auth login` in the background (no terminal, no browser) and shows the one-time code
  and the `github.com/login/device` link right in the dialog. Copy the code (📋), open the link, enter it, approve. After
  that, git uses the same login (`gh auth setup-git`), so the swarm can clone your private repos and push. Public repos
  clone without signing in.
- **Clone a repo**: `owner/repo`, `github.com/owner/repo` or any `https://` URL, optionally a branch. The repo lands
  in the workspace, becomes the **active repo** (where Goobers read and write files, for every task) and gets a branch
  `ai-goober-swarm`. Cloning a repo that's already there switches to it and pulls.
- **Repos in the workspace**: switch the active repo with one click (or back to the plain workspace). The choice
  survives restarts.
- **Commit & Push**: commits everything in the active repo and pushes the `ai-goober-swarm` branch.

From the chat: `/clone owner/repo [branch]`, `/repo name` (alone: open this dialog) and `/push message`. Goobers can
clone too, with [`goober_git (clone)`](protocol.html); that follows your [run mode](concepts.html#running): off
refuses, *ask me* shows an approval card, *allow all* (or an allowlisted `git clone …` pattern) just clones.

Goobers can also bring their branch up to date and propose it:

- `goober_git (sync)` rebases the current branch onto where it will be merged (for a fork, the original repo's default
  branch) and pushes it. On a conflict nothing changes and the Goober is told which files clash.
- `goober_git (pr, title|description)` pushes the branch and opens a pull request: from a fork into the original repo, else
  into the repo's default branch. It follows your run mode like cloning, so in *ask me* you approve each one. The
  swarm only opens pull requests; merging is yours.

- `goober_git (issue, 47)` reads a GitHub issue of the active repo with its comments; `goober_git (comment, 47|text)` comments on
  an issue or pull request of Goober Swarm itself (on anyone else's repo the Goober asks you to post it).

**Each work task gets its own checkout.** When a task starts on a git repo, the swarm makes a git worktree for it
(`workspace/goober-tasks/<task id>`) on its own branch `goober/<task id>`, from the latest default branch. Tasks
running at once no longer see each other's half-done files or commit them. A finished task's worktree is removed
when nothing in it is left uncommitted; its branch stays.

**Finished work reaches a pull request.** When the lead says `goober_done` and the task's work isn't pushed yet, the
`goober_done` is held once with a reminder to `goober_git (commit)`; the next `goober_done` makes the swarm commit it itself (through
the same gate), and the pull request link goes into the task's result.

New repos get a commit author: the connected GitHub account, with its private noreply address.

**Goober Swarm's own repo is different: gated branches.** Cloned, it starts on `main` (no `ai-goober-swarm` branch).
`goober_git (commit)` (and the `git_push_changes` MCP tool) moves the work to the task's branch `goober/<task id>`, commits,
rebases onto `origin/main`, checks the exact commit out in a fresh temporary clone, runs `compileall` and the full
unit suite there and, only if that passes, pushes the branch and opens a pull request for you to review. A Goober
never pushes `main`. `goober_git (pr)` shows the pull request and `goober_git (sync)` rebases without pushing. See
[self-development](development.html#selfdev).
