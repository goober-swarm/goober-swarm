"""Self-development gate checks (issue #14, H1): the pre-push gate runs on the exact commit in a fresh clone, and
the gated push goes to the task's goober/ branch with a pull request, never to main, and never with a commit that
failed the gate. Standard library + git only, all in temporary folders."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import git_fs                 # noqa: E402
import selfdev as SD          # noqa: E402


def git(cwd, *args):
    p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, capture_output=True,
                       text=True)
    return p.returncode, (p.stdout + "\n" + p.stderr).strip()


def must(cwd, *args):
    rc, out = git(cwd, *args)
    assert rc == 0, out
    return out


def project(root: Path, test_body: str) -> Path:
    """A tiny repo shaped like ours: orchestrator/ with one unittest module."""
    repo = root / "proj"
    (repo / "orchestrator" / "tests").mkdir(parents=True)
    (repo / "orchestrator" / "mod.py").write_text("X = 1\n")
    (repo / "orchestrator" / "tests" / "test_x.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n" + test_body + "\n")
    must(root, "init", "-q", "-b", "main", str(repo))
    must(repo, "add", "."); must(repo, "commit", "-q", "-m", "base")
    return repo


class Identity(unittest.TestCase):
    def test_self_repo_detection(self):
        for url in ("https://github.com/goober-swarm/goober-swarm.git", "git@github.com:goober-swarm/goober-swarm.git",
                    "https://github.com/Goober-Swarm/goober-swarm"):
            self.assertTrue(SD.is_self_repo(url), url)
        for url in ("https://github.com/someone/goober-swarm.git", "/tmp/goober-swarm", "",
                    "https://github.com/goober-swarm/goober-swarm.github.io.git"):
            self.assertFalse(SD.is_self_repo(url), url)


class Gate(unittest.TestCase):
    def test_passing_commit_passes(self):
        repo = project(Path(tempfile.mkdtemp()), "        self.assertTrue(True)")
        sha = must(repo, "rev-parse", "HEAD").strip()
        g = SD.run_gate(repo, sha, timeout=120)
        self.assertTrue(g.ok, g.detail)
        self.assertEqual(g.step, "passed")

    def test_failing_test_fails_and_reports(self):
        repo = project(Path(tempfile.mkdtemp()), "        self.assertEqual(1, 2)")
        g = SD.run_gate(repo, must(repo, "rev-parse", "HEAD").strip(), timeout=120)
        self.assertFalse(g.ok)
        self.assertEqual(g.step, "tests")
        self.assertIn("FAILED", g.detail)

    def test_syntax_error_fails_at_compile(self):
        repo = project(Path(tempfile.mkdtemp()), "        self.assertTrue(True)")
        (repo / "orchestrator" / "broken.py").write_text("def f(:\n")
        must(repo, "add", "."); must(repo, "commit", "-q", "-m", "broken")
        g = SD.run_gate(repo, must(repo, "rev-parse", "HEAD").strip(), timeout=120)
        self.assertEqual((g.ok, g.step), (False, "compile"))

    def test_gate_tests_the_commit_not_the_working_tree(self):
        repo = project(Path(tempfile.mkdtemp()), "        self.assertTrue(True)")
        sha = must(repo, "rev-parse", "HEAD").strip()
        (repo / "orchestrator" / "mod.py").write_text("def f(:\n")   # uncommitted breakage is not what is pushed
        self.assertTrue(SD.run_gate(repo, sha, timeout=120).ok)

    def test_relative_repo_path_works(self):
        repo = project(Path(tempfile.mkdtemp()), "        self.assertTrue(True)")
        sha = must(repo, "rev-parse", "HEAD").strip()
        cwd = Path.cwd()
        try:
            os.chdir(repo.parent)
            self.assertTrue(SD.run_gate(Path(repo.name), sha, timeout=120).ok)
        finally:
            os.chdir(cwd)

    def test_unknown_commit_fails_closed(self):
        repo = project(Path(tempfile.mkdtemp()), "        self.assertTrue(True)")
        g = SD.run_gate(repo, "0" * 40, timeout=120)
        self.assertEqual((g.ok, g.step), (False, "clone"))

    def test_timeout_fails_closed(self):
        def slow(*a, **k): raise subprocess.TimeoutExpired(a[0], 1)
        g = SD.run_gate(Path("/nonexistent"), "abc", timeout=5, run=slow)
        self.assertFalse(g.ok)
        self.assertIn("timed out", g.detail)

    def test_gate_env_has_no_credentials(self):
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "ghp_x", "OPENROUTER_API_KEY": "sk-or-v1-x"}):
            env = SD._gate_env("/tmp/h")
        self.assertEqual(set(env), {"PATH", "HOME", "LANG", "PYTHONDONTWRITEBYTECODE", "GIT_TERMINAL_PROMPT",
                                     "RUSTUP_HOME", "CARGO_HOME", "CARGO_TARGET_DIR"})


class LinkGate(unittest.TestCase):
    """run_gate runs `cargo test --locked` in link/ when the commit touches it (issue #245).
    Cargo is faked through the `run` argument, so these tests need no Rust toolchain or network."""

    def _link_repo(self):
        repo = project(Path(tempfile.mkdtemp()), "        self.assertTrue(True)")
        (repo / "link").mkdir()
        (repo / "link" / "Cargo.toml").write_text(
            '[package]\nname = "goober-link"\nversion = "0.1.0"\nedition = "2024"\n')
        must(repo, "add", "."); must(repo, "commit", "-q", "-m", "add link")
        return repo, must(repo, "rev-parse", "HEAD").strip()

    def _cargo(self, version_ok=True, test_ok=True, missing=False, calls=None):
        real = subprocess.run

        def run(cmd, **kw):
            if calls is not None:
                calls.append(list(cmd))
            if isinstance(cmd, list) and cmd and cmd[0] == "cargo":
                if missing:
                    raise OSError("cargo is not installed")
                if cmd[1:] == ["--version"]:
                    return subprocess.CompletedProcess(cmd, 0 if version_ok else 1, "cargo 1.84.0\n", "")
                if cmd[1:] == ["test", "--locked"]:
                    out = "" if test_ok else "test result: FAILED. 1 passed 0 failed\n"
                    return subprocess.CompletedProcess(cmd, 0 if test_ok else 1, "", out)
            return real(cmd, **kw)

        return run

    def test_link_changed_and_passing(self):
        repo, sha = self._link_repo()
        g = SD.run_gate(repo, sha, timeout=120, run=self._cargo())
        self.assertEqual((g.ok, g.step), (True, "passed"), g.detail)

    def test_link_changed_and_cargo_test_fails(self):
        repo, sha = self._link_repo()
        g = SD.run_gate(repo, sha, timeout=120, run=self._cargo(test_ok=False))
        self.assertEqual((g.ok, g.step), (False, "cargo"))
        self.assertIn("FAILED", g.detail)

    def test_link_changed_and_cargo_missing(self):
        repo, sha = self._link_repo()
        g = SD.run_gate(repo, sha, timeout=120, run=self._cargo(missing=True))
        self.assertEqual((g.ok, g.step), (False, "cargo"))
        self.assertIn("missing", g.detail.lower())

    def test_link_not_changed_skips_cargo(self):
        calls = []
        repo = project(Path(tempfile.mkdtemp()), "        self.assertTrue(True)")
        sha = must(repo, "rev-parse", "HEAD").strip()
        g = SD.run_gate(repo, sha, timeout=120, run=self._cargo(calls=calls))
        self.assertEqual((g.ok, g.step), (True, "passed"), g.detail)
        self.assertTrue(calls)
        self.assertNotIn("cargo", {c[0] for c in calls})

    def test_cargo_runs_with_shared_cache_dirs(self):
        envs = []

        def run(cmd, **kw):
            if cmd and cmd[0] == "cargo":
                envs.append(kw.get("env") or {})
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.run(cmd, **kw)

        repo, sha = self._link_repo()
        g = SD.run_gate(repo, sha, timeout=120, run=run)
        self.assertTrue(g.ok, g.detail)
        self.assertTrue(envs)
        self.assertTrue(all("CARGO_HOME" in e and "CARGO_TARGET_DIR" in e for e in envs))


class GatedPush(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        up = project(self.root, "        self.assertTrue(True)")
        must(self.root, "clone", "-q", "--bare", str(up), "origin.git")
        must(self.root, "clone", "-q", "origin.git", "work")
        self.work, self.state = self.root / "work", self.root / "state"
        self.gate_ok = True
        self.gated = []
        self.prs = []

    def git(self, args):
        return git(self.work, *args)

    def gate(self, repo, sha):
        self.gated.append(sha)
        return SD.GateResult(self.gate_ok, "passed" if self.gate_ok else "tests", "" if self.gate_ok else "FAILED x")

    def push(self, msg="change", task="task-1"):
        return SD.gated_push(self.git, self.work, msg, task, gate=self.gate, state_dir=self.state, pr=self.pr)

    def pr(self, branch, title):
        self.prs.append((branch, title))
        return True, "https://github.com/goober-swarm/goober-swarm/pull/99"

    def origin_head(self, ref="main"):
        return must(self.root / "origin.git", "rev-parse", ref).strip()

    def origin_has(self, ref):
        return git(self.root / "origin.git", "rev-parse", "--verify", "--quiet", ref)[0] == 0

    def test_passing_change_goes_to_a_task_branch_with_a_pr_never_main(self):
        main_before = self.origin_head()
        (self.work / "new.txt").write_text("hi")
        res = self.push("add new", task="task-1")
        self.assertIn("[GIT OK]", res)
        head = must(self.work, "rev-parse", "HEAD").strip()
        self.assertEqual(self.origin_head("goober/task-1"), head)
        self.assertEqual(self.origin_head(), main_before)          # main is untouched
        self.assertEqual(must(self.work, "branch", "--show-current").strip(), "goober/task-1")
        self.assertEqual(self.gated, [head])                       # the gate saw exactly the pushed commit
        self.assertEqual(self.prs, [("goober/task-1", "add new")])
        self.assertIn("pull/99", res)
        entries = SD.read_pushes(self.state)
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0]["head"], entries[0]["task"], entries[0]["commits"], entries[0]["branch"]),
                         (head, "task-1", [head], "goober/task-1"))
        self.assertIn("CI has not run yet", res)

    def test_a_task_never_pushes_another_tasks_branch(self):
        """The shared checkout sat on an old task's branch; #54 and #55 pushed there and no new PR appeared."""
        (self.work / "a.txt").write_text("a")
        self.push("a", task="task-old")
        (self.work / "b.txt").write_text("b")
        res = self.push("b", task="task-new")
        self.assertIn("[GIT OK]", res)
        self.assertTrue(self.origin_has("goober/task-new"))
        self.assertEqual(self.prs[-1][0], "goober/task-new")

    def test_a_task_carrying_on_a_pull_request_updates_that_branch(self):
        """#108: a Goober asked to fix a PR's conflicts could only reach a new branch of its own."""
        import git_fs
        (self.work / "a.txt").write_text("a")
        self.push("a", task="task-old")                            # the pull request's branch, still checked out
        ws = git_fs.WorkspaceManager(str(self.root))
        ws.active_repo = self.work
        path, why = ws.task_worktree("task-fix", branch="goober/task-old")
        self.assertTrue(path, why)
        wt = Path(path)
        self.assertEqual(must(wt, "branch", "--show-current").strip(), "goober/task-old")
        self.assertTrue((wt / "a.txt").exists())
        (wt / "fix.txt").write_text("fix")
        res = SD.gated_push(lambda a: git(wt, *a), wt, "fix", "task-fix", gate=self.gate, state_dir=self.state,
                            pr=self.pr, branch="goober/task-old")
        self.assertIn("[GIT OK]", res)
        self.assertEqual(self.origin_head("goober/task-old"), must(wt, "rev-parse", "HEAD").strip())
        self.assertFalse(self.origin_has("goober/task-fix"))
        self.assertEqual(self.prs[-1][0], "goober/task-old")
        self.assertEqual(ws.task_worktree("task-x", branch="main")[0], "")   # only goober/ branches

    def test_a_branch_moved_on_github_is_not_a_stale_push(self):
        (self.work / "a.txt").write_text("a")
        self.push("a")
        other = self.root / "other"
        must(self.root, "clone", "-q", "-b", "goober/task-1", "origin.git", "other")
        for args in (["config", "user.email", "t@t"], ["config", "user.name", "t"]):
            must(other, *args)
        (other / "c.txt").write_text("c")
        must(other, "add", "-A"); must(other, "commit", "-qm", "c"); must(other, "push", "-q", "origin", "goober/task-1")
        (self.work / "b.txt").write_text("b")
        self.assertIn("[GIT OK]", self.push("b"))

    def test_second_commit_updates_the_same_branch(self):
        (self.work / "a.txt").write_text("a")
        self.push("a")
        (self.work / "b.txt").write_text("b")
        self.assertIn("[GIT OK]", self.push("b"))
        self.assertEqual(must(self.root / "origin.git", "rev-list", "--count", "main..goober/task-1").strip(), "2")
        self.assertEqual(len(self.prs), 2)   # the PR tool finds the open one the second time (gh pr list)

    def test_task_ids_make_safe_branch_names(self):
        self.assertEqual(SD.task_branch("task-1797000074838"), "goober/task-1797000074838")
        self.assertEqual(SD.task_branch("../x y"), "goober/x-y")
        self.assertEqual(SD.task_branch(""), "goober/work")

    def test_failing_gate_pushes_nothing(self):
        before = self.origin_head()
        (self.work / "new.txt").write_text("hi")
        self.gate_ok = False
        res = self.push()
        self.assertIn("[GIT ERROR] Pre-push gate failed", res)
        self.assertIn("NOTHING was pushed", res)
        self.assertEqual(self.origin_head(), before)
        self.assertFalse(self.origin_has("goober/task-1"))
        self.assertEqual(self.prs, [])
        self.assertEqual(SD.read_pushes(self.state), [])
        self.assertNotEqual(must(self.work, "rev-parse", "HEAD").strip(), before)   # the commit is kept locally

    def test_clone_step_failure_says_the_change_is_not_at_fault_and_keeps_branch(self):
        """#393: a failed gate clone is the gate's git/network fault, not the Goober's change."""
        before = self.origin_head()
        (self.work / "new.txt").write_text("hi")
        detail = "Couldn't make the gate's clone (a git or network problem, not a test failure; the code was not tested)"
        with mock.patch.object(self, "gate", side_effect=lambda repo, sha: SD.GateResult(False, "clone", detail)):
            res = self.push()
        self.assertIn("[GIT ERROR] Pre-push gate failed at 'clone'", res)
        self.assertIn("Your change is not at fault", res)
        self.assertIn("NOTHING was pushed", res)
        self.assertIn(detail, res)
        self.assertEqual(self.origin_head(), before)
        self.assertFalse(self.origin_has("goober/task-1"))
        self.assertEqual(self.prs, [])
        self.assertEqual(SD.read_pushes(self.state), [])
        self.assertEqual(must(self.work, "branch", "--show-current").strip(), "goober/task-1")
        self.assertNotEqual(must(self.work, "rev-parse", "HEAD").strip(), before)   # the commit is kept locally

    def test_non_clone_gate_failure_still_asks_for_a_fix(self):
        (self.work / "new.txt").write_text("hi")
        self.gate_ok = False
        res = self.push()
        self.assertIn("Fix it and @GIT:COMMIT again", res)
        self.assertNotIn("not at fault", res)

    def test_work_on_another_branch_moves_to_the_task_branch(self):
        must(self.work, "checkout", "-q", "-b", "feature")
        (self.work / "new.txt").write_text("hi")
        self.assertIn("[GIT OK]", self.push())
        self.assertTrue(self.origin_has("goober/task-1"))
        self.assertFalse(self.origin_has("feature"))

    def test_rebases_onto_newer_main_then_gates_the_result(self):
        other = self.root / "other"
        must(self.root, "clone", "-q", "origin.git", str(other))
        (other / "theirs.txt").write_text("theirs"); must(other, "add", "."); must(other, "commit", "-q", "-m", "theirs")
        must(other, "push", "-q", "origin", "main")
        (self.work / "mine.txt").write_text("mine")
        self.assertIn("[GIT OK]", self.push("mine"))
        head = self.origin_head("goober/task-1")
        self.assertEqual(self.gated, [head])
        self.assertIn("theirs", must(self.work, "log", "--format=%s", "-2", head))

    def test_conflict_aborts_without_pushing(self):
        other = self.root / "other"
        must(self.root, "clone", "-q", "origin.git", str(other))
        (other / "same.txt").write_text("theirs"); must(other, "add", "."); must(other, "commit", "-q", "-m", "theirs")
        must(other, "push", "-q", "origin", "main")
        before = self.origin_head()
        (self.work / "same.txt").write_text("mine")
        res = self.push("mine")
        self.assertIn("conflict", res)
        self.assertEqual(self.origin_head(), before)
        self.assertEqual(self.gated, [])
        self.assertFalse((self.work / ".git" / "rebase-merge").exists())

    def test_nothing_to_push(self):
        self.assertIn("Nothing to push", self.push())
        self.assertEqual(self.gated, [])


    def test_guard_refuses_plain_push_but_not_the_gated_one(self):
        (self.work / "new.txt").write_text("hi")
        self.assertIn("[GIT OK]", self.push())
        self.assertTrue(SD.guard_installed(self.work))
        (self.work / "more.txt").write_text("x"); must(self.work, "add", "."); must(self.work, "commit", "-q", "-m", "x")
        before = self.origin_head()
        rc, out = git(self.work, "push", "origin", "HEAD:refs/heads/main")
        self.assertNotEqual(rc, 0)
        self.assertIn("@GIT:COMMIT", out)
        self.assertEqual(self.origin_head(), before)
        branch_before = self.origin_head("goober/task-1")
        self.assertIn("[GIT OK]", self.push("more"))                 # the gated push still lands it, on the branch
        self.assertNotEqual(self.origin_head("goober/task-1"), branch_before)
        self.assertEqual(self.origin_head(), before)

    def test_install_guard_is_idempotent_and_repairs(self):
        hook = self.work / ".git" / "hooks" / "pre-push"
        self.assertTrue(SD.install_guard(self.work)); self.assertTrue(SD.install_guard(self.work))
        hook.write_text("#!/bin/sh\nexit 0\n")
        self.assertFalse(SD.guard_installed(self.work))
        SD.install_guard(self.work)
        self.assertTrue(SD.guard_installed(self.work))


class GitPushChecks(unittest.TestCase):
    """Preflight: without a credential helper for github.com the gated push would fail after all the work."""
    def run_with(self, rc, out):
        calls = []
        def fake(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, rc, out, "")
        return SD.git_push_checks(run=fake), calls

    def test_helper_present(self):
        (check,), calls = self.run_with(0, "!/usr/bin/gh auth git-credential\n")
        self.assertTrue(check["ok"])
        self.assertIn("/usr/bin/gh", check["detail"])
        self.assertEqual(calls[0][-2:], ["credential.helper", "https://github.com"])

    def test_helper_missing_or_git_broken(self):
        for rc, out in ((1, ""), (0, "   ")):
            (check,), _ = self.run_with(rc, out)
            self.assertFalse(check["ok"])
            self.assertIn("gh auth setup-git", check["detail"])
        boom = lambda *a, **k: (_ for _ in ()).throw(OSError("no git"))
        self.assertFalse(SD.git_push_checks(run=boom)[0]["ok"])


class CloneChecks(unittest.TestCase):
    """#38 N4: the bridge's preflight looks at the workspace clone of this repo."""
    def setUp(self):
        self.ws = Path(tempfile.mkdtemp())
        self.d = self.ws / SD.SELF_REPO.split("/")[-1]

    def failing(self):
        return [c["name"] for c in SD.clone_checks(self.ws) if not c["ok"]]

    def test_no_clone_yet_is_fine(self):
        self.assertEqual(self.failing(), [])

    def test_clone_must_be_ours_on_main_clean_and_guarded(self):
        must(self.ws, "init", "-q", "-b", "main", str(self.d))
        (self.d / "a.txt").write_text("a"); must(self.d, "add", "."); must(self.d, "commit", "-q", "-m", "a")
        must(self.d, "remote", "add", "origin", "https://github.com/someone/else.git")
        self.assertEqual(self.failing(), ["workspace clone", "push guard"])
        must(self.d, "remote", "set-url", "origin", f"https://github.com/{SD.SELF_REPO}.git")
        SD.install_guard(self.d)
        self.assertEqual(self.failing(), [])
        (self.d / "a.txt").write_text("changed")
        self.assertEqual(self.failing(), ["clean"])
        must(self.d, "checkout", "-q", "-b", "side")
        self.assertEqual(self.failing(), ["on main", "clean"])


class RunningCodeIsSeparate(unittest.TestCase):
    """H4: the swarm edits its workspace clone; the service runs from the hot-reloaded host mount."""
    def test_workspace_is_not_the_service_directory(self):
        root = Path(__file__).resolve().parents[2]
        main = (root / "orchestrator" / "main.py").read_text()
        unit = (root / "scripts" / "provision.sh").read_text()
        ws_root = main.split('GOOBER_WS_ROOT", "', 1)[1].split('"', 1)[0]
        service_dir = unit.split("WorkingDirectory=", 1)[1].split()[0]
        self.assertEqual((ws_root, service_dir), ("/home/aiuser/workspace", "/mnt/orchestrator"))
        self.assertFalse(Path(ws_root).is_relative_to(service_dir))
        self.assertFalse(Path(service_dir).is_relative_to(ws_root))

    def test_file_tools_cannot_leave_the_active_repo(self):
        root = Path(tempfile.mkdtemp())
        repo = project(root, "        self.assertTrue(True)")
        ws = git_fs.WorkspaceManager(str(root))
        ws.active_repo = repo
        for bad in ("../outside.py", "orchestrator/../../x", "../" * 20 + "mnt/orchestrator/main.py"):
            with self.assertRaises(PermissionError, msg=bad):
                ws._safe_path(bad)
        self.assertTrue(ws._safe_path("/mnt/orchestrator/main.py").is_relative_to(repo))   # absolute = inside repo


class WorkspaceRouting(unittest.TestCase):
    """The self repo is routed through the gate; other repos keep the old branch/PR flow."""
    def ws(self):
        root = Path(tempfile.mkdtemp())
        repo = project(root, "        self.assertTrue(True)")
        ws = git_fs.WorkspaceManager(str(root))
        ws.active_repo = repo
        return ws

    def test_self_repo_commit_uses_gated_push(self):
        ws = self.ws()
        with mock.patch.object(git_fs.selfdev, "is_self_repo", return_value=True), \
                mock.patch.object(git_fs.selfdev, "gated_push", return_value="[GIT OK] gated") as gp:
            self.assertEqual(ws.git_commit_and_push("m", "", "task-9"), "[GIT OK] gated")
        self.assertEqual(gp.call_args.args[2:], ("m", "task-9"))
        self.assertIsNotNone(gp.call_args.kwargs.get("pr"))

    def test_self_repo_pull_request_only_from_a_goober_branch(self):
        ws = self.ws()
        with mock.patch.object(git_fs.selfdev, "is_self_repo", return_value=True):
            self.assertIn("@GIT:COMMIT", ws.open_pr("t", "b"))   # on main: nothing to open
            must(ws.active_repo, "checkout", "-q", "-b", "goober/task-9")
            with mock.patch.object(ws, "_gh", return_value=(0, "https://github.com/goober-swarm/goober-swarm/pull/7")):
                self.assertIn("pull/7", ws.open_pr("t", "b"))

    def test_self_repo_pull_request_needs_the_branch_on_github(self):
        ws = self.ws()
        with mock.patch.object(git_fs.selfdev, "is_self_repo", return_value=True):
            must(ws.active_repo, "checkout", "-q", "-b", "goober/task-8")
            with mock.patch.object(ws, "_git", wraps=ws._git) as g, mock.patch.object(ws, "_gh") as gh:
                g.side_effect = lambda a, **k: (0, "") if a[:1] == ["ls-remote"] else git_fs.WorkspaceManager._git(ws, a, **k)
                res = ws.open_pr("t", "b")
            self.assertIn("isn't on GitHub", res)
            gh.assert_not_called()

    def test_self_repo_sync_does_not_push(self):
        with mock.patch.object(git_fs.selfdev, "is_self_repo", return_value=True):
            res = self.ws()._push_synced({"default": "main"}, "main", "Rebased")
        self.assertIn("Not pushed", res)

    def test_other_repos_keep_the_old_flow(self):
        ws = self.ws()
        with mock.patch.object(git_fs.selfdev, "gated_push") as gp:
            ws.git_commit_and_push("m")
        gp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
