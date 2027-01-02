"""Self-development: the swarm working on its own repository, through gated branches and pull requests (#14).

A Goober never pushes to `main`. @GIT:COMMIT commits on the task's own branch (`goober/<task id>`), rebases it onto
origin/main, and runs the gate: the exact commit is checked out in a fresh clone and must pass `compileall` and the
full unit suite there. Only then is the branch pushed (never `main`, and force only with a lease on the swarm's own
`goober/` branch after a rebase) and a pull request opened (or updated) for a person to review and merge. Every
gated push is recorded in a small ledger (H6).

The self repo is identified by its GitHub slug (GOOBER_SELF_REPO, default goober-swarm/goober-swarm). Work on it
happens in the swarm's workspace clone, never in the hot-reloaded orchestrator mount (H4). That clone carries a
`pre-push` hook that refuses every push except the gated one (#38, N3): a speed bump against `@RUN git push`, not a
wall (`--no-verify` gets past it); branch protection on `main` is the real wall.
"""
import json, os, re, shutil, subprocess, sys, tempfile, time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import task_sandbox

SELF_REPO = os.environ.get("GOOBER_SELF_REPO", "goober-swarm/goober-swarm").strip().lower()
STATE_DIR = Path(os.environ.get("GOOBER_SELFDEV_DIR", str(Path.home() / ".config" / "goober" / "selfdev")))
LEDGER = "pushes.jsonl"
GATE_TIMEOUT = 900          # seconds for the whole gate (clone + compile + tests)
TAIL = 1500                 # characters of failing output handed back to the Goober
GUARD_MARK = "goober-swarm-guard"
GUARD = ("#!/bin/sh\n# " + GUARD_MARK + " (issue #38): every push from this clone must pass the gate.\n"
         "echo 'Goober Swarm: plain git push is refused here. Use @GIT:COMMIT:message: it tests the exact commit in a "
         "fresh clone and, only if it passes, pushes your task branch and opens a pull request (AGENTS.md).' >&2\n"
         "exit 1\n")
NO_HOOKS = ["-c", "core.hooksPath=/dev/null"]      # the gated push itself skips the guard
PROTECTED = ("main", "master")
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_SLUG = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


def slug_of(origin_url: str) -> str:
    m = _SLUG.search((origin_url or "").strip())
    return m.group(1).lower() if m else ""


def is_self_repo(origin_url: str) -> bool:
    return bool(SELF_REPO) and slug_of(origin_url) == SELF_REPO


@dataclass
class GateResult:
    ok: bool
    step: str               # clone | compile | tests | passed
    detail: str = ""
    seconds: float = 0.0


def _gate_env(home: str) -> dict:
    """A small, credential-free environment: the suite needs no keys, services or network. It still names the Rust
    toolchain (rustup's cargo can't pick a version without RUSTUP_HOME) and Cargo's shared caches outside the image."""
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": home, "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0",
            "RUSTUP_HOME": os.environ.get("RUSTUP_HOME", "/usr/local/rustup"),
            "CARGO_HOME": os.environ.get("GOOBER_CARGO_HOME", "/var/cache/goober/cargo"),
            "CARGO_TARGET_DIR": os.environ.get("GOOBER_CARGO_TARGET_DIR", "/var/cache/goober/cargo-target")}


