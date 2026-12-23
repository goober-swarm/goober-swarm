"""Task checkout from issue/PR URLs for Goober Swarm's own repo (issue #165)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("GOOBER_SELF_REPO", "goober-swarm/goober-swarm")

import protocol as P
import selfdev as SD


class IssueUrlCheckout(unittest.TestCase):
    def test_recognizes_self_repo_issue_url(self):
        url = "work on https://github.com/goober-swarm/goober-swarm/issues/162"
        self.assertTrue(P.ISSUE_URL_RE.search(url))

    def test_recognizes_self_repo_pr_url(self):
        url = "https://github.com/goober-swarm/goober-swarm/pull/9"
        self.assertTrue(P.PR_URL_RE.search(url))

    def test_unrelated_repo_issue_url_not_recognized(self):
        url = "https://github.com/other/repo/issues/1"
        self.assertIsNone(P.ISSUE_URL_RE.search(url))
        self.assertIsNone(P.PR_URL_RE.search(url))

    def test_unrelated_repo_pr_url_not_recognized(self):
        url = "https://github.com/foo/bar/pull/2"
        # PR_URL_RE matches any repo's pull link; recognition of a self-repo PR goes
        # through pr_url_for_repo, which rejects foreign repos (issue #165).
        self.assertIsNone(P.pr_url_for_repo(url, SD.SELF_REPO))


if __name__ == "__main__":
    unittest.main()
