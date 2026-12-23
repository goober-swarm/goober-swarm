"""External target-repository gate: .goober/verify and fallback behavior (#252)."""
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import git_fs  # noqa: E402


def _git(args, cwd, check=True):
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {r.stdout}\n{r.stderr}")
    return r


def _init_repo(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    _git(["init", "-b", "main"], path)
    _git(["config", "user.name", "Test"], path)
    _git(["config", "user.email", "test@example.com"], path)


def _commit_file(repo: Path, name: str, content: str, msg: str):
    p = repo / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    _git(["add", name], repo)
    _git(["commit", "-m", msg], repo)
    return _git(["rev-parse", "HEAD"], repo).stdout.strip()


class ExternalTestGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="goober-ext-gate-"))
        # origin repo holds the default branch truth
        self.origin = self.tmp / "origin"
        _init_repo(self.origin)
        _commit_file(self.origin, "README.md", "base\n", "init")
        # active repo is a clone (like the task workspace)
        self.work = self.tmp / "work"
        _git(["clone", str(self.origin), str(self.work)], self.tmp)
        _git(["config", "user.name", "Test"], self.work)
        _git(["config", "user.email", "test@example.com"], self.work)
        # ensure origin/main ref exists
        _git(["fetch", "origin"], self.work)
        self.mgr = git_fs.WorkspaceManager(str(self.work))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_code_change(self, name="src.py", content="print('hi')\n"):
        """Commit a code change on top of current HEAD so gate has something to test."""
        _commit_file(self.work, name, content, "code change")
        _git(["fetch", "origin"], self.work)

    def test_verify_file_present_runs_commands_in_order(self):
        # define verify on default branch (origin/main)
        marker = self.tmp / "verify-order"
        marker_path = shlex.quote(str(marker))
        verify = f"# comment\n\necho first > {marker_path}\ntest \"$(cat {marker_path})\" = first\necho second\n"
        _commit_file(self.origin, ".goober/verify", verify, "add verify")
        # refresh origin ref in work
        _git(["fetch", "origin"], self.work)
        # task makes a code change (does NOT touch verify)
        self._make_code_change()
        ok, msg = self.mgr._external_test_gate("main")
        self.assertTrue(ok, msg)
        self.assertIn("from origin/main:.goober/verify", msg)
        self.assertIn("passed", msg.lower())
        self.assertIn("echo first", msg)
        self.assertIn("echo second", msg)
        self.assertNotIn("NOTE:", msg)

    def test_verify_file_missing_falls_back_to_guess(self):
        # no .goober/verify on default branch; fallback should guess from repo files.
        # Use a node project with a test script (mirrors the CORVAX-shaped case).
        _commit_file(self.work, "package.json",
                     '{"name":"x","version":"1.0.0","scripts":{"test":"echo ok"}}\n',
                     "add package")
        _git(["fetch", "origin"], self.work)
        # task changes code
        self._make_code_change("src.js", "console.log('hi')\n")
        ok, msg = self.mgr._external_test_gate("main")
        self.assertTrue(ok, msg)
        self.assertIn("npm test", msg)
        self.assertNotIn(".goober/verify", msg)

    def test_verify_file_changed_by_task_uses_default_branch_and_notes(self):
        # default branch has a safe verify command
        _commit_file(self.origin, ".goober/verify", "echo safe\n", "add verify")
        _git(["fetch", "origin"], self.work)
        # task tries to weaken verify AND makes a code change
        self._make_code_change("src.py", "print('code')\n")
        # overwrite verify in the task commit (weaken) - commit on top
        _commit_file(self.work, ".goober/verify", "echo weakened\n", "weaken verify")
        _git(["fetch", "origin"], self.work)
        ok, msg = self.mgr._external_test_gate("main")
        self.assertTrue(ok, msg)
        # It must have run the safe command from default branch, not weakened one
        self.assertIn("echo safe", msg)
        self.assertNotIn("echo weakened", msg)
        self.assertIn("NOTE: this task changes .goober/verify", msg)

    def test_failing_second_command_stops_and_reports_tail(self):
        _commit_file(self.origin, ".goober/verify",
                     "echo ok-first\nsh -c 'echo FAIL_TAIL_LINE; echo more; exit 7'\necho should-not-run\n",
                     "add verify")
        _git(["fetch", "origin"], self.work)
        self._make_code_change()
        ok, msg = self.mgr._external_test_gate("main")
        self.assertFalse(ok)
        # failing command is named and its tail is included
        self.assertIn("FAIL_TAIL_LINE", msg)
        self.assertIn("exit 7", msg)
        # third command must not have run / be reported as the failure
        self.assertNotIn("should-not-run", msg)

    def test_timeout_reports_failing_command(self):
        _commit_file(self.origin, ".goober/verify", "echo before\nsh -c 'sleep 5'\n", "add verify")
        _git(["fetch", "origin"], self.work)
        self._make_code_change()

        real_run = subprocess.run

        def fake_run(command, *args, **kwargs):
            # Let git clone/checkout run for real; simulate timeout on the verify command.
            if isinstance(command, list) and command[:2] == ["sh", "-lc"] and "sleep 5" in command[-1]:
                raise subprocess.TimeoutExpired(command, kwargs.get("timeout", 1))
            return real_run(command, *args, **kwargs)

        original = git_fs.subprocess.run
        git_fs.subprocess.run = fake_run
        try:
            ok, msg = self.mgr._external_test_gate("main")
        finally:
            git_fs.subprocess.run = original
        self.assertFalse(ok)
        self.assertIn("timed out", msg.lower())
        self.assertIn("sleep 5", msg)

    def test_verify_file_empty_refuses(self):
        _commit_file(self.origin, ".goober/verify", "# only comments\n\n", "add empty verify")
        _git(["fetch", "origin"], self.work)
        self._make_code_change()
        ok, msg = self.mgr._external_test_gate("main")
        self.assertFalse(ok)
        self.assertIn("defines no commands", msg)


if __name__ == "__main__":
    unittest.main()