def run_gate(repo: Path, sha: str, timeout: int = GATE_TIMEOUT, run: Callable = subprocess.run,
             python: str = sys.executable, sandbox: Optional[task_sandbox.Client] = None) -> GateResult:
    """Check out `sha` of `repo` in a fresh temporary clone and run compileall + the full unit suite there.
    Fails closed: any error, timeout or non-zero exit is a failed gate. With `sandbox`, the commit's own code runs only
    there (#349); without a working sandbox the gate then fails."""
    t0 = time.time()
    tmp = Path(tempfile.mkdtemp(prefix="goober-gate-"))
    src, home = tmp / "src", tmp / "home"
    home.mkdir()
    env = _gate_env(str(home))
    box = task_sandbox.GateBox(sandbox, src, SELF_REPO) if sandbox else None
    code = box.run if box else run      # what runs the commit's code; `run` alone only makes the clone
    if box: python = "python3"          # the sandbox's own

    def step(name: str, cmd: List[str], cwd: Path) -> Optional[GateResult]:
        left = timeout - (time.time() - t0)
        if left <= 0: return GateResult(False, name, f"gate timed out after {timeout}s", time.time() - t0)
        try:
            p = (run if name == "clone" else code)(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=left)
        except subprocess.TimeoutExpired:
            return GateResult(False, name, f"gate timed out after {timeout}s", time.time() - t0)
        except OSError as e:
            return GateResult(False, name, f"could not run {cmd[0]}: {e}", time.time() - t0)
        if p.returncode != 0 and name == "clone":   # a git or network hiccup: try once more before failing (#303)
            time.sleep(2)
            left = timeout - (time.time() - t0)
            if left > 0:
                if cmd[1] == "clone": shutil.rmtree(src, ignore_errors=True)
                try: p = run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=left)
                except (subprocess.TimeoutExpired, OSError): pass
            if p.returncode != 0:
                return GateResult(False, name, "Couldn't make the gate's clone (a git or network problem, not a test "
                                  "failure; the code was not tested): " +
                                  ((p.stdout or "") + "\n" + (p.stderr or "")).strip()[-TAIL:], time.time() - t0)
        if p.returncode != 0:
            return GateResult(False, name, ((p.stdout or "") + "\n" + (p.stderr or "")).strip()[-TAIL:], time.time() - t0)
        return None

    try:
        for name, cmd, cwd in (
                ("clone", ["git", "clone", "--quiet", "--no-local", "--no-checkout", str(Path(repo).resolve()), str(src)], tmp),
                ("clone", ["git", "-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", sha], src),
                ("compile", [python, "-m", "compileall", "-q", "orchestrator"], src),
                ("tests", [python, "-m", "unittest", "discover", "-s", "orchestrator/tests"], src)):
            if cwd == src and not src.is_dir():
                return GateResult(False, "clone", "clone produced no checkout", time.time() - t0)
            if failed := step(name, cmd, cwd): return failed
        # Determine whether this commit touches link/
        changed = ""
        try:
            p = run(["git", "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", sha],
                    cwd=str(src), env=env, capture_output=True, text=True, timeout=30)
            if p.returncode == 0:
                changed = p.stdout or ""
        except (OSError, subprocess.TimeoutExpired):
            changed = ""
        link_changed = any(line.strip().startswith("link/") or line.strip() == "link"
                           for line in changed.splitlines())

        if link_changed:
            cargo_env = env   # _gate_env already names the toolchain and Cargo's caches
            try:
                cp = code(["cargo", "--version"], cwd=str(src / "link"), env=cargo_env, capture_output=True, text=True, timeout=30)
                if cp.returncode != 0:
                    return GateResult(False, "cargo", "cargo is required to gate link/ changes but is missing or broken", time.time() - t0)
            except OSError as e:
                return GateResult(False, "cargo", f"cargo is required to gate link/ changes but is missing: {e}", time.time() - t0)
            left = timeout - (time.time() - t0)
            if left <= 0:
                return GateResult(False, "cargo", f"gate timed out after {timeout}s", time.time() - t0)
            try:
                p = code(["cargo", "test", "--locked"], cwd=str(src / "link"), env=cargo_env,
                        capture_output=True, text=True, timeout=left)
            except subprocess.TimeoutExpired:
                return GateResult(False, "cargo", f"gate timed out after {timeout}s", time.time() - t0)
            except OSError as e:
                return GateResult(False, "cargo", f"could not run cargo: {e}", time.time() - t0)
            if p.returncode != 0:
                return GateResult(False, "cargo", ((p.stdout or "") + "\n" + (p.stderr or "")).strip()[-TAIL:], time.time() - t0)

        return GateResult(True, "passed", "", time.time() - t0)
    finally:
        if box: box.close()
        shutil.rmtree(tmp, ignore_errors=True)


