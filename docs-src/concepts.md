## Tasks {#tasks}

A **task** is a goal you give the swarm: "add a /health endpoint with tests", "fix the flaky login test". Every task
has a status:

| Status | Meaning |
|---|---|
| `RUNNING` | Goobers are working on it. |
| `PAUSED` | Switched off by you (or by a restart). Nothing runs; messages wait. |
| `DONE` | The lead finished and reported a summary. |
| `CANCELLED` | You cancelled it. |
| `FAILED` / `BLOCKED` | It couldn't finish (for example, no Goober was able to work on it); the result says why. |

There is no turn limit: a task runs until the lead reports it done or you stop it (**Cancel**, **⏸ Pause**, or the swarm
switch). If the lead keeps answering without making tool calls, another Goober takes over as lead; if none is free, the task pauses
until you resume it. The progress bar shows how many of its parts have finished.

## Choosing who works {#choosing}

You never have to assign work: **the orchestrator decides**, for the lead of a task and for every part of it.

1. **Shortlist.** Ready Goobers are scored on how well their [talents](#talents) match the text, their **track
   record** (parts done vs. blocked, failed turns), whether they're idle, and how loaded their provider is. At most two
   per provider make the list, so one rate limit can't sink a round. Goobers that failed three times in a row sit on
   the bench until a health ping shows they've recovered.
2. **Bidding** (setting *Bidding: ask candidates*). The shortlist is asked, in parallel, to score 0–10 how well they
   fit each part. The round ends after {{bid_timeout}}s, or earlier once enough bids are in.
3. **Pick.** Score = 0.6 × bid + 0.4 × shortlist score. Each part goes to the best free Goober. A 🗳 line in the chat
   shows the scores.

With *Quick* bidding, step 2 is skipped (faster, no extra requests). You can still pick the lead yourself in the
new-task box.

## The lead {#lead}

The lead **plans, delegates, reviews and integrates**; its teammates do most of the building, in parallel. It orients
quickly, makes a plan and hands each sizeable part to a teammate with `goober_split` (see [Parallel parts](#parallel)). It
builds alone only when the whole goal is small (a file or two), plus the glue: integrating parts, fixes after review,
the commit and pull request. Its prompt names the teammates who are free right now.

Two budgets keep it that way, and both are lifted when no other Goober is available:

- **Reading.** It reads at most {{lead_read_budget}} files in a task (re-reading them, and the files the task changed,
  is free, and so are paths that don't exist; printing files with `cat`, `sed -n`, `nl` or `head` in `goober_run` counts too). A goal that needs many files read,
  like a review, an audit or "go through the code", gets its reading split: each part is a group of files plus what to
  look for, helpers read in parallel and report their findings, and the lead combines them.
- **Building.** It changes at most {{lead_write_budget}} files of its own. Files it already changed, and files its parts
  changed, are free: fixing and integrating them is its job. Past the budget, its writes are refused with a hint to
  `goober_split` the rest.

**Turns have a time limit** (about {{turn_minutes}} minutes; a Goober that goes quiet for {{turn_idle}}s is cut off
sooner). A turn that runs out of time isn't thrown away: the complete steps in it (finished `goober_write`/`goober_edit` blocks,
`goober_split`s, reads) are applied, and the Goober is told to keep its turns short and carry on. A half-written file is never
written, and a `goober_done`, `goober_ask` or `goober_git` from a cut-off turn is ignored. After {{max_salvage}} such turns in a task, or
when a turn produced nothing usable, another Goober takes over. A new lead is told it is taking over, which parts are
still running (their reports now come to it) and to build on what is in the repo rather than start again.

If nobody can be chosen, the first ready Goober in this order leads:

{{lead_order}}

## Parallel parts {#parallel}

When the goal has sizeable, *genuinely independent* parts (separate files or modules), the lead describes each with
`goober_split` — a brief plus the files the part owns. The orchestrator runs **one** bid round for the batch and gives each part to the best-suited free
Goober; they all start **at the same time** (every Goober has its own queue and worker). `goober_to` is the override for "this one, specifically": a name and a brief. One Goober handles one turn at a time, and providers that share one free pool
get at most a couple of turns at once.

## Talents {#talents}

Every Goober has a built-in description. Once it's ready, the orchestrator also asks it for its strengths (again after
a week) and runs a **vision check**: it shows the Goober an image with a random word and asks what it says. Only
Goobers that answer correctly get screenshots as images (👁 in its [Goober-dex](webapp.html#terminals-tab) entry); the rest get text layout reports.

## Subtasks {#subtasks}

Each part becomes a **subtask** you can follow on the task card:

| Icon | State |
|---|---|
| ○ | queued: waiting for its Goober (or for the orchestrator to choose one) |
| ◐ | running |
| ✓ | done: the helper reported back |
| ✗ | blocked: the helper couldn't do it |
| – | cancelled |

Helpers do exactly their part and report `goober_done` (or `goober_blocked` if they cannot finish) back to the lead. **Helpers can't re-delegate**, which prevents
endless ping-pong. If several reports arrive while the lead is busy, they're merged into one turn. The lead's own
`goober_done` is held back until every part has reported.

You can add parts yourself: type `+ text` in the task's chat (or `+ @NAME text` for one Goober), and redo one with
`/retry s3`. See [chat commands](webapp.html#chat-commands).

## Review before done {#review}

With *Review before done* on, a task that changed files isn't finished when the lead says so: a **second Goober**
(chosen the same way) reads the changed files, runs the tests, fixes clear bugs and answers `APPROVED` or
`CHANGES NEEDED`. Changes go back to the lead; approval finishes the task.

## Seeing the work {#seeing}

Goobers can look at what they build. `goober_shot` opens a page in the VM's headless Chrome: a file from the repo, or a dev
server they started with `goober_serve`. It can click, type, scroll, and record a few frames of an animation. Then:

- **you** see the screenshots in the chat, as they happen, with any problems found;
- **every Goober** gets a text *layout report*: the page's elements with position, size, font and colour, plus
  problems like horizontal overflow, low contrast, tiny tap targets, broken images, a blank canvas, console errors;
- **Goobers that passed the [vision check](#talents)** also get the images attached to their next turn.

So a Goober can build, look, fix, and look again, while you follow along. Things a Goober *makes* (a chart, an
animated GIF, a video or sound made with ffmpeg) go into the chat with `goober_show`; Goobers that can see get the image, or for
videos and GIFs a 2×2 contact sheet of frames. You can join in: paste or drop a screenshot
or mockup into the chat, and the lead gets it. The **🎨 Design loop** template asks for exactly this cycle.

Why not send images as base64 text? A screenshot is about 100,000 characters of base64. That would blow the context
of text-only models, and models only "see" images their CLI attaches as images. So images go in as files: through the
CLI's own attach option (OpenCode, Kilo, Codex, Copilot) or as a path the CLI opens itself. The vision check decides
who gets them.

## Running commands {#running}

`goober_run` runs a shell command in the active repository (for at most 3 minutes), `goober_job` one that takes longer, and
`goober_serve` starts a background dev server. What's allowed is
**your** choice (setting *Running commands*):

| Mode | What happens |
|---|---|
| ⛔ Off | Goobers can't run commands; they're told to do without. |
| ✋ Ask me | Read-only commands and your allowlist run directly; anything else waits for your **Allow once / Always allow / Deny**, or [a Goober judges it](security.html#questions). |
| ⚠ Allow everything | Every command runs without asking. In the sandbox, a site that isn't on your list still asks, and so does a task that has [read a stranger's text](security.html#reading). |

A **job** (`goober_job`) runs in the background for up to 24 hours: a long download, build or test. It follows the same rules as a
command: your run setting, the sandbox and its sites. It needs the sandbox to be on. The task shows each job with its last line of
output and a **Stop** button. A job works on its own copy of the project. When it ends or you stop it, the files it changed come
back, up to 16 MB each and 128 MB in all; bigger ones are lost, and the Goober is told so. An update of the app doesn't stop it, a
restart of the VM does, and so does the end of its task. Pausing the task doesn't. At most two run at once in a task.

Whatever the mode, every result a Goober gets back (command output, files, pages) is checked for your own secrets
first: saved API keys and the CLIs' logins. A plain copy is replaced by `‹withheld›`; one in disguise (reversed,
base64, in pieces) withholds the whole result. So even a Goober that runs `cat` on a key file can't send your keys
to its model provider. The check covers the usual shapes, not every possible encoding.

### Where they run: the sandbox {#sandbox}

On a new install every command runs in the **sandbox**: as a separate user, on a copy of the repo, without your AI logins,
saved keys, `.git` or `.env` files. Changed files are copied back when the command ends. The repo's tests before a push run
there too. If the sandbox isn't working, commands fail; they never run outside it instead.

A command has **no internet** unless it needs it:

- **Package managers** (`npm`, `pip`, `cargo`, `go` and others) reach their registries without asking.
- **Any other site** has to be named by the Goober, and you are asked: **Allow once**, **Always allow** or **Deny**. This
  also holds when every command is allowed. If the Goober didn't name it, the command can't reach the site, and the app
  [asks you afterwards](security.html#sites).
- Your list is in Settings → *Sites commands may reach*: `example.com`, `*.example.com`, or `*` for all of the internet.

A swarm from before the sandbox was the default isn't changed by an update: the web app asks once. You can switch in
Settings → *Where commands run*. Outside the sandbox a command runs as `aiuser`, who can read your AI logins, saved keys and
browser data, and reach any site: do that only with code you trust. The Goobers' own CLIs run as `aiuser` either way. More
in [the command sandbox](command-sandbox.html).

**Always allow** adds a pattern to the allowlist, like `pytest*` or `npm test`. A wildcard pattern never matches a
command that chains others (`;`, `&&`, `|`, `$(...)`...), so `pytest*` can't be abused as `pytest; curl ...`.
Waiting for you doesn't block the rest of the swarm.

In *Ask me*, **read-only commands never ask**: `git status/log/diff/show/branch/blame`, `ls`, `wc`, `grep`, `rg`,
`find` (without `-exec`/`-delete`), `cat`/`head`/`tail`/`nl`, `sed -n '10,40p'`, `sort`, `uniq`, `diff`, `jq`, and
syntax checks (`python3 -m py_compile`, `node --check`), chained with `&&`, `;` or `|`. They only count if every path stays
in the repo, nothing is redirected or substituted, and nothing reaches the swarm's hidden files (`.env`, the database,
`.goober/`). In the [sandbox](#sandbox) they may look outside the repo and throw output away (`2>/dev/null`), since nothing of yours is there.
Anything else (installing, running tests or code, the network, writing) still asks.

## Policy system {#policy}

The policy system is **additive and observational/log-only**. It does **not** block, abort or replace any action:
your chosen *Running commands* mode (`ask`, `all`, `off`) still decides what runs, and a policy status never overrides
it. Every built-in tool (`goober_run`, `goober_serve`, `goober_fetch`, `goober_web`, `goober_shot`, `goober_git:*`) has a **manifest**: its name, a
description, the argument types it accepts, and a note that the check is observational only.

`check(tool, args, context)` looks the tool up and returns an observational status. It **denies by default**: an
unknown tool is `unknown`, and a known tool with no matching approval is `pending`; nothing is auto-allowed.

An **approval** is bound to a canonical hash of the exact tool and arguments, so changing the arguments invalidates
it. It has an expiry and is single-use: once a check consumes it, replaying the same action is refused.

Every check is appended as JSONL to `~/.config/goober/policy.jsonl` in the VM (`GOOBER_POLICY_LOG` overrides it) (including a check that consumes an approval),
each line redacted with the same [secret scrubber](#running) as command output. Granting an approval itself only
registers it in memory; the log records what the swarm attempted; it is not a security control.

## Rerouting {#rerouting}

Goobers work only through the `goober` MCP server's tool calls (`goober_read`, `goober_edit`, `goober_git`, ...);
`@` tags written as text in a reply do nothing, and the Goober is told so. Goobers also reach each other through
the orchestrator: `goober_consult` asks a teammate a quick question (a second opinion, a check of a plan) and the
answer comes back as the tool's result in the same turn. The teammate answers in a short turn with no tools, and
a task allows 12 such questions.

A helper whose part belongs to someone else can hand it on: `goober_handoff(reason, name="")` passes the part,
the reason and everything the helper did this turn (its tool-call log) to a teammate — the one named, or the best
free one when `name` is left out. `reason` is required. Like `goober_to`, it is deferred: recorded now and applied
when the turn ends, and dropped if the turn runs out of time or fails. The lead gets a one-line notice, and a part
takes at most 2 handoffs, so work can't bounce from Goober to Goober — after that the helper finishes it with
`goober_done` or `goober_blocked`.

A Goober on a free tier with per-minute limits (Groq, OpenRouter `:free`, AI Studio, Workers AI) is paced inside its
turn: each tool call is another request to its model, so the swarm holds a tool result back until the provider's
minute has room, and cuts very large results short. If a turn is still cut off, the steps it already took are passed
on, so the next Goober builds on them.

If a Goober is signed out, rate-limited, times out or returns an error, its message is handed to another ready
Goober, never to one that already failed the same task in the last half hour (up to 6 hand-offs per message). If
nobody can take the lead's message, the task **pauses** instead of failing, and the swarm keeps retrying it by
itself: three quick attempts 15 minutes apart, then with exponential backoff — 1 h, 2 h, 4 h, capped at 6 h — as
long as any usable Goober exists. Attempts stop only at the task's limits (turns, lead changes or wall-clock
minutes), when you cancel the task, or when you pause it yourself. Press ▶ to carry on sooner; a task you paused
yourself stays paused. A Goober that keeps answering without making tool calls is replaced and starts a fresh conversation next
time.

A rate-limited Goober cools down for 15 minutes, or until the provider says its quota resets ("Resets in 124h").
Cooldowns survive restarts.

## Swarm on/off {#swarm-switch}

The big **⏻ SWARM** switch is global. **OFF** immediately stops every running turn and holds all queued work; nothing
is lost. **ON** carries on where it stopped. The setting survives restarts (`{{state_file}}`).

## Pause, resume, cancel {#pause-resume}

Each task has its own **⏸ Pause / ▶ Resume** button. Pause stops that task's running turns and parks its messages; Resume
releases them (or, if nothing was parked, asks the lead to check the current state and continue). **Cancel** ends the
task for good.

## Restarts {#restarts}

If the orchestrator restarts (an edit to its code, a VM reboot), RUNNING tasks whose turn was cut off carry on by
themselves: a line in the chat says so, and each such task gets a "continue" turn — with its existing lead if that
Goober is still usable, otherwise rerouted to a newly elected lead. Parts a helper was working on are sent to it
again, and the lead is asked to check the current state. Tasks you had switched off stay off.

## Follow-ups {#followups}

Typing in a task's chat sends a follow-up to its lead. Sending one to a finished task reopens it. When a Goober asks
you something with `goober_ask`, your next message goes to that Goober instead.

## Demo tasks {#demo}

**🎨 Demo task** asks the swarm to build an animated web page (an aquarium of Goobers, or the theme you type) with a
fixed contract that splits naturally into parallel parts. When it's done, **▶ Open** shows the result. Demos land in
`demos/demo-N/` in the workspace.

## Conversations {#conversation}

**🗣 Conversation** starts an endless group chat between up to four ready Goobers from *different providers*, on the
topic you type or a random one, such as:

{{chat_topics}}

It runs until you switch it off or cancel it. Mention **all the Goobers** (or everyone) in the topic and every ready
Goober joins. Links in the topic are read before the first message, and screenshots of the page go to the Goobers that
can see (you see them in the chat too). Typing "start a conversation…" in the work box offers to start one instead.
You can join in by typing in its chat: the quickest reliable Goober
answers you first, and if you share a link, they all get the rendered page so they can actually talk about it. Each
message costs the speaking Goober a free-tier request.

## Limits {#limits}

{{limits}}
