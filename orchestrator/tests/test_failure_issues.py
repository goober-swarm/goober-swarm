"""The swarm files its own repeated failures as triage issues (#98), without any task's private content."""
import asyncio
import tempfile
import unittest
from pathlib import Path

import failure_issues as F
import protocol as P
from harness import Harness, FakeAgents


class FakeGitHub:
    def __init__(self, open_issues=(), pages=None):
        self.calls, self.open = [], list(open_issues)
        self.pages = pages          # optional {page number: open issues}; GET returns that page
        self.fail = False           # when set, the open-issues lookup fails

    def api(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            if self.fail: return False, "GitHub lookup failed"
            if self.pages is not None:
                query = path.split("?", 1)[1] if "?" in path else ""
                params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
                return True, self.pages.get(int(params.get("page", 1)), [])
            return True, self.open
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

    def _draft(self):
        for _ in range(F.STALL_THRESHOLD - 1): self.r.stall("BLIP returned TIMEOUT")
        return self.r.stall("BLIP returned TIMEOUT")

    def _issue_posts(self):
        return [c for c in self.gh.calls if c[0] == "POST" and c[1].endswith("/issues")]

    def test_an_open_duplicate_with_any_label_stops_a_new_issue(self):
        d = self._draft()
        self.gh.open = [{"title": d["title"], "html_url": "https://github.com/o/r/issues/7",
                         "labels": [{"name": "goober"}]}]
        self.assertEqual(self.r.file(d), "https://github.com/o/r/issues/7")
        self.assertEqual(self._issue_posts(), [])
        self.assertEqual(self.r.state["last_error"], "")

    def test_a_duplicate_on_a_later_page_is_found(self):
        d = self._draft()
        first = [{"title": f"unrelated {i}", "html_url": f"https://github.com/o/r/issues/{i}"}
                 for i in range(100)]
        self.gh.pages = {1: first, 2: [{"title": d["title"], "html_url": "https://github.com/o/r/issues/42"}]}
        self.assertEqual(self.r.file(d), "https://github.com/o/r/issues/42")
        self.assertEqual(self._issue_posts(), [])
        gets = [c for c in self.gh.calls if c[0] == "GET"]
        self.assertEqual(len(gets), 2)                       # page 1 was full, so page 2 was checked

    def test_a_pull_request_with_the_same_title_is_ignored(self):
        d = self._draft()
        self.gh.open = [{"title": d["title"], "html_url": "https://github.com/o/r/pull/5",
                         "pull_request": {"url": "https://api.github.com/repos/o/r/pulls/5"}}]
        self.assertEqual(self.r.file(d), "https://github.com/o/r/issues/1")
        self.assertEqual(len(self._issue_posts()), 1)

    def test_a_failed_lookup_files_nothing_and_can_be_retried(self):
        d = self._draft()
        self.gh.fail = True
        self.assertEqual(self.r.file(d), "")
        self.assertEqual(self._issue_posts(), [])
        self.assertTrue(self.r.state["last_error"])
        self.gh.fail = False
        self.gh.calls.clear()
        self.assertEqual(self.r.file(d), "https://github.com/o/r/issues/1")
        self.assertEqual(len(self._issue_posts()), 1)
        self.assertEqual(self.r.state["last_error"], "")

    def test_state_survives_a_restart(self):
        for _ in range(F.THRESHOLD): self.r.turn("ZORP", "TIMEOUT")
        again = F.FailureReporter(gh=self.gh, repo="o/r", path=self.r.path, clock=lambda: self.now)
        self.assertIsNone(again.turn("ZORP", "TIMEOUT"))   # already filed this week

    def _file_drafts(self, drafts):
        """Reporter methods draft issues; file() posts them (as protocol.py does)."""
        for d in drafts:
            if d: self.r.file(d)

    def test_gate_failures_reach_threshold_then_file(self):
        drafts = [self.r.gate("ZORP", model="m1") for _ in range(F.THRESHOLD)]
        self.assertEqual(len([d for d in drafts if d]), 1)
        self.assertIsNone(drafts[0])
        self.assertIsNotNone(drafts[F.THRESHOLD - 1])
        self._file_drafts(drafts)
        posts = self._issue_posts()
        self.assertEqual(len(posts), 1)
        self.assertIn("ZORP", posts[0][2]["title"])
        self.assertIn("m1", posts[0][2]["title"])
        self.assertIn("verify gate keeps failing", posts[0][2]["title"])
        self.assertIn("5 times", posts[0][2]["body"])

    def test_gate_issue_names_only_goober_model_kind_count(self):
        drafts = [self.r.gate("ZORP", model="m1", reason="/etc/secret: command failed")
                  for _ in range(F.THRESHOLD)]
        self._file_drafts(drafts)
        posts = self._issue_posts()
        self.assertEqual(len(posts), 1)
        title, body = posts[0][2]["title"], posts[0][2]["body"]
        self.assertIn("ZORP", title)
        self.assertIn("m1", title)
        self.assertNotIn("/etc/secret", title + body)
        self.assertNotIn("command failed", title + body)

    def test_edit_format_errors_reach_threshold_then_file(self):
        drafts = [self.r.edit_format("ZORP", model="m2") for _ in range(F.THRESHOLD)]
        self.assertEqual(len([d for d in drafts if d]), 1)
        self._file_drafts(drafts)
        posts = self._issue_posts()
        self.assertEqual(len(posts), 1)
        self.assertIn("ZORP", posts[0][2]["title"])
        self.assertIn("m2", posts[0][2]["title"])
        self.assertIn("edit format errors", posts[0][2]["title"])
        self.assertIn("5 times", posts[0][2]["body"])

    def test_edit_format_issue_names_only_goober_model_kind_count(self):
        drafts = [self.r.edit_format("ZORP", model="m2", reason="path/to/file: bad hunk")
                  for _ in range(F.THRESHOLD)]
        self._file_drafts(drafts)
        posts = self._issue_posts()
        self.assertEqual(len(posts), 1)
        title, body = posts[0][2]["title"], posts[0][2]["body"]
        self.assertIn("ZORP", title)
        self.assertIn("m2", title)
        self.assertNotIn("path/to/file", title + body)
        self.assertNotIn("bad hunk", title + body)
        self.assertNotIn("SEARCH", title + body)
        self.assertNotIn("REPLACE", title + body)

    def test_tool_errors_reach_threshold_then_file(self):
        drafts = [self.r.tool_error("ZORP", model="m3") for _ in range(F.THRESHOLD)]
        self.assertEqual(len([d for d in drafts if d]), 1)
        self._file_drafts(drafts)
        posts = self._issue_posts()
        self.assertEqual(len(posts), 1)
        self.assertIn("ZORP", posts[0][2]["title"])
        self.assertIn("m3", posts[0][2]["title"])
        self.assertIn("tool errors", posts[0][2]["title"])
        self.assertIn("5 times", posts[0][2]["body"])

    def test_tool_error_issue_names_only_goober_model_kind_count(self):
        drafts = [self.r.tool_error("ZORP", model="m3", reason="fs: /tmp/secret: denied")
                  for _ in range(F.THRESHOLD)]
        self._file_drafts(drafts)
        posts = self._issue_posts()
        self.assertEqual(len(posts), 1)
        title, body = posts[0][2]["title"], posts[0][2]["body"]
        self.assertIn("ZORP", title)
        self.assertIn("m3", title)
        self.assertNotIn("/tmp/secret", title + body)
        self.assertNotIn("denied", title + body)

    def test_refusals_that_work_do_not_count_as_failures(self):
        # [OWNED], [DELEGATE], denied approvals: handled edits that aren't failures
        drafts = [self.r.edit_format("ZORP", model="m4", reason="[OWNED] /some/file: busy")
                  for _ in range(F.THRESHOLD)]
        self.assertFalse(any(drafts))
        drafts = [self.r.tool_error("ZORP", model="m4", reason="[DELEGATE] /some/file: handed off")
                  for _ in range(F.THRESHOLD)]
        self.assertFalse(any(drafts))
        self.assertEqual(self._issue_posts(), [])

    def test_denied_approval_and_disabled_reasons_do_not_count(self):
        # Production denial strings are prefixed [RUN DENIED]/[RUN DISABLED]/[GIT DISABLED], not [DENIED].
        for reason in ("[RUN DENIED] The user did not allow `rm x`.",
                       "[RUN DISABLED] Running commands is turned off by the user.",
                       "[GIT DISABLED] Git commands are turned off by the user.",
                       "[READ LIMIT] Not read: six files already.",
                       "[WRITE LIMIT] Not written: lead write budget."):
            drafts = [self.r.tool_error("ZORP", model="m4", reason=reason) for _ in range(F.THRESHOLD)]
            self.assertFalse(any(drafts), reason)
        self.assertEqual(self._issue_posts(), [])
        # An anchored refusal, not the word [OWNED] somewhere in a gate's test output.
        drafts = [self.r.gate("ZORP", model="m4",
                              reason="test output mentioned [OWNED] but the verify gate really failed")
                  for _ in range(F.THRESHOLD)]
        self.assertEqual(len([d for d in drafts if d]), 1)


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
            tid = h.task(goal="my private plan for acme corp", lead="SPLAT")
            for _ in range(F.THRESHOLD): h.swarm._on_turn("SPLAT", "TIMEOUT")
            feed = []
            for _ in range(200):
                await asyncio.sleep(0.01)
                feed = [m for m in h.swarm.db.load_task_messages(tid) if "Filed issue:" in m["body"]]
                if feed: break
            posts = [c for c in gh.calls if c[0] == "POST" and c[1].endswith("/issues")]
            self.assertEqual(len(posts), 1)
            self.assertIn("SPLAT", posts[0][2]["title"])
            self.assertNotIn("acme", str(posts[0][2]))
            # #242: the task feed links to the filed issue (no private task content).
            self.assertEqual(len(feed), 1)
            self.assertIn("https://github.com/o/r/issues/1", feed[0]["body"])
            self.assertNotIn("acme", feed[0]["body"])

    async def test_existing_issue_linked_in_feed(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
            gh = FakeGitHub(open_issues=[{"title": "SPLAT (fake) keeps going quiet", "html_url": "https://github.com/o/r/issues/9"}])
            h.swarm.reporter = F.FailureReporter(gh=gh, repo="o/r", path=Path(tmp.name) / "f.json")
            tid = h.task(goal="goal", lead="SPLAT")
            # Draft the same title the reporter would file for this failure.
            draft = None
            for _ in range(F.THRESHOLD): draft = h.swarm.reporter.turn("SPLAT", "TIMEOUT", "fake") or draft
            self.assertTrue(draft)
            h.swarm._file_issue(draft, tid)
            feed = []
            for _ in range(200):
                await asyncio.sleep(0.01)
                feed = [m for m in h.swarm.db.load_task_messages(tid) if "Filed issue:" in m["body"]]
                if feed: break
            self.assertEqual(len(feed), 1)
            self.assertIn("https://github.com/o/r/issues/9", feed[0]["body"])
            posts = [c for c in gh.calls if c[0] == "POST" and c[1].endswith("/issues")]
            self.assertEqual(posts, [])

    async def test_failed_filing_posts_no_feed_line(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
            gh = FakeGitHub(); gh.fail = True
            h.swarm.reporter = F.FailureReporter(gh=gh, repo="o/r", path=Path(tmp.name) / "f.json")
            tid = h.task(goal="goal", lead="SPLAT")
            draft = None
            for _ in range(F.THRESHOLD): draft = h.swarm.reporter.turn("SPLAT", "TIMEOUT", "fake") or draft
            h.swarm._file_issue(draft, tid)
            await asyncio.sleep(0.05)
            feed = [m for m in h.swarm.db.load_task_messages(tid) if "Filed issue:" in m["body"]]
            self.assertEqual(feed, [])

    async def test_no_feed_line_when_no_task_known(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
            gh = FakeGitHub()
            h.swarm.reporter = F.FailureReporter(gh=gh, repo="o/r", path=Path(tmp.name) / "f.json")
            tid = h.task(goal="goal", lead="SPLAT")
            draft = None
            for _ in range(F.THRESHOLD): draft = h.swarm.reporter.turn("SPLAT", "TIMEOUT", "fake") or draft
            h.swarm._file_issue(draft, "")   # no task known
            await asyncio.sleep(0.05)
            feed = [m for m in h.swarm.db.load_task_messages(tid) if "Filed issue:" in m["body"]]
            self.assertEqual(feed, [])
            posts = [c for c in gh.calls if c[0] == "POST" and c[1].endswith("/issues")]
            self.assertEqual(len(posts), 1)   # issue still filed, just not linked to a task

    async def test_a_goober_with_two_open_tasks_links_neither(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            one = h.task(goal="one", lead="SPLAT")
            self.assertEqual(h.swarm._task_for_agent("SPLAT"), one)
            h.task(goal="two", lead="SPLAT")
            self.assertEqual(h.swarm._task_for_agent("SPLAT"), "")
            self.assertEqual(h.swarm._task_for_agent("BLOOP"), "")

    async def test_issue_link_persists_after_restart(self):
        # The link is a task feed message in the DB; a fresh orchestrator reloads it.
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
            gh = FakeGitHub()
            h.swarm.reporter = F.FailureReporter(gh=gh, repo="o/r", path=Path(tmp.name) / "f.json")
            tid = h.task(goal="goal", lead="SPLAT")
            draft = None
            for _ in range(F.THRESHOLD): draft = h.swarm.reporter.turn("SPLAT", "TIMEOUT", "fake") or draft
            h.swarm._file_issue(draft, tid)
            feed = []
            for _ in range(200):
                await asyncio.sleep(0.01)
                feed = [m for m in h.swarm.db.load_task_messages(tid) if "Filed issue:" in m["body"]]
                if feed: break
            # Simulate restart: new orchestrator over the same DB.
            agents2 = FakeAgents(("BLOOP", "SPLAT"))
            swarm2 = P.SwarmOrchestrator(agents2, h.ws, h.db)
            feed = [m for m in swarm2.db.load_task_messages(tid) if "Filed issue:" in m["body"]]
            self.assertEqual(len(feed), 1)
            self.assertIn("https://github.com/o/r/issues/1", feed[0]["body"])


if __name__ == "__main__":
    unittest.main()
