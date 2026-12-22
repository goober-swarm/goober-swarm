"""Target-repository workspace isolation and push-gate guard tests."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import git_fs  # noqa: E402
import selfdev  # noqa: E402


def git(cwd, *args):
    result = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    if result.returncode:
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout.strip()


class MultiRepositoryWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.repo = self.root / "source" / "owner" / "repo"
        self.repo.mkdir(parents=True)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Workspace Test")
        git(self.repo, "config", "user.email", "workspace@example.invalid")
        (self.repo / "README.md").write_text("target repository\n", encoding="utf-8")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "-q", "-m", "initial")
        git(self.repo, "remote", "add", "origin", "https://github.com/owner/repo.git")
        git(self.repo, "update-ref", "refs/remotes/origin/main", git(self.repo, "rev-parse", "main"))
        self.manager = git_fs.WorkspaceManager(str(self.root))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_target_task_uses_its_own_clone_worktree_and_branch(self):
        self.manager.prepare_target_repo = lambda slug: (str(self.repo), "") if slug == "owner/repo" else ("", "not allowlisted")
        guarded, why = git_fs.WorkspaceManager._install_target_push_guard(self.repo)
        self.assertTrue(guarded, why)

        path, why = self.manager.task_worktree_for("owner/repo", "task-123")
        self.assertTrue(path, why)
        worktree = Path(path)
        self.assertNotEqual(worktree.resolve(), self.repo.resolve())
        self.assertEqual(Path(git(worktree, "rev-parse", "--show-toplevel")).resolve(), worktree.resolve())
        self.assertEqual(git(worktree, "branch", "--show-current"), selfdev.task_branch("task-123"))
        self.assertEqual((worktree / "README.md").read_text(encoding="utf-8"), "target repository\n")
        self.assertTrue((self.repo / ".git" / "hooks" / "pre-push").is_file())

        pinned = git_fs.WorkspaceManager(str(self.root), repo=path, expected_repo="owner/repo")
        self.assertEqual(pinned.expected_repo, "owner/repo")
        self.assertEqual(pinned._slug(), "owner/repo")
        self.assertTrue(self.manager.remove_task_worktree(path))

    def test_wrong_expected_origin_fails_before_any_github_or_push_operation(self):
        pinned = git_fs.WorkspaceManager(str(self.root), repo=str(self.repo), expected_repo="owner/other")
        result = pinned.git_commit_and_push("must not push", selfdev.task_branch("task-123"), "task-123")
        self.assertIn("Expected repository owner/other", result)
        self.assertNotIn("[GIT OK]", result)

    def test_target_push_guard_refuses_direct_push(self):
        guarded, why = git_fs.WorkspaceManager._install_target_push_guard(self.repo)
        self.assertTrue(guarded, why)
        hook = self.repo / ".git" / "hooks" / "pre-push"
        result = subprocess.run([str(hook)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("direct pushes are refused", result.stderr)