def install_guard(repo: Path) -> bool:
    """Put the refusing pre-push hook into `repo` (idempotent). False if it could not be written."""
    hook = Path(repo) / ".git" / "hooks" / "pre-push"
    try:
        if not hook.is_file() or hook.read_text(encoding="utf-8") != GUARD:
            hook.parent.mkdir(parents=True, exist_ok=True)
            hook.write_text(GUARD, encoding="utf-8")
        hook.chmod(0o755)
        return True
    except OSError:
        return False


def guard_installed(repo: Path) -> bool:
    hook = Path(repo) / ".git" / "hooks" / "pre-push"
    try: return GUARD_MARK in hook.read_text(encoding="utf-8") and os.access(hook, os.X_OK)
    except OSError: return False


def clone_checks(workspace: Path, repo: str = "", run: Callable = subprocess.run) -> List[dict]:
    """Preflight a workspace checkout: origin, default branch, cleanliness and push guard. A missing clone is fine;
    target repositories are provisioned by target_repo_checks before their detailed checks run."""
    slug = (repo or SELF_REPO).strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", slug):
        return [{"name": "workspace clone", "ok": False, "detail": f"invalid repository slug: {slug}"}]
    if repo:
        owner, name = slug.split("/", 1)
        d = Path(workspace) / ".goober" / "repos" / owner / name
    else:
        d = Path(workspace) / slug.split("/")[-1]
    if not (d / ".git").is_dir():
        return [{"name": f"workspace {slug}", "ok": True, "detail": f"not cloned yet: {slug}"}]

    def git(*args) -> str:
        try: p = run(["git", *args], cwd=str(d), capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired): return "\0"
        return p.stdout.strip() if p.returncode == 0 else "\0"

    origin = git("remote", "get-url", "origin")
    branch, dirty = git("branch", "--show-current"), git("status", "--porcelain")
    default_ref = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    default = default_ref.removeprefix("origin/") if default_ref.startswith("origin/") else ""
    if not default and slug == SELF_REPO:
        default = "main"
    expected_origin = slug_of(origin) == slug
    branch_check = "on main" if slug == SELF_REPO else "on default branch"
    expected_branch = bool(default) and branch == default
    clone_name = f"workspace {slug}" if repo else "workspace clone"
    return [
        {"name": clone_name, "ok": expected_origin, "detail": f"{d.name}: origin is {slug_of(origin) or 'unknown'}"},
        {"name": branch_check, "ok": expected_branch, "detail": f"branch: {branch if branch != chr(0) else 'unknown'}; default: {default or 'unknown'}"},
        {"name": "clean", "ok": dirty == "", "detail": "no uncommitted changes" if dirty == "" else
         "uncommitted changes (or git failed): a person should look before the swarm works there"},
        {"name": "push guard", "ok": guard_installed(d), "detail": "pre-push hook refuses ungated pushes" if
         guard_installed(d) else "missing: run @GIT:CLONE on it again, or switch on once more after a gated push"},
    ]


def git_push_checks(run: Callable = subprocess.run) -> List[dict]:
    """Preflight: the gated push and the auto-revert use plain `git push` over https to github.com, which works only
    if git has a credential helper for it (normally the signed-in GitHub CLI, via `gh auth setup-git`)."""
    try:
        p = run(["git", "config", "--get-urlmatch", "credential.helper", "https://github.com"],
                capture_output=True, text=True, timeout=10)
        helper = p.stdout.strip() if p.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        helper = ""
    return [{"name": "git can push", "ok": bool(helper),
             "detail": f"credential helper for github.com: {helper.split()[0] if helper else ''}" if helper else
             "git has no credential helper for github.com, so pushes would fail: run `gh auth setup-git` in the VM"}]


