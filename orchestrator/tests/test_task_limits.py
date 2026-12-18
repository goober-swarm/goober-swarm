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

    async def test_stalled_time_does_not_count_against_the_time_budget_on_retry(self):
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            stalled_at = time.time() - (P.TASK_LIMITS["minutes"] + 10) * 60
            t.update(status="PAUSED", paused_at=stalled_at, stalled_at=stalled_at, opened_at=stalled_at - 30)
            self.assertIn("minutes", O._over_limit(t))

            await h.swarm._retry_stalled(now=time.time())

            self.assertEqual(t["status"], "RUNNING")
            self.assertEqual(O._over_limit(t), "")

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
