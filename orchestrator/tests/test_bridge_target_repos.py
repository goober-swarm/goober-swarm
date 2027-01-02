"""Issue #267: the bridge's GitHub operations route to each allowlisted target repository.

Target: alice/app with default branch trunk (not the default goober-swarm/goober-swarm / main).
Standard library only:  python3 -m unittest discover -s orchestrator/tests
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import git_fs  # noqa: E402
import selfdev  # noqa: E402


def _git(cwd, *args):
    p = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    if p.returncode:
        raise AssertionError(p.stderr or p.stdout)
    return p.stdout.strip()


def make_repo(path, slug, default_branch="trunk"):
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", default_branch)
    _git(path, "config", "user.name", "T")
    _git(path, "config", "user.email", "t@example.invalid")
    (path / "README.md").write_text("repo\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "init")
    _git(path, "remote", "add", "origin", f"https://github.com/{slug}.git")
    return path


def self_repo_path(root):
    return make_repo(root / "repo", selfdev.SELF_REPO, default_branch="main")


class TargetRepoRoutingTests(unittest.TestCase):
    """alice/app is the target: issue comments, issue creation and PR list/create go there, with base trunk."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.root = Path(self._tmp)
        self.repo = make_repo(self.root / "repo", "alice/app")
        self.ws = git_fs.WorkspaceManager(str(self.root), repo=str(self.repo),
                                          expected_repo="alice/app")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def test_write_target_uses_the_target_slug_without_a_base(self):
        self.assertEqual(self.ws._write_target(), ("alice/app", ""))

    def test_write_target_base_uses_the_target_default_branch_trunk(self):
        with mock.patch.object(self.ws, "_gh", return_value=(0, "trunk\t\t")):
            self.assertEqual(self.ws._write_target(base=True), ("alice/app", "trunk"))

    def test_pr_branch_lookup_targets_alice_app(self):
        answer = '{"headRefName":"goober/task-267","state":"OPEN","isCrossRepository":false}'
        with mock.patch.object(self.ws, "_gh", return_value=(0, answer)) as gh:
            self.assertEqual(self.ws.pr_branch("9", "alice/app"), "goober/task-267")
        self.assertIn("--repo", gh.call_args.args[0])
        self.assertIn("alice/app", gh.call_args.args[0])

    def test_issue_comment_targets_alice_app(self):
        with mock.patch.object(self.ws, "_gh", return_value=(0, "https://github.com/alice/app/issues/267")) as gh:
            res = self.ws.issue_comment("267", "hello")
        self.assertEqual(gh.call_args.args[0],
                         ["issue", "comment", "267", "--repo", "alice/app",
                          "--body", "hello\n\n_Posted by Goober Swarm._"])
        self.assertIn("[GIT OK] Commented on #267", res)
        self.assertIn("https://github.com/alice/app/issues/267", res)

    def test_issue_create_targets_alice_app(self):
        with mock.patch.object(self.ws, "_gh", return_value=(0, "https://github.com/alice/app/issues/5")) as gh:
            res = self.ws.issue_create("Title", "Body")
        self.assertEqual(gh.call_args.args[0],
                         ["issue", "create", "--repo", "alice/app", "--title", "Title", "--body", "Body"])
        self.assertIn("https://github.com/alice/app/issues/5", res)

    def test_pr_list_and_create_target_alice_app_and_use_trunk_as_base(self):
        answers = [(0, "trunk\t\t"), (1, "no open pull requests"), (0, "https://github.com/alice/app/pull/9")]
        with mock.patch.object(self.ws, "_gh", side_effect=answers) as gh:
            ok, info = self.ws._self_pr("goober/task-267", "Fix", "Body")
        self.assertTrue(ok, info)
        list_args = gh.call_args_list[1].args[0]
        self.assertIn("--repo", list_args)
        self.assertIn("alice/app", list_args)
        create_args = gh.call_args_list[2].args[0]
        self.assertIn("--repo", create_args)
        self.assertIn("alice/app", create_args)
        self.assertIn("--base", create_args)
        self.assertIn("trunk", create_args)
        self.assertIn("goober/task-267", create_args)
        self.assertIn("https://github.com/alice/app/pull/9", info)

    def test_open_pr_on_the_target_workspace_uses_alice_app_and_trunk(self):
        _git(self.repo, "checkout", "-q", "-b", "goober/task-267")
        answers = [(0, "trunk\t\t"), (1, "no open pull requests"), (0, "https://github.com/alice/app/pull/9")]
        real_git = git_fs.WorkspaceManager._git

        def fake_git(self, args, cwd=None, timeout=300):
            if args[:1] == ["ls-remote"]:
                return (0, "0123456789abcdef")
            return real_git(self, args, cwd=cwd, timeout=timeout)

        with mock.patch.object(git_fs.WorkspaceManager, "_git", fake_git), \
                mock.patch.object(self.ws, "_gh", side_effect=answers) as gh:
            res = self.ws.open_pr("Fix", "Body")
        create_args = gh.call_args_list[2].args[0]
        self.assertIn("--repo", create_args)
        self.assertIn("alice/app", create_args)
        self.assertIn("--base", create_args)
        self.assertIn("trunk", create_args)
        self.assertIn("https://github.com/alice/app/pull/9", res)

    def test_expected_repo_mismatch_is_refused_before_any_gh_call(self):
        other = make_repo(self.root / "other", "bob/tools")
        ws = git_fs.WorkspaceManager(str(self.root), repo=str(other), expected_repo="alice/app")
        with mock.patch.object(ws, "_gh") as gh:
            res = ws.issue_comment("267", "hi")
        self.assertIn("Expected repository alice/app", res)
        gh.assert_not_called()


