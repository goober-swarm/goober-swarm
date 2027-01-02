## Repository layout {#layout}

| Path | Contents |
|---|---|
| `orchestrator/main.py` | FastAPI app: web UI, HTTP API, MCP server, terminal websocket |
| `orchestrator/agents.py` | the Goober roster and how each CLI is run (terminals, sessions, auth, health) |
| `orchestrator/protocol.py` | the swarm: queues, leads, subtasks, UCP-1, on/off, demos, conversations |
| `orchestrator/db.py` | SQLite persistence |
| `orchestrator/goober_tools.py` | the tools Goobers work with (`goober_read`, `goober_run`, …) |
| `orchestrator/task_context.py`, `task_library.py` | files and [library pages](mcp.html#library) that come with a task |
| `orchestrator/task_sandbox.py`, `task_runner.py`, `jobs.py` | the [command sandbox](command-sandbox.html) and long jobs |
| `orchestrator/egress.py`, `webguard.py`, `judge.py` | the one way out, questions after reading a stranger's text, and the judge ([security](security.html)) |
| `orchestrator/devices.py`, `static/phone/` | the [phone app](phone-app.html) and who is paired |
| `orchestrator/issue_bridge.py`, `selfdev.py` | [self-development](#selfdev): the issue queue and the push gate |
| `link/` | `goober-link`, the Gooberverse's daemon (Rust) |
| `orchestrator/git_fs.py` | sandboxed workspace file access and git |
| `orchestrator/browser.py`, `shot.js` | `goober_shot` / `goober_fetch`: the VM's headless Chrome via puppeteer-core |
| `orchestrator/static/index.html` | the web app (single file, no build step) |
| `scripts/provision-os.sh` | the image's OS layer: apt packages, gh, Tailscale, Node.js, Chrome, uv (reused between builds) |
| `scripts/provision.sh` | the image's CLI layer: agent CLIs, services, the swarm's root-owned files (rebuilt every build) |
| `packer/` | Packer templates (`os.pkr.hcl` for the OS layer, `ai-vm.pkr.hcl` on top of it) and cloud-init |
| `scripts/appimage/`, `scripts/build_appimage.sh` | the AppImage launcher and its build |
| `scripts/macos/`, `scripts/build_macos_app.sh` | the Mac app, its installer and its build |
| `.github/workflows/appimage.yml` | builds the AppImage, the Mac app and `goober-link`, and publishes them as the only release |
| `.github/workflows/platforms.yml` | tests the arm64 image contents and the macOS host scripts |
| `docs-src/` | prose for these docs (hand-written; the reference parts are read from the code) |

## Hot reload {#hot-reload}

The host's `orchestrator/` folder is mounted into the VM; the service runs uvicorn with `--reload` (polling, because
9p mounts don't deliver file events). Save a file on the host and the orchestrator restarts within a few seconds.
Running tasks [carry on by themselves](concepts.html#restarts), but the turn that was running is redone, so
save in batches while the swarm is busy.

Logs: `./vm.sh ssh journalctl -u ai-orchestrator -f` (key-only; see [the VM](vm-access.html#login)).
The proxy, the firewall and the command sandbox's runner are the exception to hot reload: they run from root-owned copies in the
image, so changing `egress.py`, `task_runner.py` or `scripts/goober-firewall.sh` takes `./vm.sh rebuild`.

## Adding a Goober {#add-goober}

1. Install its CLI in `scripts/provision.sh` (and in the running VM). Put new apt packages in
   `scripts/provision-os.sh`: changing it rebuilds the OS layer on the next `./vm.sh build`.
2. Add an `AgentConfig` to `ROSTER` in `orchestrator/agents.py`. `{prompt}` and `{model}` in commands are substituted.
3. Optionally add it to `LEAD_ORDER` in `orchestrator/protocol.py`.
4. Regenerate the docs.

`AgentConfig` fields:

{{agent_fields}}

## The AppImage {#appimage}

`scripts/build_appimage.sh` packs the git-tracked scripts (no VM images) with a launcher (`scripts/appimage/AppRun`)
into `dist/GooberSwarm-x86_64.AppImage`. It downloads `appimagetool` into `.tools/` the first time. The launcher
copies the scripts to `~/.local/share/goober-swarm`, runs `./vm.sh deps` and `./vm.sh build` in a terminal window
when needed, starts the VM with `./vm.sh up`, opens the app in Chrome/Chromium `--app` mode with its
own profile (falling back to the default browser), and stops the VM when that window closes. `--down` stops the VM,
`--dir` prints the data folder.

Releasing: push a tag (`git tag v2.1.0 && git push origin v2.1.0`) or run the *Release* workflow by hand and type the version. It
builds the AppImage and the Mac app, publishes them, and **deletes every older release**, so
`releases/latest/download/GooberSwarm-x86_64.AppImage` always points at the newest one.

## The Mac app {#macos}

`scripts/build_macos_app.sh` makes `Goober Swarm.app` (`dist/GooberSwarm-macos-arm64.tar.gz`). It runs on an Apple silicon
Mac with macOS 15, Apple's command line tools and `brew install qemu`; the Release workflow has one.

- `scripts/macos/app/main.swift` is the app: the setup screen (`setup.html`), the window with the web app, and starting and
  stopping the VM. It copies the scripts to `~/.local/share/goober-swarm` and does all VM work through `vm.sh`.
- `scripts/macos/bundle_qemu.py` copies QEMU and its libraries out of Homebrew into the app, with their licences and links
  to their source, and signs QEMU for Hypervisor.framework. `vm.sh deps` downloads Packer, pinned by checksum.
- `scripts/macos/install.sh` is published as `install-macos.sh`.

The VM always has the host's architecture: `vm.sh` picks arm64, UEFI and `hvf` on Apple silicon. Host scripts must run
under macOS's bash 3.2, so no `mapfile` or `declare -A`. `GOOBER_ACCEL=tcg` emulates the processor for tests on machines
without virtualization, such as GitHub's Macs, and is far too slow for anything else. So CI does not cover `hvf`: after
changing how the VM starts, try it on a real Mac. The `platforms` workflow, run by hand, lets the app do a whole first start
in emulation and keeps screenshots.

## Regenerating these docs {#docs}

The website lives in its own repo,
[goober-swarm.github.io](https://github.com/goober-swarm/goober-swarm.github.io), published from its `docs/` folder and
seen at [goober.supernihil.party](https://goober.supernihil.party/): the
landing page (`docs/index.html`) is written by hand there; these docs (`docs/docs/`) and the landing page's Goober
gallery are generated from this repo's code and `docs-src/`. The site repo regenerates them by itself every 30
minutes and on demand (its `.github/workflows/docs.yml`: Actions → docs → Run workflow). To do it by hand:

```bash
git clone https://github.com/goober-swarm/goober-swarm.github.io ../goober-swarm.github.io
python3 scripts/gen_docs.py          # write the site's docs/docs/ and gallery
python3 scripts/gen_docs.py --check  # fail if they're out of date
```

`GOOBER_SITE=/path/to/site/docs` points it elsewhere. The generator uses only the Python standard library. Reference sections (roster, API, MCP tools, tags, limits,
commands, ports, keys) are read from the code; prose comes from `docs-src/*.md`.

## Self-development & handover {#selfdev}

Goober Swarm develops itself through gated branches and pull requests: a Goober never pushes `main`, a person
reviews and merges ([CONTRIBUTING.md](https://github.com/goober-swarm/goober-swarm/blob/main/CONTRIBUTING.md),
[AGENTS.md](https://github.com/goober-swarm/goober-swarm/blob/main/AGENTS.md), issue #14). The safety is in four places, plus your
review:

1. **Before the push: the gate** (`orchestrator/selfdev.py`). For this repo, the `goober_git` tool with arg=commit and `git_push_changes`
   commit, rebase onto `origin/main`, clone the exact commit into a fresh temporary folder and run
   `python3 -m compileall -q orchestrator` and the full unit suite there, with a credential-free environment. Only a
   passing commit is pushed, to the task's `goober/<task id>` branch with a pull request; never to `main`. A failure pushes nothing and hands the output back to the Goober.
   Every gated push is written to a ledger (`~/.config/goober/selfdev/pushes.jsonl`). The swarm's clone of this repo
   carries a `pre-push` hook that refuses any other push, so `goober_run git push` doesn't skip the gate by accident. It
   is a speed bump, not a wall (`--no-verify` gets past it): the CI watch below is the backstop.
2. **Work intake: the Project #3 queue** (`orchestrator/issue_bridge.py`, `orchestrator/project_board.py`, *off by default*). GitHub Project #3 in the `goober-swarm` org is the central task queue: an issue must be added to Project #3 to appear in it at all. Ready work follows the board's manual position: the top of the Ready column goes first; drag a card up to make it next. The bridge reads the project's own **Status** field — not issue labels and not GitHub's native issue state — and labels are ownership only (`goober` or `prospect`); a `human-led` issue is never taken. The statuses mean: **Backlog** (never picked up automatically), **Ready** (picked up), **In progress** (claimed), **In review** (completed work waiting for, or returned from, a review), **Blocked** (a blocker is recorded on the issue) and **Done** (finished). Claiming is atomic enough for one bridge: the bridge moves an item from Ready to In progress *before* starting its task, and runs one active bridge task at a time, so two agents do not claim the same item. A `goober` item is code or infrastructure work to implement; a `prospect` item is research — verify the provider's claims against primary sources and document the findings on the issue, with no code push expected. The bridge also picks up **In review** items: for `goober` it reviews the code, tests and pull request without making changes, and for `prospect` it checks the evidence, sources and conclusions. A review returns the item to In review for a person, and that item is not reviewed again until it leaves In review. Intake is free Goobers only, with issue comments carrying the results and commits.
**Multiple target repositories (#232).** The bridge's `target_repos` setting is an explicit comma-separated allowlist of GitHub `owner/repo` slugs. It defaults to `goober-swarm/goober-swarm` for the existing self-development workflow; it never expands to every repository visible to the GitHub token. Project items retain their repository identity, so two repositories may both have issue #12 without colliding. Issue reads, comments and Project Status changes use the item's repository. Each task gets a separate clone under `workspace/.goober/repos/<owner>/<repo>` and a task-owned worktree/branch. The preflight checks write access and provisions each enabled checkout before the bridge can be enabled. Multi-repository intake requires the Project queue; legacy label-only mode (`project_number: 0`) is deliberately restricted to one target repository. For non-swarm repositories, the push gate verifies the checkout origin and `goober/<task id>` branch, rebases against that repository's default branch, checks the diff, runs a recognized existing test suite in a fresh credential-free checkout (without installing dependencies), and opens a PR against that repository's default branch. Code changes with no supported test suite fail closed; documentation-only changes still receive the diff check. The default branch is never pushed directly. Repository instructions (`AGENTS.md` and contribution docs) are loaded from the selected checkout, but cannot override the orchestrator's allowlist, isolation, or push safety rules.

3. **After the push: the CI watch.** A Goober's push is a pull request, so its CI shows there, before anything is merged. While the
   bridge is on, it also watches the CI of every commit on `main`. A red one is reported on one open `human-led` issue, *CI is red on main*,
   which the bridge opens if none is open. What a person merged is never reverted automatically. (Auto-revert is only for commits the gate
   itself put on `main`, which it no longer does.) Commits that start no run (docs-only) are dropped after `ci_wait_minutes`.
4. **Before switching on: the preflight.** Turning the bridge on is refused, with the reasons, unless every check
   passes: `gh` is signed in; it can push to the repo; the run mode is `off` or `all` (with `ask` every command
   waits for a person and unattended tasks stall); a free Goober is ready; and the workspace clone, if there is
   one, is this repo, on `main`, clean and guarded; and git has a credential helper for github.com. Bridge events (picked up, finished, red CI) also go to
   Telegram when it is set up.

5. **Self-filed issues** (`orchestrator/failure_issues.py`, on unless `GOOBER_SELF_ISSUES=0`). When a Goober's turns
   keep going quiet or failing (5 times in 24 hours), or tasks keep pausing because nobody could take over (3 times),
   the swarm opens an issue on this repo labelled `goober:triage`: which Goober, which model, how often and the
   orchestrator's reason, never a task's goal or files. At most 2 a day, one per pattern a week, none while one with
   the same title is open. A person reviews the failure and, if it is actionable engineering work, creates or classifies it as `goober`, adds it to Project #3 and sets its Project Status to **Ready**.

The bridge panel (⚙ Settings → Self-development) also lists the last 20 bridge events, with links to their issues.
Limits and the kill switch live in `~/.config/goober/issue_bridge.json`, the bridge panel in ⚙ Settings, and the
API (`GET /api/selfdev/bridge`, `POST /api/selfdev/bridge/config`, `POST /api/selfdev/bridge/preflight`,
`POST /api/selfdev/bridge/tick`).

### Use the bridge on your own repo {#bridge-own-repo}

The bridge is not tied to Goober Swarm: it can read, work in and write to any repository you allowlist, and it
opens pull requests against that repository's own default branch. Every default keeps the original
`goober-swarm/goober-swarm` setup, so nothing changes until you add a repository.

Set `target_repos` to the explicit list of repositories (it is never inferred from the GitHub token):

- In ⚙ Settings → Self-development, *Allowed target repositories*: comma-separated `owner/repo` values, e.g.
  `alice/app, bob/tools`.
- In `~/.config/goober/issue_bridge.json`: `"target_repos": ["alice/app", "bob/tools"]`.
- Through the API: `POST /api/selfdev/bridge/config` with `{"target_repos": ["alice/app"]}`.

Each value must be a unique `owner/repo` you can push to, and `gh` must be signed in with write access. A
multi-repository setup needs the Project board; with `project_number: 0` (legacy label mode) exactly one target
repository is allowed. For each target the bridge prepares `workspace/.goober/repos/<owner>/<repo>` and a
task-owned worktree, and the preflight provisions and checks them before the bridge can be switched on. For a
non-swarm repository the push gate verifies the checkout origin and task branch, rebases onto that repository's
default branch, runs its existing test suite in a fresh credential-free clone, and opens the pull request against
that default branch (for example `trunk`). Unsupported code test setups fail closed; documentation-only changes
still get the diff check.

Every bridge setting is stored in `~/.config/goober/issue_bridge.json` and returned by
`GET /api/selfdev/bridge`. The Settings panel and `POST /api/selfdev/bridge/config` change the common ones;
`owner_labels`, `skip_label`, `status_columns` and `legacy_status_labels` are edited in the JSON file:

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | `false` | Take eligible `goober` and `prospect` issues whose Project #3 Status is **Ready**, review those **In review**, and watch CI. Setting it to `false` is the kill switch. |
| `project_owner` | `goober-swarm` | The GitHub org (or user) that owns the project board the bridge reads its queue from. |
| `project_number` | `3` | The board's number within that owner (0–1000) — Project #3 by default. An issue not added to this project never appears in the queue. `0` uses the legacy label queue instead, with exactly one target repository. |
| `target_repos` | `["goober-swarm/goober-swarm"]` | Explicit allowlist of repositories the bridge may read, work in, and write to. Unique, lowercase `owner/repo` values; comma-separated in Settings. |
| `owner_labels` | `["goober", "prospect"]` | Exactly two different labels, in order: implementation/agent-owned and research-only. |
| `skip_label` | `human-led` | Issues carrying it are never taken or reviewed. |
| `status_columns` | `Ready`, `In progress`, `In review`, `Blocked`, `Done` | The Project board Status field names for `ready`, `in_progress`, `in_review`, `blocked` and `done`. All five are required and must be different. |
| `legacy_status_labels` | `goober:ready`, `goober:in-progress`, `goober:done`, `goober:blocked` | The status labels for the same four states in legacy label mode (`project_number: 0`). All are required and must be different. |
| `max_tasks_per_day` | 3 | Issues started per UTC day (0–20). |
| `max_task_minutes` | 120 | A task running longer is cancelled and its issue blocked (10–480). |
| `poll_seconds` | 300 | How often the bridge looks (60–3600). |
| `ci_wait_minutes` | 45 | How long to wait for a commit's CI run (5–240). |
| `auto_revert` | `true` | Revert commits whose CI fails; off = only report it. |
| `review` | `true` | Also pick up **In review** items for a reviewer Goober: code, tests and PR for `goober`, evidence/sources/conclusions for `prospect` — no changes. The item returns to In review and is not reviewed again until it leaves that status. |

**The running code doesn't change under a task.** The swarm edits its workspace clone (`/home/aiuser/workspace`),
and the Goobers' file tools can't leave the active repo. The orchestrator runs from the host checkout mounted at
`/mnt/orchestrator`, which moves only when the operator pulls `main` on the host: do that after the commit's CI run
is green. Keep the sandbox on (Settings → *Where commands run*): commands and the gate's tests then run in it.

### Turning it on {#selfdev-on}

1. In the VM: `gh auth login` (an account or token that can push branches, open pull requests and write issues; no admin rights) and
   `gh auth setup-git` (so the gated push can push over https; the preflight checks it), then
   clone `goober-swarm/goober-swarm` once ([GitHub & repos](webapp.html#git)) (that also installs the push guard) and set the run mode to `off`
   (Goobers rely on the gate for tests) or `all` (they also run commands, in the sandbox; one that asks for a new site waits for you).
2. On GitHub: add a ruleset on `main` that blocks force-pushes and deletion (Settings → Rules → Rulesets). It can also require
   pull requests: that is how the swarm delivers its work.
3. Use the *Goober task* issue form, add the issue to Project #3 in the `goober-swarm` org, and set its Project Status to **Ready** only after review. Labels (`goober` or `prospect`) say ownership only; the bridge reads the Project Status, and **Backlog** items are never picked up automatically. Security-critical work is `human-led`.
4. Press *Run checks* in the bridge panel, fix what fails, then switch the bridge on and watch the first few issues.
