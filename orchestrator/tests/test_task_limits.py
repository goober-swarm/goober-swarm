"""Per-task circuit breakers (#117): turn, lead-change and time budgets pause a task, lead ping-pong blocks it, and a
@DONE that claims passing tests without a passing run is held (claim-check)."""
import time
import unittest

from harness import Harness, P

O = P.SwarmOrchestrator


def task(**kw):
    t = {"id": "t", "kind": "work", "steps": 0, "opened_steps": 0, "opened_at": time.time(), "leads": ["A"]}
    t.update(kw)
    return t


class BudgetTests(unittest.TestCase):
    def test_within_budget(self):
        self.assertEqual(O._over_limit(task(steps=5, leads=["A", "B", "C"])), "")

    def test_turns_count_from_reopen(self):
        n = P.TASK_LIMITS["turns"]
        self.assertIn("turns", O._over_limit(task(steps=n)))
        self.assertEqual(O._over_limit(task(steps=n + 5, opened_steps=10)), "")

    def test_minutes(self):
        old = time.time() - (P.TASK_LIMITS["minutes"] + 1) * 60
        self.assertIn("minutes", O._over_limit(task(opened_at=old)))

    def test_lead_changes(self):
        leads = [f"G{i}" for i in range(P.TASK_LIMITS["lead_changes"] + 1)]
        self.assertIn("changed hands", O._over_limit(task(leads=leads)))

    def test_rate_limit_handoffs_do_not_use_up_the_lead_budget(self):
        n = P.TASK_LIMITS["lead_changes"]
        leads = [f"G{i}" for i in range(n + 1)]
        self.assertEqual(O._over_limit(task(leads=leads, rate_handoffs=n)), "")
        self.assertIn("changed hands", O._over_limit(task(leads=leads + ["X"], rate_handoffs=0)))
        self.assertIn("changed hands", O._over_limit(task(leads=leads + ["X", "Y"], rate_handoffs=1)))

    def test_task_limits_override(self):
        self.assertIn("turns", O._over_limit(task(steps=3, limits={"turns": 3})))

    def test_chats_have_no_limits(self):
        self.assertEqual(O._over_limit(task(kind="chat", steps=10 ** 6)), "")
        self.assertEqual(O._ping_pong(task(kind="chat", leads=["A", "B"] * 8)), "")


