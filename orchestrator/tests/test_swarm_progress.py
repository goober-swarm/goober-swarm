"""What kept the swarm from finishing work on its own (tasks for issues #44, #47, #51, #55, 2026-12-13/14):

- a lead answering "@WAIT" (as the help text writes it) was told it used no tags and replaced after two nudges;
- a Goober that led and also did a part got the lead's budgets on the part, and a reroute of the part took the lead;
- a lead's test run piped to `tail` counted as reading files;
- helpers said "the @READ tools aren't available" and their parts closed with nothing done;
- tasks running at once shared one checkout, and finished tasks often had no pull request.

Standard library only:  python3 -m unittest discover -s orchestrator/tests -v
"""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from harness import Harness, P, git_fs


class BareTagTests(unittest.TestCase):
    def test_bare_tags_parse(self):
        found = [(c.group(1), c.group(2)) for c in P.CMD_RE.finditer("@WAIT\n@DIFF\n@DONE:ok\n@READ: a.py")]
        self.assertEqual(found, [("WAIT", ""), ("DIFF", ""), ("DONE", "ok"), ("READ", "a.py")])

    def test_prose_after_a_tag_word_is_not_a_tag(self):
        self.assertEqual(list(P.CMD_RE.finditer("@WAITING for s1\n@DONEish")), [])


class LeadWaitsTests(unittest.IsolatedAsyncioTestCase):
    async def _split(self, h):
        tid = h.task()
        await h.handle(tid, "BLOOP", "do it")
        h.queued("SPLAT")
        return tid

    async def test_bare_wait_keeps_the_lead(self):
        async with Harness(scripts={"BLOOP": ["@SPLIT:build y|y.py", "@WAIT", "@WAIT", "@WAIT"]}) as h:
            tid = await self._split(h)
            for _ in range(3):
                await h.handle(tid, "BLOOP", "Subtask s9 DONE by X: ok")
            self.assertEqual(h.swarm.tasks[tid]["lead"], "BLOOP")
            self.assertEqual(h.queued("BLOOP"), [])
            self.assertFalse([m for m in h.messages(kind="REROUTE")])

    async def test_prose_while_parts_run_is_waiting(self):
        async with Harness(scripts={"BLOOP": ["@SPLIT:build y|y.py"] + ["I'll wait for the parts."] * 4}) as h:
            tid = await self._split(h)
            for _ in range(4):
                await h.handle(tid, "BLOOP", "Subtask s9 DONE by X: ok")
            self.assertEqual(h.swarm.tasks[tid]["lead"], "BLOOP")
            self.assertEqual(h.queued("BLOOP"), [])


