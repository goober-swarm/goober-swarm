"""#303: a failed fetch while making the gate's clone is retried once, and a lasting one says it is not a test failure;
target-repo checkouts are full clones, and an old partial one is filled in once."""
import subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import selfdev as SD  # noqa: E402
import git_fs  # noqa: E402
from tests.test_selfdev import project, must  # noqa: E402


class GateCloneRetry(unittest.TestCase):
    def _flaky(self, failures: int):
        state = {"left": failures, "clones": 0}
        real = subprocess.run

        def run(cmd, **kw):
            if cmd[:2] == ["git", "clone"]:
                state["clones"] += 1
                if state["left"] > 0:
                    state["left"] -= 1
                    return subprocess.CompletedProcess(cmd, 128, "", "fatal: could not fetch abc from promisor remote")
            return real(cmd, **kw)
        return run, state

    def test_a_clone_that_fails_once_is_retried_and_the_gate_passes(self):
        repo = project(Path(tempfile.mkdtemp()), "        self.assertTrue(True)")
        run, state = self._flaky(1)
        with mock.patch.object(SD.time, "sleep"):
            g = SD.run_gate(repo, must(repo, "rev-parse", "HEAD").strip(), timeout=120, run=run)
        self.assertTrue(g.ok, g.detail)
        self.assertEqual(state["clones"], 2)

    def test_a_clone_that_keeps_failing_says_it_is_not_a_test_failure(self):
        repo = project(Path(tempfile.mkdtemp()), "        self.assertTrue(True)")
        run, state = self._flaky(5)
        with mock.patch.object(SD.time, "sleep"):
            g = SD.run_gate(repo, must(repo, "rev-parse", "HEAD").strip(), timeout=120, run=run)
        self.assertEqual((g.ok, g.step), (False, "clone"))
        self.assertIn("not a test failure", g.detail)
        self.assertIn("promisor", g.detail)
        self.assertEqual(state["clones"], 2)


class TargetCloneIsFull(unittest.TestCase):
    def _manager(self, partial: str):
        root = Path(tempfile.mkdtemp())
        m = git_fs.WorkspaceManager.__new__(git_fs.WorkspaceManager)
        m.root = root
        calls = []

        def fake_git(args, cwd=None, timeout=60):
            calls.append(args)
            if args[:1] == ["clone"]: (Path(args[-1]) / ".git").mkdir(parents=True)
            if args[:2] == ["remote", "get-url"]: return 0, "https://github.com/owner/app.git"
            if args[:2] == ["config", "--get"]: return (0, partial) if partial else (1, "")
            return 0, ""
        m._git = fake_git
        m._install_target_push_guard = lambda clone: (True, "")
        return m, calls

    def test_a_new_target_clone_is_not_partial(self):
        m, calls = self._manager("")
        path, why = m.prepare_target_repo("owner/app")
        self.assertTrue(path, why)
        clone = next(c for c in calls if c[:1] == ["clone"])
        self.assertFalse(any(a.startswith("--filter") for a in clone))
        self.assertIn(["fetch", "origin"], calls)

    def test_an_old_partial_clone_is_filled_in_once(self):
        m, calls = self._manager("blob:none")
        (m.root / ".goober" / "repos" / "owner" / "app" / ".git").mkdir(parents=True)
        path, why = m.prepare_target_repo("owner/app")
        self.assertTrue(path, why)
        self.assertIn(["config", "--unset", "remote.origin.partialclonefilter"], calls)
        self.assertIn(["config", "--unset", "remote.origin.promisor"], calls)
        self.assertIn(["fetch", "--refetch", "origin"], calls)
        self.assertFalse(any(c[:1] == ["clone"] for c in calls))


if __name__ == "__main__":
    unittest.main()