class SelfRepoRoutingTests(unittest.TestCase):
    """The default behaviour is unchanged: goober-swarm/goober-swarm, default branch main."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.root = Path(self._tmp)
        self.repo = self_repo_path(self.root)
        self.ws = git_fs.WorkspaceManager(str(self.root), repo=str(self.repo))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def test_issue_comment_targets_the_swarm_repo(self):
        with mock.patch.object(self.ws, "_gh", return_value=(0, "https://github.com/goober-swarm/goober-swarm/issues/267")) as gh:
            res = self.ws.issue_comment("267", "hello")
        self.assertEqual(gh.call_args.args[0],
                         ["issue", "comment", "267", "--repo", selfdev.SELF_REPO,
                          "--body", "hello\n\n_Posted by Goober Swarm._"])
        self.assertIn("[GIT OK] Commented on #267", res)

    def test_issue_create_targets_the_swarm_repo(self):
        with mock.patch.object(self.ws, "_gh", return_value=(0, "https://github.com/goober-swarm/goober-swarm/issues/5")) as gh:
            res = self.ws.issue_create("Title", "Body")
        self.assertEqual(gh.call_args.args[0],
                         ["issue", "create", "--repo", selfdev.SELF_REPO, "--title", "Title", "--body", "Body"])
        self.assertIn("https://github.com/goober-swarm/goober-swarm/issues/5", res)

    def test_pr_list_and_create_use_the_swarm_repo_and_base_main(self):
        answers = [(0, "main\t\t"), (1, "no open pull requests"), (0, "https://github.com/goober-swarm/goober-swarm/pull/9")]
        with mock.patch.object(self.ws, "_gh", side_effect=answers) as gh:
            ok, info = self.ws._self_pr("goober/task-267", "Fix", "Body")
        self.assertTrue(ok, info)
        create_args = gh.call_args_list[2].args[0]
        self.assertIn("--repo", create_args)
        self.assertIn(selfdev.SELF_REPO, create_args)
        self.assertIn("--base", create_args)
        self.assertIn("main", create_args)
        self.assertIn("https://github.com/goober-swarm/goober-swarm/pull/9", info)


class TargetRepoLinkTests(unittest.TestCase):
    def test_pr_url_recognition_is_scoped_to_the_task_repository(self):
        import protocol
        self.assertTrue(protocol.pr_url_for_repo(
            "https://github.com/goober-swarm/goober-swarm/pull/123", selfdev.SELF_REPO))
        link = "https://github.com/alice/app/pull/5"
        self.assertTrue(protocol.pr_url_for_repo(link, "alice/app"))
        self.assertFalse(protocol.pr_url_for_repo(link, "bob/tools"))

    def test_target_clone_checks_use_its_origin_and_default_branch(self):
        root = Path(tempfile.mkdtemp())
        clone = make_repo(root / ".goober" / "repos" / "alice" / "app", "alice/app")
        _git(clone, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        selfdev.install_guard(clone)
        checks = selfdev.clone_checks(root, repo="alice/app")
        self.assertEqual([check["name"] for check in checks if not check["ok"]], [])

        _git(clone, "checkout", "-q", "-b", "side")
        checks = selfdev.clone_checks(root, repo="alice/app")
        self.assertEqual([check["name"] for check in checks if not check["ok"]], ["on default branch"])

    def test_revert_remote_uses_the_target_repository(self):
        calls = []

        def fail_clone(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 1, "", "offline")

        result = selfdev.revert_on_main(["a" * 40], "failed CI", run=fail_clone, repo="alice/app")
        self.assertIn("clone failed", result)
        self.assertIn("https://github.com/alice/app.git", calls[0])


class PullRequestTitle(unittest.TestCase):
    def test_only_the_first_line_of_the_commit_message(self):
        from git_fs import pr_title
        self.assertEqual(pr_title("Fixes #5: a thing (#5)\n\nCo-authored-by: Bot <bot@example.com>"), "Fixes #5: a thing (#5)")
        self.assertEqual(pr_title("\n  one line "), "one line")
        self.assertEqual(len(pr_title("x" * 300)), 200)
        self.assertTrue(pr_title(""))


if __name__ == "__main__":
    unittest.main()
