"""#104: a lead that only hit a provider rate limit keeps its turn while the task has progress.

Waiting uses the provider's own cooldown (AgentState.cooldown_until), not a guessed 15 minutes, and
falls back to the ordinary reroute/stall path when there is no progress or no known cooldown.

Standard library only:  python3 -m unittest discover -s orchestrator/tests -v
"""
import time
import unittest

from harness import Harness, P


class LeadRateWaitTests(unittest.IsolatedAsyncioTestCase):
    def _task(self, h, cooldown=600, steps=2):
        tid = h.task()
        t = h.swarm.tasks[tid]
        t["steps"] = steps
        if cooldown:
            h.agents.get("BLOOP").cooldown_until = time.time() + cooldown
        return tid, t

    async def test_a_lead_rate_limit_with_progress_waits_for_its_provider(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            tid, t = self._task(h)
            until = h.agents.get("BLOOP").cooldown_until
            self.assertTrue(await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), t,
                                              "returned RATE"))
            self.assertEqual(t["lead"], "BLOOP")            # the lead is kept, not handed on
            self.assertEqual(t["status"], "PAUSED")
            self.assertAlmostEqual(t["rate_wait_until"], until, places=3)
            self.assertEqual(t["rate_wait_for"], "BLOOP")
            (parked,) = h.swarm.parked[tid]
            self.assertEqual((parked.target, parked.attempts), ("BLOOP", 0))   # the same message, not a handoff
            self.assertEqual(h.queued("SPLAT"), [])
            self.assertEqual(h.queued("ZORP"), [])
            self.assertEqual(h.messages(kind="REROUTE"), [])
            paused = h.messages(kind="PAUSED")[-1]
            self.assertIn("waits for BLOOP", paused.body)
            self.assertIn("about 10 min", paused.body)

    async def test_a_new_lead_that_hits_its_limit_on_the_handoff_is_not_waited_for(self):
        # task-1797989320453: HONK errored, the lead went to OMNI, OMNI was rate-limited on its first turn and the
        # task paused for OMNI's cooldown. A Goober that never answered as lead is handed on instead.
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            tid, t = self._task(h)
            handoff = "[HANDOFF] You take over as LEAD from HONK, who returned ERROR."
            self.assertTrue(await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", handoff), t,
                                              "returned RATE"))
            self.assertNotEqual(t["status"], "PAUSED")
            self.assertNotIn("rate_wait_for", t)
            self.assertNotEqual(t["lead"], "BLOOP")
            self.assertEqual(len(h.messages(kind="REROUTE")), 1)

    async def test_it_resumes_when_the_cooldown_ends_not_after_the_stall_delay(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            tid, t = self._task(h, cooldown=P.STALL_RETRY + 600)   # longer than the first stall retry
            await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), t, "returned RATE")
            at = t["stalled_at"]
            await sw._retry_stalled(now=at + P.STALL_RETRY + 1)    # the stall delay alone would resume here
            self.assertEqual(t["status"], "PAUSED")
            self.assertEqual(h.queued("BLOOP"), [])
            await sw._retry_stalled(now=t["rate_wait_until"] + 1)
            self.assertEqual(t["status"], "RUNNING")
            self.assertNotIn("rate_wait_for", t)
            self.assertNotIn("rate_wait_until", t)
            self.assertEqual([m.target for m in h.queued("BLOOP")], ["BLOOP"])
            self.assertEqual(t["stall_resumes"], 1)

    async def test_the_wait_ends_when_announced_even_if_others_in_the_group_still_rest(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            tid, t = self._task(h, cooldown=900)
            await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), t, "returned RATE")
            self.assertEqual(t["status"], "PAUSED")
            until = t["rate_wait_until"]
            for n in ("SPLAT", "ZORP"):   # the rest of the free group keeps hitting the limit
                h.agents.get(n).cooldown_until = until + 3600
            sw._group = lambda n: "free"
            self.assertGreater(sw._cooldown_left("BLOOP", until + 1), 0)
            await sw._retry_stalled(now=until - 1)
            self.assertEqual(t["status"], "PAUSED")
            await sw._retry_stalled(now=until + 1)
            self.assertEqual(t["status"], "RUNNING")

    async def test_without_progress_the_turn_is_rerouted_as_before(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            tid, t = self._task(h, steps=1)   # only the turn that just hit the limit: nothing to preserve
            self.assertTrue(await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), t,
                                              "returned RATE"))
            self.assertEqual(t["lead"], "SPLAT")
            self.assertEqual(t["status"], "RUNNING")
            self.assertNotIn("rate_wait_for", t)
            self.assertEqual([m.target for m in h.queued("SPLAT")], ["SPLAT"])

    async def test_a_rate_limit_handoff_is_not_counted_against_the_lead_budget(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            tid, t = self._task(h, steps=1)
            t["leads"] = ["BLOOP"]
            await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), t, "returned RATE")
            self.assertEqual(t["leads"], ["BLOOP", "SPLAT"])
            self.assertEqual(t["rate_handoffs"], 1)
            await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "SPLAT", "goal", "go on"), t, "returned TIMEOUT")
            self.assertEqual(t["rate_handoffs"], 1)   # a silent lead still counts

    async def test_without_a_known_cooldown_the_turn_is_rerouted(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            tid, t = self._task(h, cooldown=0)
            self.assertEqual(sw._cooldown_left("BLOOP"), 0.0)
            self.assertTrue(await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), t,
                                              "returned RATE"))
            self.assertEqual(t["lead"], "SPLAT")
            self.assertNotIn("rate_wait_for", t)

    async def test_a_helper_part_is_not_held_for_the_lead(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            tid, t = self._task(h)
            sid = sw._new_sub(t, "BLOOP", "BLOOP", "do it")
            await sw._reroute(P.Msg(tid, "BLOOP", "BLOOP", "goal", "go on", sid), t, "returned RATE")
            self.assertNotEqual(t["status"], "PAUSED")
            self.assertEqual(sw._sub(t, sid)["to"], "SPLAT")   # the part moves on, the lead stays
            self.assertEqual(t["lead"], "BLOOP")


if __name__ == "__main__":
    unittest.main()
