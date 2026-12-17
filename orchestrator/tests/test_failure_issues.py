"""The swarm files its own repeated failures as triage issues (#98), without any task's private content."""
import asyncio
import tempfile
import unittest
from pathlib import Path

import failure_issues as F
from harness import Harness


class FakeGitHub:
    def __init__(self, open_issues=()):
        self.calls, self.open = [], list(open_issues)

    def api(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET": return True, self.open
        if path.endswith("/issues"): return True, {"html_url": "https://github.com/o/r/issues/1"}
        return True, {}


class ReporterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = 1_000_000.0
        self.gh = FakeGitHub()
        self.r = F.FailureReporter(gh=self.gh, repo="o/r", path=Path(self.tmp.name) / "f.json", clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_draft_after_the_threshold_then_quiet_for_a_week(self):
        drafts = [self.r.turn("ZORP", "TIMEOUT", "opencode/x") for _ in range(F.THRESHOLD + 3)]
        got = [d for d in drafts if d]
        self.assertEqual(len(got), 1)
        self.assertEqual(drafts.index(got[0]), F.THRESHOLD - 1)
        self.assertEqual(got[0]["title"], "ZORP (opencode/x) keeps going quiet")
        self.assertIn(f"{F.THRESHOLD} times", got[0]["body"])
        self.assertIsNone(self.r.turn("ZORP", "OK"))
        self.now += F.REFILE_AFTER + 1
        drafts = [self.r.turn("ZORP", "TIMEOUT") for _ in range(F.THRESHOLD)]
        self.assertEqual(len([d for d in drafts if d]), 1)

    def test_daily_cap_and_old_failures_expire(self):
        for name in ("A", "B", "C"):
            for _ in range(F.THRESHOLD): self.r.turn(name, "ERROR")
        self.assertEqual(self.r.state["today"], F.MAX_PER_DAY)
        for _ in range(F.THRESHOLD - 1): self.r.turn("D", "TIMEOUT")
        self.now += F.WINDOW + 1
        self.assertIsNone(self.r.turn("D", "TIMEOUT"))     # the earlier ones are too old to count

    def test_files_with_triage_label_and_skips_an_open_duplicate(self):
        d = self.r.stall("BLIP returned TIMEOUT") or self.r.stall("x") or self.r.stall("y")
        self.assertEqual(self.r.file(d), "https://github.com/o/r/issues/1")
        post = [c for c in self.gh.calls if c[0] == "POST" and c[1].endswith("/issues")][0]
        self.assertEqual(post[2]["labels"], [F.LABEL])
        self.assertNotIn("goober:ready", post[2]["labels"])
        self.gh.open = [{"title": d["title"], "html_url": "https://github.com/o/r/issues/9"}]
        self.gh.calls.clear()
        self.assertEqual(self.r.file(d), "https://github.com/o/r/issues/9")
        self.assertFalse([c for c in self.gh.calls if c[0] == "POST"])

    def test_state_survives_a_restart(self):
        for _ in range(F.THRESHOLD): self.r.turn("ZORP", "TIMEOUT")
        again = F.FailureReporter(gh=self.gh, repo="o/r", path=self.r.path, clock=lambda: self.now)
        self.assertIsNone(again.turn("ZORP", "TIMEOUT"))   # already filed this week


class SwarmHookTests(unittest.IsolatedAsyncioTestCase):
    async def test_turns_feed_the_reporter_and_issue_has_no_task_content(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
            gh = FakeGitHub()
            h.swarm.reporter = F.FailureReporter(gh=gh, repo="o/r", path=Path(tmp.name) / "f.json")
            h.task(goal="my private plan for acme corp")
            for _ in range(F.THRESHOLD): h.swarm._on_turn("SPLAT", "TIMEOUT")
            for _ in range(20):
                await asyncio.sleep(0.01)
                if any(c[0] == "POST" and c[1].endswith("/issues") for c in gh.calls): break
            posts = [c for c in gh.calls if c[0] == "POST" and c[1].endswith("/issues")]
            self.assertEqual(len(posts), 1)
            self.assertIn("SPLAT", posts[0][2]["title"])
            self.assertNotIn("acme", str(posts[0][2]))


if __name__ == "__main__":
    unittest.main()
