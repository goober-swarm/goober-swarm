"""Tests for the headless GitHub sign-in (orchestrator/gh_login.py). No network, no real `gh`: a fake subprocess."""
import io
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gh_login  # noqa: E402

CODE_LINE = "! First copy your one-time code: ABCD-1234\n"
URL_LINE = "Open this URL to continue in your web browser: https://github.com/login/device\n"


class FakeProc:
    """Stands in for subprocess.Popen: prints lines, optionally blocks until released, then exits with `code`."""

    def __init__(self, lines=(), code=0, block=None):
        self.stdin = io.StringIO()
        self._lines = list(lines)
        self._code = code
        self._block = block
        self.killed = False

    @property
    def stdout(self):
        def lines():
            yield from self._lines
            if self._block is not None:
                self._block.wait(5)
            return
        return lines()

    def wait(self):
        return self._code

    def kill(self):
        self.killed = True
        if self._block is not None:
            self._block.set()


class GHLoginTest(unittest.TestCase):
    def make(self, lines=(), code=0, block=None, timeout=5.0):
        calls, setups = [], []

        def popen(args, **kw):
            calls.append((args, kw))
            return FakeProc(lines, code, block)

        return gh_login.Login(popen=popen, setup=lambda: setups.append(1), timeout=timeout), calls, setups

    def wait_state(self, login, want, seconds=3.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            st = login.view()
            if st["state"] == want:
                return st
            time.sleep(0.01)
        self.fail(f"state stayed {login.view()['state']!r}, wanted {want!r}")

    def test_code_and_url_are_parsed_without_a_tty(self):
        login, calls, _ = self.make([CODE_LINE, URL_LINE])
        login.start()
        st = self.wait_state(login, "ok")
        self.assertEqual(st["code"], "ABCD-1234")
        self.assertEqual(st["url"], "https://github.com/login/device")
        args, kw = calls[0]
        self.assertEqual(args[:3], ["gh", "auth", "login"])
        self.assertEqual(args[-1], "-w")
        self.assertEqual(kw["env"]["BROWSER"], "true")   # no xdg-open noise; the link is shown in the app instead
        self.assertFalse(kw.get("shell", False))

    def test_timeout_is_a_clear_error(self):
        login, _, _ = self.make([], block=threading.Event(), timeout=0.2)
        login.start()
        st = self.wait_state(login, "error")
        self.assertIn("within 0.2 s", st["error"])
        self.assertIn("gh", st["error"])

    def test_success_runs_gh_auth_setup_git(self):
        login, _, setups = self.make([CODE_LINE, URL_LINE])
        login.start()
        self.wait_state(login, "ok")
        self.assertEqual(setups, [1])

    def test_setup_git_failure_is_an_error(self):
        def boom():
            raise RuntimeError("`gh auth setup-git` exited with status 1.")
        login = gh_login.Login(popen=lambda args, **kw: FakeProc([CODE_LINE, URL_LINE]),
                               setup=boom, timeout=5.0)
        login.start()
        st = self.wait_state(login, "error")
        self.assertIn("git could not be set up", st["error"])
        self.assertIn("setup-git", st["error"])
        self.assertEqual(st["code"], "ABCD-1234")   # the code stays visible so a retry is easy

    def test_second_start_reuses_the_running_login(self):
        block = threading.Event()
        login, calls, setups = self.make([CODE_LINE, URL_LINE], block=block)
        first = login.start()
        second = login.start()
        self.assertEqual(first["state"], "waiting")
        self.assertEqual(second["state"], "waiting")
        self.assertEqual(len(calls), 1)      # the second start did not spawn another `gh`
        block.set()
        st = self.wait_state(login, "ok")
        self.assertEqual(st["code"], "ABCD-1234")
        self.assertEqual(setups, [1])

    def test_nonzero_exit_is_an_error(self):
        login, _, setups = self.make(["error: not logged in\n"], code=1)
        login.start()
        st = self.wait_state(login, "error")
        self.assertIn("exited with status 1", st["error"])
        self.assertEqual(setups, [])


if __name__ == "__main__":
    unittest.main()