# ---------------------------------------------------------------- ledger of gated pushes (read by the bridge, H6)
def record_push(entry: dict, state_dir: Path = None) -> None:
    d = Path(state_dir or STATE_DIR)
    d.mkdir(parents=True, exist_ok=True)
    with open(d / LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")


def read_pushes(state_dir: Path = None, since: float = 0.0) -> List[dict]:
    p = Path(state_dir or STATE_DIR) / LEDGER
    out = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            try: e = json.loads(line)
            except ValueError: continue
            if isinstance(e, dict) and e.get("time", 0) >= since: out.append(e)
    except OSError:
        pass
    return out


# ---------------------------------------------------------------- the gated branch push + pull request (H1)
def task_branch(task_id: str) -> str:
    """The branch a task's work goes to: goober/<task id>."""
    return "goober/" + (_SAFE.sub("-", task_id or "").strip(".-")[:60] or "work")


def gated_push(git: Callable[[list], Tuple[int, str]], repo: Path, msg: str, task_id: str = "",
               gate: Callable = run_gate, state_dir: Path = None,
               pr: Optional[Callable[[str, str], Tuple[bool, str]]] = None, branch: str = "") -> str:
    """Commit everything on the task's branch, rebase onto origin/main, gate the exact commit, push the branch and
    open a pull request. Never pushes main. `git(args)` runs git in `repo` and returns (rc, output); `pr(branch,
    title)` opens or finds the pull request and returns (ok, url or error). Returns a [GIT OK]/[GIT ERROR] report."""
    rc, current = git(["branch", "--show-current"])
    current = current.strip() if rc == 0 else ""
    if not current:
        return "[GIT ERROR] Not on a branch (detached HEAD): `git checkout main`, then @GIT:COMMIT again."
    # a task always pushes its own branch: the shared checkout sat on an old task's branch, whose pull request was
    # merged long ago, and tasks for #54 and #55 pushed there ("Head sha can't be blank", stale pushes, no new PR)
    # `branch`: a task that carries on an existing pull request pushes that PR's goober/ branch (#108: a Goober asked
    # to fix a PR's conflicts could only reach a new branch of its own)
    if not branch.startswith("goober/"):
        branch = task_branch(task_id) if task_id else (current if current.startswith("goober/") else task_branch(""))
    if branch in PROTECTED: return "[GIT ERROR] Refusing to push main: Goobers push only their own goober/ branch."
    if current != branch:   # on main (or a stray branch): move the work, committed or not, onto the task's branch
        rc, _ = git(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"])
        rc, out = git(["checkout", branch] if rc == 0 else ["checkout", "-b", branch])
        if rc != 0: return f"[GIT ERROR] could not switch to {branch}: {out[-400:]}"
    install_guard(repo)
    git(["add", "-A"])
    rc, out = git(["commit", "-m", msg])
    if rc != 0 and "nothing to commit" not in out and "nothing added" not in out:
        return f"[GIT ERROR] commit failed: {out[-400:]}"
    rc, out = git(["fetch", "origin", "main"])
    if rc != 0: return f"[GIT ERROR] fetch origin main: {out[-400:]}"
    _, behind = git(["rev-list", "--count", "HEAD..origin/main"])
    if behind.strip() not in ("", "0"):
        rc, out = git(["rebase", "origin/main"])
        if rc != 0:
            git(["rebase", "--abort"])
            return ("[GIT ERROR] Your commits conflict with newer commits on origin/main; nothing was pushed. "
                    "@GIT:SYNC to rebase and resolve the conflicts, then @GIT:COMMIT again.\n" + out[-400:])
    _, ahead = git(["rev-list", "--count", "origin/main..HEAD"])
    if ahead.strip() in ("", "0"): return "[GIT OK] Nothing to push: main already has everything."
    _, sha = git(["rev-parse", "HEAD"])
    sha = sha.strip()
    _, subjects = git(["log", "--format=%H %s", "origin/main..HEAD"])
    g = gate(repo, sha)
    if not g.ok:
        if g.step == "clone":
            return (f"[GIT ERROR] Pre-push gate failed at 'clone' for {sha[:10]} while making its fresh clone. "
                    "Your change is not at fault: this is a git or network problem in the gate's own clone, so "
                    "compileall and the unit suite never ran and nothing was tested. NOTHING was pushed; your "
                    "commit(s) are still local. Don't look for a mistake in your change; retry @GIT:COMMIT once "
                    f"the clone problem clears.\n{g.detail}")
        return (f"[GIT ERROR] Pre-push gate failed at '{g.step}' for {sha[:10]} (fresh clone: compileall + the full "
                f"unit suite). NOTHING was pushed; your commit(s) are still local. Fix it and @GIT:COMMIT again.\n"
                f"{g.detail}")
    # know where the branch is on GitHub now, so the lease isn't stale (a reopened task, or an earlier push)
    git(["fetch", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"])
    rc, out = git(NO_HOOKS + ["push", "--force-with-lease", "origin", f"HEAD:refs/heads/{branch}"])
    if rc != 0:
        return (f"[GIT ERROR] The gate passed but pushing {branch} was rejected. @GIT:COMMIT again to rebase, "
                f"re-test and retry.\n{out[-400:]}")
    commits = [ln.split(" ", 1)[0] for ln in subjects.splitlines() if ln.strip()]
    ok, url = pr(branch, msg) if pr else (False, "no pull request tool")
    record_push({"time": time.time(), "head": sha, "commits": commits, "task": task_id, "subject": msg[:200],
                 "branch": branch, "pr": url if ok else "", "repo": SELF_REPO}, state_dir)
    where = f"Pull request: {url}" if ok else f"Opening the pull request failed ({url[-300:]}); @GIT:PR to retry."
    return (f"[GIT OK] Gate passed in {g.seconds:.0f}s (fresh clone: compileall + full unit suite) and pushed "
            f"{len(commits)} commit(s) to branch {branch}, head {sha[:10]}. {where} A person reviews and merges it; "
            "nothing reached main. CI has not run yet: don't report it as green until the `tests` run has completed.")


# ---------------------------------------------------------------- revert a red push (H6), in a fresh clone
def revert_on_main(commits: List[str], reason: str, remote: str = "", gate: Callable = run_gate,
                   run: Callable = subprocess.run, repo: str = SELF_REPO) -> str:
    """Revert `commits` (newest first, as the ledger lists them) on origin/main with new commits: never a
    force-push, never in the shared workspace clone a Goober may be using. The revert is gated like any push."""
    remote = remote or f"https://github.com/{repo.strip().lower()}.git"
    if not commits or not all(re.fullmatch(r"[0-9a-f]{7,40}", c or "") for c in commits):
        return "[REVERT ERROR] no valid commits given"
    tmp = Path(tempfile.mkdtemp(prefix="goober-revert-"))
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")

    def git(*args, cwd=tmp / "main") -> Tuple[int, str]:
        try:
            p = run(["git", "-c", "user.name=Goober Swarm", "-c", "user.email=goober-swarm@users.noreply.github.com",
                     *args], cwd=str(cwd), env=env, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as e:
            return 1, str(e)
        return p.returncode, ((p.stdout or "") + "\n" + (p.stderr or "")).strip()

    try:
        rc, out = git("clone", "--quiet", "--branch", "main", remote, str(tmp / "main"), cwd=tmp)
        if rc != 0: return f"[REVERT ERROR] clone failed: {out[-300:]}"
        for attempt in range(2):
            rc, out = git("revert", "--no-edit", *commits)
            if rc != 0:
                git("revert", "--abort")
                return f"[REVERT ERROR] git revert did not apply cleanly (later commits depend on it?): {out[-300:]}"
            _, sha = git("rev-parse", "HEAD")
            g = gate(tmp / "main", sha.strip())
            if not g.ok: return f"[REVERT ERROR] the revert itself failed the gate at '{g.step}'; not pushed."
            rc, out = git("push", "origin", "HEAD:refs/heads/main")
            if rc == 0: return f"[REVERT OK] reverted {len(commits)} commit(s) on main as {sha.strip()[:10]}: {reason}"
            git("fetch", "origin", "main"); git("reset", "--hard", "origin/main")   # someone pushed first: redo once
        return f"[REVERT ERROR] push rejected twice: {out[-300:]}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