class PingPongTests(unittest.TestCase):
    def test_two_goobers_bouncing(self):
        self.assertIn("bounced between A and B", O._ping_pong(task(leads=["A", "B"] * (P.HANDOFF_WINDOW // 2))))

    def test_short_history_or_enough_goobers(self):
        self.assertEqual(O._ping_pong(task(leads=["A", "B", "A"])), "")
        self.assertEqual(O._ping_pong(task(leads=["A", "B", "C"] * 3)), "")


class ClaimCheckTests(unittest.TestCase):
    def test_claims(self):
        for s in ("All tests pass.", "tests passed", "the suite passes", "CI is green", "unit tests now pass"):
            self.assertTrue(P.CLAIM_RE.search(s), s)
        for s in ("wrote the tests", "added a test for the parser", "tests to be run by CI"):
            self.assertFalse(P.CLAIM_RE.search(s), s)

    def test_hold_once_then_note(self):
        t = task()
        self.assertEqual(O._unbacked_claim(t, "A", "done, tests pass"), "hold")
        self.assertEqual(O._unbacked_claim(t, "A", "done, tests pass"), "note")
        self.assertEqual(O._unbacked_claim(t, "B", "done"), "")

    def test_a_passing_run_backs_the_claim(self):
        self.assertEqual(O._unbacked_claim(task(ran_ok={"A": True}), "A", "all tests pass"), "")


class InTheLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_paused_time_does_not_count_against_the_time_budget(self):
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            paused_at = time.time() - (P.TASK_LIMITS["minutes"] + 10) * 60
            t.update(status="PAUSED", paused_at=paused_at, opened_at=paused_at - 30)
            self.assertIn("minutes", O._over_limit(t))

            await h.swarm.toggle_task(tid)

            self.assertEqual(t["status"], "RUNNING")
            self.assertEqual(O._over_limit(t), "")

    async def test_waiting_for_an_approval_does_not_count_against_the_time_budget(self):
        # #169: #162 waited 3.5 h for a clone approval, then paused at once on its 240-minute budget
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            long_ago = time.time() - (P.TASK_LIMITS["minutes"] + 10) * 60
            t.update(opened_at=long_ago - 60)
            h.swarm.settings["run_mode"] = "ask"
            self.assertIsNone(await h.swarm._request_run(tid, "BLOOP", "make deploy", ""))
            t["waiting_since"] = long_ago   # as if the approval had waited all that time
            self.assertEqual(O._over_limit(t), "")   # the clock is stopped while it waits
            (rid,) = list(h.swarm.pending_runs)
            await h.swarm.decide_run(rid, "deny")
            self.assertNotIn("waiting_since", t)
            self.assertEqual(O._over_limit(t), "")   # only the minute before the wait counts

    async def test_an_ask_stops_the_budget_clock_until_the_user_answers(self):
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            h.swarm._wait_begin(tid)
            t["asking"] = {"agent": "BLOOP", "sub": ""}
            since = t["waiting_since"]
            h.swarm._wait_end(tid)   # still asking: the wait goes on
            self.assertEqual(t["waiting_since"], since)
            t.pop("asking")
            opened = t["opened_at"]
            h.swarm._wait_end(tid)
            self.assertNotIn("waiting_since", t)
            self.assertGreaterEqual(t["opened_at"], opened)

    async def test_a_pause_during_a_wait_is_not_credited_twice(self):
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            now = time.time()
            t.update(status="PAUSED", opened_at=now - 1000, waiting_since=now - 600, paused_at=now - 400)
            await h.swarm.toggle_task(tid)
            # 200 s of waiting before the pause + 400 s of pause: opened_at moves 600 s, and the wait restarts now
            self.assertAlmostEqual(t["opened_at"], now - 400, delta=5)
            self.assertAlmostEqual(t["waiting_since"], now, delta=5)

    def test_the_budget_clock_survives_a_restart(self):
        from db import META_KEYS
        for k in ("opened_at", "opened_steps", "leads", "paused_at", "budget_paused", "waiting_since"):
            self.assertIn(k, META_KEYS)

    async def test_stalled_time_does_not_count_against_the_time_budget_on_retry(self):
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            stalled_at = time.time() - (P.TASK_LIMITS["minutes"] + 10) * 60
            t.update(status="PAUSED", paused_at=stalled_at, stalled_at=stalled_at,
                     opened_at=stalled_at - (P.TASK_LIMITS["minutes"] - 0.5) * 60)
            self.assertIn("minutes", O._over_limit(t))  # wall-clock time in the stalled pause is not task time
            self.assertEqual(O._over_limit(t, now=stalled_at), "")

            await h.swarm._retry_stalled(now=time.time())

            self.assertEqual(t["status"], "RUNNING")
            self.assertEqual(O._over_limit(t), "")

    async def test_stalled_task_at_its_time_limit_is_not_retried(self):
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            stalled_at = time.time()
            t.update(status="PAUSED", paused_at=stalled_at, stalled_at=stalled_at,
                     opened_at=stalled_at - (P.TASK_LIMITS["minutes"] + 1) * 60)

            await h.swarm._retry_stalled(now=stalled_at + P.STALL_RETRY + 1)

            self.assertEqual(t["status"], "PAUSED")
            self.assertIn("minutes", t["budget_paused"])
            self.assertEqual(t.get("stall_resumes", 0), 0)

    async def test_turn_past_the_budget_pauses_and_play_gives_a_fresh_one(self):
        async with Harness(scripts={"BLOOP": ["@READ:a.py", "@READ:a.py"]}) as h:
            tid = h.task(limits={"turns": 2})
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            self.assertEqual(t["status"], "RUNNING")
            (fb,) = h.queued("BLOOP")
            await h.handle(fb)
            self.assertEqual(t["status"], "PAUSED")
            self.assertIn("2 turns", t["budget_paused"])
            self.assertTrue(h.messages(kind="PAUSED", tid=tid))
            await h.swarm.toggle_task(tid)
            self.assertEqual(t["status"], "RUNNING")
            self.assertEqual(t["opened_steps"], t["steps"])
            self.assertEqual(O._over_limit(t), "")

    async def test_reopen_gives_a_fresh_budget(self):
        async with Harness() as h:
            tid = h.task(limits={"turns": 1})
            t = h.swarm.tasks[tid]
            t["status"] = "BLOCKED"
            t["steps"] = 7
            h.swarm._reopen(t)
            self.assertEqual(t["opened_steps"], 7)
            self.assertEqual(O._over_limit(t), "")

    async def test_lead_ping_pong_blocks_on_reroute(self):
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            t["leads"] = ["BLOOP", "SPLAT"] * (P.HANDOFF_WINDOW // 2 - 1) + ["BLOOP"]   # one handoff short
            t["lead"] = "BLOOP"
            h.script("BLOOP", ("TIMEOUT", ""))
            await h.handle(tid, "BLOOP", "go on")
            self.assertEqual(t["status"], "BLOCKED")
            self.assertIn("bounced between BLOOP and SPLAT", t["result"])

    async def test_done_claiming_passing_tests_without_a_run_is_held(self):
        async with Harness(scripts={"BLOOP": ["@DONE:fixed it, all tests pass", "@DONE:fixed it, all tests pass"]}) as h:
            h.swarm.settings["review"] = False
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            self.assertEqual(t["status"], "RUNNING")
            (fb,) = h.queued("BLOOP")
            self.assertIn("[CLAIM CHECK]", fb.body)
            await h.handle(fb)
            self.assertEqual(t["status"], "DONE")
            self.assertIn("unverified", t["result"])


if __name__ == "__main__":
    unittest.main()
