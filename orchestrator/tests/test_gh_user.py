"""gh_user(): a slow `gh auth setup-git` must not raise (70 tracebacks in one night on a busy VM, 2026-12-23).

Standard library only:  python3 -m unittest discover -s orchestrator/tests -v
"""
import subprocess
import unittest
from unittest import mock

import git_fs


class GhUserTests(unittest.TestCase):
    def test_a_setup_git_timeout_keeps_the_login(self):
        def run(cmd, **kw):
            if cmd[:3] == ["gh", "auth", "setup-git"]:
                raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
            return subprocess.CompletedProcess(cmd, 0, stdout="sloev\n", stderr="")
        with mock.patch.object(git_fs.subprocess, "run", side_effect=run):
            self.assertEqual(git_fs.gh_user(), "sloev")

    def test_a_login_timeout_is_no_login(self):
        with mock.patch.object(git_fs.subprocess, "run", side_effect=subprocess.TimeoutExpired(["gh"], 10)):
            self.assertEqual(git_fs.gh_user(), "")


if __name__ == "__main__":
    unittest.main()