class LeadDoingAPartTests(unittest.IsolatedAsyncioTestCase):
    async def test_part_turn_has_no_lead_budget_and_reports_the_part(self):
        reads = "\n".join(f"@READ:f{i}.py" for i in range(P.LEAD_READ_BUDGET + 2))
        async with Harness(scripts={"BLOOP": [reads, "@DONE:part done"]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            sid = h.swarm._new_sub(t, "BLOOP", "BLOOP", "a part")
            await h.handle(tid, "BLOOP", "do the part", "BLOOP", sid)
            (fb,) = h.queued("BLOOP")
            self.assertNotIn("[READ LIMIT]", fb.body)
            await h.handle(fb)
            self.assertEqual(h.swarm._sub(t, sid)["status"], "done")
            self.assertEqual(t["status"], "RUNNING")   # the part's @DONE didn't end the task

    async def test_rerouting_a_part_leaves_the_lead(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP"), scripts={"BLOOP": [("ERROR", "boom")]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            sid = h.swarm._new_sub(t, "BLOOP", "BLOOP", "a part")
            await h.handle(tid, "BLOOP", "do the part", "BLOOP", sid)
            self.assertEqual(t["lead"], "BLOOP")


class LeadRunReadsTests(unittest.IsolatedAsyncioTestCase):
    async def test_piping_a_test_run_into_tail_reads_nothing(self):
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            t["lead_reads"] = [f"x{i}" for i in range(P.LEAD_READ_BUDGET)]
            (h.ws.active_repo / "test_policy.py").write_text("")
            cmd = "python3 -m unittest discover -s . -p test_policy.py -v 2>&1 | tail -5"
            self.assertEqual(h.swarm._lead_run_reads(t, "BLOOP", cmd), [])
            self.assertEqual(h.swarm._lead_run_reads(t, "BLOOP", "cat a.py | tail -5"), ["a.py"])


class LeadReadTests(unittest.IsolatedAsyncioTestCase):
    async def test_paths_that_do_not_exist_cost_nothing_and_a_full_path_is_the_same_file(self):
        async with Harness() as h:
            t, repo = h.swarm.tasks[h.task()], h.ws.active_repo
            for i in range(P.LEAD_READ_BUDGET + 2): self.assertTrue(h.swarm._lead_may_read(t, "BLOOP", f"nope{i}.py"))
            self.assertEqual(t.get("lead_reads", []), [])
            for i in range(P.LEAD_READ_BUDGET + 1): (repo / f"r{i}.py").write_text(f"file {i}")
            may = [h.swarm._lead_may_read(t, "BLOOP", f"r{i}.py") for i in range(P.LEAD_READ_BUDGET + 1)]
            self.assertEqual(may, [True] * P.LEAD_READ_BUDGET + [False])
            self.assertTrue(h.swarm._lead_may_read(t, "BLOOP", f"{repo}/r0.py"))
            self.assertEqual(h.ws.read_file(f"{repo}/r0.py"), "file 0")
            self.assertIn("Not found", h.ws.read_file("/etc/passwd"))
            self.assertIn("Blocked", h.ws.read_file(f"{repo}/../../x"))


class ToolClaimTests(unittest.IsolatedAsyncioTestCase):
    def test_claims_from_the_logs_are_recognised(self):
        for text in ("The UCP `@READ` tools aren’t available in this session, so I can’t read the files.",
                     "Repository read and shell tools are unavailable in this session.",
                     "Requested the Settings UI sections. I have not received their contents yet."):
            self.assertTrue(P.OWN_TOOLS_RE.search(text), text)
        self.assertFalse(P.OWN_TOOLS_RE.search("Added the SearXNG backend; 12 tests pass."))

    def test_codex_style_claims_are_recognised(self):
        for text in ("Issue #113 is available and labeled `goober:ready`, but this session does not provide the Goober "
                     "Swarm `@READ`, `@EDIT`, `@RUN`, or `@GIT` tools. The available workspace is read-only.",
                     "I couldn’t resolve PR #108. The available runtime denied shell access, and no `@GIT` "
                     "branch/commit tools are available here.",
                     "This message does not contain usable Goober Swarm `@`-tag tool output or an actionable task.",
                     "The repository is read-only here."):
            self.assertTrue(P.OWN_TOOLS_RE.search(text), text)
        for text in ("The config does not contain any @property usage.", "The file does not include a license header.",
                     "Fixed the read-only flag on the cache dir; tests pass."):
            self.assertFalse(P.OWN_TOOLS_RE.search(text), text)

    async def test_a_lead_that_still_says_it_has_no_tools_is_replaced_not_blocked(self):
        claim = ("@BLOCKED: this session does not provide the Goober Swarm `@READ`, `@EDIT`, `@RUN`, or `@GIT` tools. "
                 "The available workspace is read-only.")
        async with Harness(names=("BLOOP", "SPLAT"), scripts={"BLOOP": [claim, claim]}) as h:
            tid = h.task(lead="BLOOP")
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "go")
            (fb,) = h.queued("BLOOP")
            self.assertIn("not function tools", fb.body)
            self.assertEqual(t["status"], "RUNNING")
            await h.handle(fb)
            self.assertEqual(t["status"], "RUNNING")       # not ended as BLOCKED
            self.assertEqual(t["lead"], "SPLAT")            # handed to another Goober
            self.assertTrue(h.queued("SPLAT"))

    async def test_helper_done_with_a_tool_claim_is_held_once(self):
        claim = "@DONE:I have not received their contents yet, so I can't report findings."
        async with Harness(scripts={"SPLAT": [claim, claim]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            sid = h.swarm._new_sub(t, "BLOOP", "SPLAT", "inspect")
            await h.handle(tid, "SPLAT", "inspect", "BLOOP", sid)
            (fb,) = h.queued("SPLAT")
            self.assertIn("@READ:path", fb.body)
            self.assertEqual(h.swarm._sub(t, sid)["status"], "running")
            await h.handle(fb)
            self.assertEqual(h.swarm._sub(t, sid)["status"], "done")


def _git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class WorktreeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.repo = self.root / "proj"
        self.repo.mkdir()
        _git("init", "-q", "-b", "main", cwd=self.repo)
        _git("config", "user.email", "t@t", cwd=self.repo)
        _git("config", "user.name", "t", cwd=self.repo)
        (self.repo / "a.py").write_text("A = 1\n")
        _git("add", "-A", cwd=self.repo)
        _git("commit", "-qm", "init", cwd=self.repo)
        self.ws = git_fs.WorkspaceManager(str(self.root))
        self.ws.active_repo = self.repo

    def tearDown(self):
        self._tmp.cleanup()

    def test_each_task_gets_its_own_checkout_and_branch(self):
        a, why = self.ws.task_worktree("task-1")
        b, _ = self.ws.task_worktree("task-2")
        self.assertTrue(a and b and a != b, why)
        self.assertEqual(_git("branch", "--show-current", cwd=a).strip(), "goober/task-1")
        wa = git_fs.WorkspaceManager(str(self.root), repo=a)
        wa.write_file("new.py", "X = 1\n")
        self.assertFalse((Path(b) / "new.py").exists())
        self.assertFalse((self.repo / "new.py").exists())
        self.assertIn("uncommitted", wa.unshipped())
        self.assertFalse(self.ws.remove_task_worktree(a))   # unpushed work stays
        self.assertTrue(self.ws.remove_task_worktree(b))
        self.assertFalse(Path(b).exists())
        self.assertEqual(self.ws.active_repo, self.repo)   # the main checkout is untouched

    def test_a_pinned_workspace_never_saves_the_choice(self):
        a, _ = self.ws.task_worktree("task-3")
        git_fs.WorkspaceManager(str(self.root), repo=a).use_repo("")
        self.assertFalse((self.root / ".goober" / "active_repo").exists())

    def test_issue_shows_title_and_body_even_without_comments(self):
        _git("remote", "add", "origin", "https://github.com/goober-swarm/goober-swarm.git", cwd=self.repo)
        answer = '{"title": "NVIDIA NIM", "state": "OPEN", "labels": [{"name": "goober:ready"}], "body": "### Goal\\nCheck it", "comments": []}'
        with mock.patch.object(self.ws, "_gh", return_value=(0, answer)) as gh:
            res = self.ws.issue_view("#44")
        self.assertIn("--json", gh.call_args.args[0])
        self.assertIn("#44: NVIDIA NIM  [OPEN; goober:ready]", res)
        self.assertIn("Check it", res)

    def test_comments_only_on_goober_swarm_itself(self):
        self.assertIn("only on Goober Swarm", self.ws.issue_comment("5", "hi"))
        self.assertIn("@GIT:ISSUE:number", self.ws.issue_view("abc"))

    def test_issue_create_preserves_multiline_markdown_in_argv(self):
        _git("remote", "add", "origin", "https://github.com/goober-swarm/goober-swarm.git", cwd=self.repo)
        body = "## Summary\n\n- first item\n- second item\n"
        with mock.patch.object(self.ws, "_gh", return_value=(0, "https://github.com/goober-swarm/goober-swarm/issues/123")) as gh:
            res = self.ws.issue_create("  Better issue formatting  ", body)
        self.assertEqual(gh.call_args.args[0], ["issue", "create", "--repo", "goober-swarm/goober-swarm",
                                                "--title", "Better issue formatting", "--body", body])
        self.assertIn("https://github.com/goober-swarm/goober-swarm/issues/123", res)

    def test_issue_create_refuses_non_swarm_repos(self):
        with mock.patch.object(self.ws, "_gh") as gh:
            res = self.ws.issue_create("Title", "Body")
        self.assertIn("only create issues on Goober Swarm", res)
        gh.assert_not_called()

    def test_create_issue_tool_mapping_preserves_markdown_newlines(self):
        import goober_tools
        title = "Better issue formatting"
        body = "## Summary\n\n- first item\n- second item"
        self.assertEqual(goober_tools.to_command("git", {"action": "create_issue", "arg": title + "|" + body}),
                         ("cmd", "GIT", "CREATE_ISSUE:" + title + "|" + body))


class ShipBeforeDoneTests(unittest.IsolatedAsyncioTestCase):
    async def test_done_with_unpushed_work_is_held_then_committed(self):
        async with Harness(scripts={"BLOOP": ["@DONE:all done", "@DONE:all done"]}) as h:
            h.swarm.settings["review"] = False
            tid = h.task()
            t = h.swarm.tasks[tid]
            t["worktree"] = str(h.ws.active_repo)
            ship = mock.AsyncMock(return_value="[GIT OK] pushed. Pull request: https://github.com/o/r/pull/9")
            with mock.patch.object(git_fs.WorkspaceManager, "unshipped", return_value="uncommitted changes (1 file(s))"), \
                    mock.patch.object(h.swarm, "_ship", ship), \
                    mock.patch.object(h.swarm, "task_ws", return_value=None):
                await h.handle(tid, "BLOOP", "do it")
                (fb,) = h.queued("BLOOP")
                self.assertIn("@GIT:COMMIT", fb.body)
                self.assertEqual(t["status"], "RUNNING")
                await h.handle(fb)
            ship.assert_awaited_once()
            self.assertEqual(t["status"], "DONE")
            self.assertIn("pull/9", t["result"])

    async def test_done_with_everything_pushed_finishes(self):
        async with Harness(scripts={"BLOOP": ["@DONE:all done"]}) as h:
            h.swarm.settings["review"] = False
            tid = h.task()
            t = h.swarm.tasks[tid]
            t["worktree"] = str(h.ws.active_repo)
            with mock.patch.object(git_fs.WorkspaceManager, "unshipped", return_value=""), \
                    mock.patch.object(h.swarm, "task_ws", return_value=None):
                await h.handle(tid, "BLOOP", "do it")
            self.assertEqual(t["status"], "DONE")

    async def test_pushed_without_a_pull_request_says_so(self):
        """Leads said "I created a PR" when none existed: the result now states what is really on GitHub."""
        for pr, expect in (("", "no pull request was opened"), ("https://github.com/o/r/pull/3", "Pull request: https")):
            async with Harness(scripts={"BLOOP": ["@DONE:PR created"]}) as h:
                h.swarm.settings["review"] = False
                tid = h.task()
                t = h.swarm.tasks[tid]
                t.update(worktree=str(h.ws.active_repo), pushed="abc", pr=pr)
                with mock.patch.object(git_fs.WorkspaceManager, "unshipped", return_value=""), \
                        mock.patch.object(h.swarm, "task_ws", return_value=None):
                    await h.handle(tid, "BLOOP", "do it")
                self.assertEqual(t["status"], "DONE")
                self.assertIn(expect, t["result"])


if __name__ == "__main__":
    unittest.main()


class PolicyQuietTests(unittest.IsolatedAsyncioTestCase):
    async def test_policy_checks_stay_out_of_the_task(self):
        """Each tool call logged "POLICY … observational deny" into the task: noise that read as a refusal."""
        async with Harness(scripts={"BLOOP": ["@RUN:true"]}) as h:
            h.swarm.settings["run_mode"] = "all"
            with mock.patch.dict("os.environ", {"GOOBER_POLICY_LOG": str(h.repo.parent / "policy.jsonl")}):
                tid = h.task()
                await h.handle(tid, "BLOOP", "do it")
            self.assertEqual(h.messages(kind="POLICY"), [])
            self.assertTrue(h.messages(kind="RUN"))


class SlowGooberTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_goober_that_just_went_quiet_is_picked_last(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            before = {n: sw._prescore(n, "x") for n in ("SPLAT", "ZORP")}
            sw._on_turn("SPLAT", "TIMEOUT")
            self.assertTrue(sw._slow_now("SPLAT"))
            self.assertLess(sw._prescore("SPLAT", "x"), before["SPLAT"] - 0.4)
            self.assertEqual(sw._candidates("x", exclude=("BLOOP",), n=1), ["ZORP"])
            self.assertFalse(sw._slow_now("SPLAT", now=sw.stats["SPLAT"]["timeout_at"] + P.SLOW_COOLDOWN + 1))
            sw._on_turn("SPLAT", "OK")
            self.assertFalse(sw._slow_now("SPLAT"))


class AnswerRateTests(unittest.IsolatedAsyncioTestCase):
    async def test_goobers_that_answer_rank_above_ones_that_go_quiet(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            for v in ("OK", "TIMEOUT", "OK", "TIMEOUT", "OK", "TIMEOUT"): sw._on_turn("ZORP", v)
            for _ in range(6): sw._on_turn("SPLAT", "OK")
            sw.stats["ZORP"].pop("timeout_at")      # not benched right now: only the answer rate differs
            self.assertGreater(sw._reliability("SPLAT"), sw._reliability("ZORP") + 0.15)
            self.assertEqual(sw._candidates("x", exclude=("BLOOP",), n=1), ["SPLAT"])

    async def test_two_silent_turns_in_a_row_bench_longer(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            sw = h.swarm
            sw._on_turn("SPLAT", "TIMEOUT")
            at = sw.stats["SPLAT"]["timeout_at"]
            self.assertFalse(sw._slow_now("SPLAT", now=at + P.SLOW_COOLDOWN + 1))   # once: the usual wait
            sw._on_turn("SPLAT", "TIMEOUT")
            at = sw.stats["SPLAT"]["timeout_at"]
            self.assertTrue(sw._slow_now("SPLAT", now=at + P.SLOW_COOLDOWN + 1))    # twice: three times as long
            self.assertFalse(sw._slow_now("SPLAT", now=at + 3 * P.SLOW_COOLDOWN + 1))

    async def test_server_errors_do_not_sink_the_answer_rate(self):
        # #139: the local OpenCode server failing is not the model's fault. It is remembered ("s") but leaves both
        # the answer rate and the reliability score alone, while usage still counts every request.
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            sw = h.swarm
            for _ in range(6): sw._on_turn("SPLAT", "OK")
            rate, rel = sw._answer_rate("SPLAT"), sw._reliability("SPLAT")
            for _ in range(4): sw._on_turn("SPLAT", "SERVER_ERROR")
            self.assertEqual(sw.stats["SPLAT"]["recent"], "oooooo" + "ssss")
            self.assertEqual(sw._answer_rate("SPLAT"), rate)
            self.assertEqual(sw._reliability("SPLAT"), rel)
            self.assertEqual(sw.usage_for("SPLAT")["today"], 10)          # turns/usage still count normally
            self.assertEqual(len(sw.stats["SPLAT"]["reqs"]), 10)

    async def test_a_streak_of_server_errors_keeps_the_rate_neutral(self):
        # A whole streak of server errors is not a silent model: the smoothed rate stays at one half.
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            for _ in range(10): sw._on_turn("SPLAT", "SERVER_ERROR")
            self.assertEqual(sw.stats["SPLAT"]["recent"], "ssssssssss")
            self.assertEqual(sw._answer_rate("SPLAT"), 0.5)
            self.assertEqual(sw._answer_rate("SPLAT"), sw._answer_rate("ZORP"))

    async def test_mixed_outcomes_exclude_only_server_errors(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            for v in ("OK", "SERVER_ERROR", "TIMEOUT", "OK", "ERROR", "SERVER_ERROR"):
                sw._on_turn("SPLAT", v)
            self.assertEqual(sw.stats["SPLAT"]["recent"], "ostoes")
            # same as the legacy history "otoe" without the server errors: timeouts and model errors still count
            sw.stats.setdefault("ZORP", {})["recent"] = "otoe"
            self.assertEqual(sw._answer_rate("SPLAT"), sw._answer_rate("ZORP"))
            self.assertEqual(sw._answer_rate("SPLAT"), (2 + 1) / (4 + 2))

    async def test_legacy_recent_history_is_read_as_before(self):
        # Histories written before #139 have no "s": their rate is exactly the old formula.
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            h.swarm.stats["SPLAT"] = {"recent": "ooooteeeee"}
            self.assertEqual(h.swarm._answer_rate("SPLAT"), (4 + 1) / (10 + 2))


class StalledTaskRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_stalled_task_retries_with_capped_backoff(self):
        async with Harness() as h:
            sw = h.swarm
            tid = h.task()
            t = sw.tasks[tid]
            delays = [P.STALL_RETRY] * P.STALL_RETRIES + [3600, 7200, 14400, 21600, 21600]
            for n, delay in enumerate(delays, 1):
                sw._stall(t, P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), "BLOOP returned TIMEOUT")
                self.assertEqual(t["status"], "PAUSED")
                self.assertIn(f"in {delay // 3600} h" if delay >= 3600 else f"in {delay // 60} min",
                              h.messages(kind="PAUSED")[-1].body)
                await sw._retry_stalled(now=t["stalled_at"] + delay - 1)  # too soon
                self.assertEqual(t["status"], "PAUSED")
                await sw._retry_stalled(now=t["stalled_at"] + delay + 1)
                self.assertEqual(t["status"], "RUNNING")
                self.assertEqual(t["stall_resumes"], n)
            self.assertEqual(sw._stall_retry_delay(100), P.STALL_BACKOFF_MAX)

    async def test_stalled_retry_waits_until_a_goober_is_usable(self):
        async with Harness() as h:
            sw = h.swarm
            tid = h.task()
            t = sw.tasks[tid]
            sw._stall(t, P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), "BLOOP returned TIMEOUT")
            at = t["stalled_at"]
            for agent in h.agents.agents.values():
                agent.auth_status = "NEEDS_AUTH"
            await sw._retry_stalled(now=at + P.STALL_RETRY + 1)
            self.assertEqual(t["status"], "PAUSED")
            self.assertEqual(t.get("stall_resumes", 0), 0)
            h.agents.agents["BLOOP"].auth_status = "READY"
            await sw._retry_stalled(now=at + P.STALL_RETRY + 1)
            self.assertEqual(t["status"], "RUNNING")
            self.assertEqual(t["stall_resumes"], 1)

    async def test_a_task_a_person_paused_stays_paused(self):
        async with Harness() as h:
            sw = h.swarm
            tid = h.task()
            await sw.toggle_task(tid)
            self.assertEqual(sw.tasks[tid]["status"], "PAUSED")
            await sw._retry_stalled(now=time.time() + 10 * P.STALL_RETRY)
            self.assertEqual(sw.tasks[tid]["status"], "PAUSED")

    async def test_running_task_without_a_queued_turn_continues_after_restart(self):
        async with Harness() as h:
            sw = h.swarm
            tid = h.task()
            t = sw.tasks[tid]
            t.update(status="PAUSED", restart_resume=True, lead_was_busy=True)
            await sw._resume_after_restart([tid])
            self.assertEqual(t["status"], "RUNNING")
            (continued,) = h.queued("BLOOP")
            self.assertIn("Resuming after a pause/restart", continued.body)
            self.assertTrue(h.messages(kind="SYSTEM", tid=tid))

    async def test_restart_continuation_reroutes_an_unusable_lead(self):
        async with Harness() as h:
            sw = h.swarm
            tid = h.task()
            t = sw.tasks[tid]
            t.update(status="PAUSED", restart_resume=True, lead_was_busy=True)
            h.agents.agents["BLOOP"].auth_status = "NEEDS_AUTH"
            await sw._resume_after_restart([tid])
            self.assertEqual(t["status"], "RUNNING")
            self.assertEqual(t["lead"], "SPLAT")
            (continued,) = h.queued("SPLAT")
            self.assertIn("Resuming after a pause/restart", continued.body)
            self.assertTrue(h.messages(kind="REROUTE", tid=tid))

    async def test_stall_message_reports_failed_handoffs(self):
        """#104: six handoffs failed in a row while many Goobers were READY; don't claim nobody was available."""
        names = ("BLOOP", "SPLAT", "ZORP", "WOBBLE", "JAM", "GOOBER", "SLURP")
        async with Harness(names=names) as h:
            sw = h.swarm
            tid = h.task()
            t = sw.tasks[tid]
            m = P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on")
            for name in names[:-1]:   # each failed _reroute records its Goober in task["failed"]
                self.assertTrue(await sw._reroute(P.Msg(tid, "ORCHESTRATOR", name, "goal", "go on"), t,
                                                  "returned TIMEOUT"))
            self.assertEqual(len(t["failed"]), 6)
            sw._stall(t, m, "GOOBER returned TIMEOUT")
            (paused,) = h.messages(kind="PAUSED", tid=tid)
            self.assertIn("6 handoffs in a row failed", paused.body)
            self.assertNotIn("no other Goober could take over", paused.body)
            self.assertIn(f"in {P.STALL_RETRY // 60} min", paused.body)
            self.assertIn("Press ▶ to carry on", paused.body)
            self.assertEqual(t["status"], "PAUSED")
            self.assertEqual(len(h.swarm.parked[tid]), 1)
            self.assertEqual(sw._stall_retry_delay(t.get("stall_resumes", 0)), P.STALL_RETRY)

    async def test_stall_message_without_reroutes_says_only_why(self):
        async with Harness() as h:
            sw = h.swarm
            tid = h.task()
            t = sw.tasks[tid]
            sw._stall(t, P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), "the orchestrator kept failing")
            (paused,) = h.messages(kind="PAUSED", tid=tid)
            self.assertIn("Paused: the orchestrator kept failing.", paused.body)
            self.assertNotIn("no other Goober could take over", paused.body)
            self.assertNotIn("handoff", paused.body)
            self.assertIn(f"in {P.STALL_RETRY // 60} min", paused.body)
            self.assertEqual(t["status"], "PAUSED")

    async def test_stall_counts_failures_even_when_it_resets_the_failed_list(self):
        """With more than six failures, _stall still forgets the list, but the message reports what happened."""
        names = ("BLOOP", "SPLAT", "ZORP", "WOBBLE", "JAM", "GOOBER", "SLURP", "BLIP")
        async with Harness(names=names) as h:
            sw = h.swarm
            tid = h.task()
            t = sw.tasks[tid]
            for name in names[:-1]:
                self.assertTrue(await sw._reroute(P.Msg(tid, "ORCHESTRATOR", name, "goal", "go on"), t,
                                                  "returned TIMEOUT"))
            self.assertEqual(len(t["failed"]), 7)
            sw._stall(t, P.Msg(tid, "ORCHESTRATOR", "BLIP", "goal", "go on"), "BLIP returned TIMEOUT")
            (paused,) = h.messages(kind="PAUSED", tid=tid)
            self.assertIn("7 handoffs in a row failed", paused.body)
            self.assertNotIn("failed", t)   # existing reset behavior is unchanged


class CommittedDiffTests(unittest.IsolatedAsyncioTestCase):
    async def test_diff_shows_the_branch_once_everything_is_committed(self):
        async with Harness() as h:
            r = h.ws.active_repo
            for a in (["add", "-A"], ["commit", "-qm", "base"], ["update-ref", "refs/remotes/origin/main", "HEAD"]):
                _git(*a, cwd=r)
            (r / "a.py").write_text("print('changed')\n")
            _git("commit", "-qam", "work", cwd=r)
            tid = h.task()
            out = h.swarm._diff(tid, "BLOOP", "")
            self.assertIn("committed on this branch since origin/main", out)
            self.assertIn("+print('changed')", out)
            (r / "a.py").write_text("print('again')\n")
            self.assertIn("uncommitted changes", h.swarm._diff(tid, "BLOOP", ""))


class ResultsFramingTests(unittest.IsolatedAsyncioTestCase):
    async def test_tag_results_are_framed_as_results(self):
        async with Harness(scripts={"BLOOP": ["@READ:a.py"]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            (fb,) = h.queued("BLOOP")
            self.assertTrue(fb.body.startswith("RESULTS of the tags in your last turn"))
            self.assertIn("print('hi')", fb.body)
            self.assertTrue(fb.body.rstrip().endswith("carry on with your next step.]"))


class ReviewBeforeShipTests(unittest.IsolatedAsyncioTestCase):
    async def test_review_runs_first_and_approval_ships(self):
        async with Harness(scripts={"BLOOP": ["@DONE:built it"], "SPLAT": ["@DONE:APPROVED looks right"]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            t.update(worktree=str(h.ws.active_repo), files=["a.py"])
            ship = mock.AsyncMock(return_value="[GIT OK] pushed. Pull request: https://github.com/o/r/pull/12")
            with mock.patch.object(git_fs.WorkspaceManager, "unshipped", return_value="uncommitted changes (1 file(s))"), \
                    mock.patch.object(h.swarm, "_ship", ship), mock.patch.object(h.swarm, "task_ws", return_value=None):
                await h.handle(tid, "BLOOP", "do it")
                ship.assert_not_awaited()                      # not before the review
                review = [s for s in t["subtasks"] if s.get("review")]
                self.assertEqual(len(review), 1)
                (m,) = h.queued(review[0]["to"])
                await h.handle(m)
            ship.assert_awaited_once()
            self.assertEqual(t["status"], "DONE")
            self.assertIn("pull/12", t["result"])
