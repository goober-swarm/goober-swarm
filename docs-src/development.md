## Repository layout {#layout}

| Path | Contents |
|---|---|
| `orchestrator/main.py` | FastAPI app: web UI, HTTP API, MCP server, terminal websocket |
| `orchestrator/agents.py` | the Goober roster and how each CLI is run (terminals, sessions, auth, health) |
| `orchestrator/protocol.py` | the swarm: queues, leads, subtasks, UCP-1, on/off, demos, conversations |
| `orchestrator/db.py` | SQLite persistence |
| `orchestrator/git_fs.py` | sandboxed workspace file access and git |
| `orchestrator/browser.py`, `shot.js` | `goober_shot` / `goober_fetch`: the VM's headless Chrome via puppeteer-core |
| `orchestrator/static/index.html` | the web app (single file, no build step) |
| `scripts/provision-os.sh` | the image's OS layer: apt packages, gh, Tailscale, Node.js, Chrome, uv (reused between builds) |
| `scripts/provision.sh` | the image's CLI layer: agent CLIs, services, the swarm's root-owned files (rebuilt every build) |
| `packer/` | Packer templates (`os.pkr.hcl` for the OS layer, `ai-vm.pkr.hcl` on top of it) and cloud-init |
| `scripts/appimage/`, `scripts/build_appimage.sh` | the AppImage launcher and its build |
| `.github/workflows/appimage.yml` | builds the AppImage and publishes it as the only release |
| `docs-src/` | prose for these docs (hand-written; the reference parts are read from the code) |

## Hot reload {#hot-reload}

