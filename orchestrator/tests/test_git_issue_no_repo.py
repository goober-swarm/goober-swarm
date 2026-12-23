"""Tests for @GIT:ISSUE:n falling back to Goober Swarm's own repo when no repo is active.

Standard library only. #165: a task on a fresh VM has no checkout, so `goober_git (issue):N`
must read the issue from selfdev.SELF_REPO instead of failing with "The active repo's origin
isn't on GitHub."
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import git_fs
import selfdev


def _repo_arg(mock_gh):
    """Return the --repo value passed to the mocked gh call, positionally or by keyword."""
    call = mock_gh.call_args
    args = list(call.args[0]) if call.args else list(call.kwargs.get("args", []))
    return args[args.index("--repo") + 1]


class TestGitIssueNoRepoFallback(unittest.TestCase):
    def test_issue_view_falls_back_to_self_repo_when_no_active_repo(self):
        ws = Path(tempfile.mkdtemp())
        (ws / "goober-swarm").mkdir()
        mgr = git_fs.WorkspaceManager(str(ws))

        with mock.patch.object(mgr, "_slug", return_value=""), \
                mock.patch.object(mgr, "_gh") as mock_gh:
            mock_gh.return_value = (0, json.dumps({
                "title": "Test Issue", "state": "open", "labels": [],
                "body": "Test body", "comments": [],
            }))
            result = mgr.issue_view("42")

            self.assertNotIn("The active repo's origin isn't on GitHub", result)
            self.assertIn("Test Issue", result)
            self.assertEqual(_repo_arg(mock_gh), selfdev.SELF_REPO)

    def test_issue_view_uses_active_repo_when_available(self):
        ws = Path(tempfile.mkdtemp())
        d = ws / "goober-swarm"
        d.mkdir()
        subprocess.run(["git", "init", "--initial-branch=main"], cwd=str(d),
                       capture_output=True, text=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/someuser/somerepo.git"],
                       cwd=str(d), capture_output=True, text=True)
        mgr = git_fs.WorkspaceManager(str(ws))

        with mock.patch.object(mgr, "_slug", return_value="someuser/somerepo"), \
                mock.patch.object(mgr, "_gh") as mock_gh:
            mock_gh.return_value = (0, json.dumps({
                "title": "Active Repo Issue", "state": "open", "labels": [],
                "body": "Active body", "comments": [],
            }))
            result = mgr.issue_view("42")

            self.assertIn("Active Repo Issue", result)
            self.assertEqual(_repo_arg(mock_gh), "someuser/somerepo")

    def test_issue_view_invalid_number(self):
        ws = Path(tempfile.mkdtemp())
        (ws / "goober-swarm").mkdir()
        mgr = git_fs.WorkspaceManager(str(ws))
        with mock.patch.object(mgr, "_slug", return_value=""):
            self.assertIn("[GIT ERROR]", mgr.issue_view("not-a-number"))

    def test_issue_view_non_digit(self):
        ws = Path(tempfile.mkdtemp())
        (ws / "goober-swarm").mkdir()
        mgr = git_fs.WorkspaceManager(str(ws))
        self.assertIn("[GIT ERROR]", mgr.issue_view("42x"))
