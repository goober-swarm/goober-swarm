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

    def test_server_error_is_one_shared_fault_that_blames_the_server(self):
        # Several Goobers/models hitting the local OpenCode server error is ONE server fault: the shared signature
        # reaches the threshold once and the issue never singles out a Goober or a model.
        drafts = [self.r.turn(name, "SERVER_ERROR", model, reason="UnknownError ref err_b06c3ee5")
                  for name, model in (("GLUG", "zai/glm-4.7-flash"), ("WOBBLE", "opencode/nemotron"),
                                      ("ZORP", "opencode/muse"), ("GLUG", "zai/glm-4.7-flash"),
                                      ("WOBBLE", "opencode/nemotron"))]
        got = [d for d in drafts if d]
        self.assertEqual(len(got), 1)
        self.assertEqual(drafts.index(got[0]), F.THRESHOLD - 1)
        self.assertIn("OpenCode", got[0]["title"])
        self.assertIn("server", got[0]["title"].lower())
        self.assertNotIn("GLUG", got[0]["title"])       # not one Goober's fault
        self.assertNotIn("glm", got[0]["title"])        # nor one model's
        self.assertNotIn("retire", got[0]["body"].lower())
        self.assertIn(f"{F.THRESHOLD} times", got[0]["body"])
        self.assertIn("err_b06c3ee5", got[0]["body"])

    def test_server_errors_count_separately_from_model_errors(self):
        for _ in range(F.THRESHOLD): self.r.turn("ZORP", "ERROR", "opencode/x")
        # model ERRORs do not feed the server-error signature: it still needs its own threshold
        drafts = [self.r.turn("ZORP", "SERVER_ERROR") for _ in range(F.THRESHOLD - 1)]
        self.assertFalse([d for d in drafts if d])
        self.assertTrue(self.r.turn("ZORP", "SERVER_ERROR"))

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
    async def test_server_error_issue_carries_the_log_cause_and_not_a_model(self):
        # #139: the orchestrator's diagnosis of the local server goes into the self-filed issue; no Goober or
        # model is named in the title and the task's private content stays out of it.
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
            gh = FakeGitHub()
            h.swarm.reporter = F.FailureReporter(gh=gh, repo="o/r", path=Path(tmp.name) / "f.json")
            h.swarm.agents._oc_reason["SPLAT"] = "OpenCode server error (not the model): dial tcp: connection refused"
            for _ in range(F.THRESHOLD):
                h.swarm._on_turn("SPLAT", "SERVER_ERROR", '{"name": "UnknownError", "ref": "err_x"}')
            for _ in range(20):
                await asyncio.sleep(0.01)
                if any(c[0] == "POST" and c[1].endswith("/issues") for c in gh.calls): break
            posts = [c for c in gh.calls if c[0] == "POST" and c[1].endswith("/issues")]
            self.assertEqual(len(posts), 1)
            self.assertIn("OpenCode", posts[0][2]["title"])
            self.assertNotIn("SPLAT", posts[0][2]["title"])
            self.assertIn("connection refused", posts[0][2]["body"])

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