The host's `orchestrator/` folder is mounted into the VM; the service runs uvicorn with `--reload` (polling, because
9p mounts don't deliver file events). Save a file on the host and the orchestrator restarts within a few seconds.
Running tasks [carry on by themselves](concepts.html#restarts), but the turn that was running is redone, so
save in batches while the swarm is busy.

Logs: `./vm.sh ssh journalctl -u ai-orchestrator -f` (key-only; see [the VM](vm-access.html#login)).
The egress proxy is the exception to hot reload: it runs from a root-owned copy in the image, so changing
`egress.py` takes `./vm.sh rebuild`.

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
when needed, starts the VM with `GOOBER_HEADLESS=1 ./vm.sh up`, opens the app in Chrome/Chromium `--app` mode with its
own profile (falling back to the default browser), and stops the VM when that window closes. `--down` stops the VM,
`--dir` prints the data folder.

Releasing: push a tag (`git tag v2.1.0 && git push origin v2.1.0`) or run the *AppImage release* workflow by hand. It
builds the AppImage, publishes it, and **deletes every older release**, so
`releases/latest/download/GooberSwarm-x86_64.AppImage` always points at the newest one.

## Regenerating these docs {#docs}

The website lives in its own repo,
[goober-swarm.github.io](https://github.com/goober-swarm/goober-swarm.github.io), served from its `docs/` folder: the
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
   carries a `pre-push` hook that refuses any other push, so `@RUN git push` doesn't skip the gate by accident. It
   is a speed bump, not a wall (`--no-verify` gets past it): the CI watch below is the backstop.
2. **Work intake: native Status issue bridge** (`orchestrator/issue_bridge.py`, *off by default*). The intended convention is an open `goober` issue with native Status `Todo`, never a `prospect` or `human-led` issue. The bridge uses native Status throughout: only open `goober` + `Todo` issues authored by a repository writer are eligible; `prospect` and `human-led` are excluded. REST does not expose the actor of native Status changes, so writer authorship is the authorization guard. Pickup sets `In progress`, a branch PR sets `In review`, completion sets `Done`, and blocked/error returns to `Backlog` with the special-purpose `blocked` marker. The bridge fails closed if native Status cannot be read or verified after a write.
3. **After the push: the CI watch.** While the bridge is on, it watches the `tests` run of every commit on `main`,
   gated or not. A red gated push is reverted with new commits made in a fresh clone (and gated like any push), and
   its issue moves to native Status `Backlog` with the special-purpose `blocked` marker. A red commit that did not go through the gate (a person's, or an ungated
   push) is never reverted automatically: it is reported on one open `human-led` issue, *CI is red on main*, which
   the bridge opens if none is open. Commits that start no run (docs-only) are dropped after `ci_wait_minutes`.
4. **Before switching on: the preflight.** Turning the bridge on is refused, with the reasons, unless every check
   passes: `gh` is signed in; it can push to the repo; the run mode is `off` or `all` (with `ask` every command
   waits for a person and unattended tasks stall); a free Goober is ready; and the workspace clone, if there is
   one, is this repo, on `main`, clean and guarded; and git has a credential helper for github.com. Bridge events (picked up, finished, red CI) also go to
   Telegram when it is set up.

5. **Self-filed issues** (`orchestrator/failure_issues.py`, on unless `GOOBER_SELF_ISSUES=0`). When a Goober's turns
   keep going quiet or failing (5 times in 24 hours), or tasks keep pausing because nobody could take over (3 times),
   the swarm opens an issue on this repo with the `goober` umbrella and native Status `Backlog`: which Goober, which model, how often and the
   orchestrator's reason, never a task's goal or files. At most 2 a day, one per pattern a week, none while one with
   the same title is open. Self-filed issues use the `goober` umbrella and default to native Status `Backlog`; they are never auto-ready. A person reviews the failure and sets Status `Todo` only when actionable engineering work is ready.

The bridge panel (⚙ Settings → Self-development) also lists the last 20 bridge events, with links to their issues.
Limits and the kill switch live in `~/.config/goober/issue_bridge.json`, the bridge panel in ⚙ Settings, and the
API (`GET /api/selfdev/bridge`, `POST /api/selfdev/bridge/config`, `POST /api/selfdev/bridge/preflight`,
`POST /api/selfdev/bridge/tick`):

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | `false` | Take eligible open `goober` issues with native Status `Todo` and watch CI. Preflight requires the native Status API; there is no lifecycle-label fallback. Setting it to `false` is the kill switch. |
| `max_tasks_per_day` | 3 | Issues started per UTC day (0–20). |
| `max_task_minutes` | 120 | A task running longer is cancelled and its issue returns to `Backlog` with the `blocked` marker (10–480). |
| `poll_seconds` | 300 | How often the bridge looks (60–3600). |
| `ci_wait_minutes` | 45 | How long to wait for a commit's CI run (5–240). |
| `auto_revert` | `true` | Revert commits whose CI fails; off = only report it. |
| `review` | `true` | A reviewer Goober reads every landed change. |

**The running code doesn't change under a task.** The swarm edits its workspace clone (`/home/aiuser/workspace`),
and the Goobers' file tools can't leave the active repo. The orchestrator runs from the host checkout mounted at
`/mnt/orchestrator`, which moves only when the operator pulls `main` on the host: do that after the commit's CI run
is green. One caveat: `goober_run` commands are not sandboxed yet (#33), so keep the bridge to this trusted repo.

### Turning it on {#selfdev-on}

1. In the VM: `gh auth login` (an account or token that can push to `main` and write issues; no admin rights) and
   `gh auth setup-git` (so the gated push and the auto-revert can push over https; the preflight checks it), then
   `@GIT:CLONE:goober-swarm/goober-swarm` once (that also installs the push guard) and set the run mode to `off`
   (Goobers rely on the gate for tests) or `all` (they also run commands, unsandboxed).
2. On GitHub: add a ruleset on `main` that blocks force-pushes and deletion (Settings → Rules → Rulesets). It must
   not require pull requests, or the swarm cannot push.
3. Use the *Goober task* issue form. Set native Status `Todo` only after review. The bridge uses native Status and has no lifecycle-label fallback. If the Status API is unavailable, preflight refuses to enable it. Security-critical work is `human-led`.
4. Press *Run checks* in the bridge panel, fix what fails, then switch the bridge on and watch the first few issues.
