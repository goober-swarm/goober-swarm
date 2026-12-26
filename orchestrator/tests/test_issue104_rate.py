"""#104: a RATE verdict (the free-tier rate limit) counts in lead selection and reroutes, not only a TIMEOUT.

A rate limit is temporary provider exhaustion, so it ranks a Goober down (the same weight a provider
cooldown already had) instead of excluding it, and the penalty expires: it is not a ban.

Standard library only:  python3 -m unittest discover -s orchestrator/tests -v
"""
import asyncio
import unittest
from unittest import mock

from harness import Harness, P


class RateLimitScoringTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_rate_limit_counts_against_the_lead_vote(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            before = sw._prescore("SPLAT", "x", role="lead")
            self.assertEqual(before, sw._prescore("ZORP", "x", role="lead"))   # equal until a verdict differs
            sw._on_turn("SPLAT", "RATE")
            self.assertTrue(sw._rate_now("SPLAT"))
            self.assertLess(sw._prescore("SPLAT", "x", role="lead"), before - 0.5)
            self.assertEqual(sw._candidates("x", exclude=("BLOOP",), n=1, role="lead"), ["ZORP"])

    async def test_a_reroute_goes_to_a_goober_that_can_start_now(self):
        # task-1798318618435: the part went to GOOBER, who looked idle while its last reply's tests ran, and waited minutes
        for how in ("working", "queued"):
            async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
                sw = h.swarm
                tid = h.task()
                self.assertEqual(sw._candidates("goal", exclude=("BLOOP",), n=1), ["SPLAT"])
                if how == "working": sw.working.add("SPLAT")
                else: sw.queues.setdefault("SPLAT", asyncio.Queue()).put_nowait(P.Msg("other", "USER", "SPLAT", "g", "b"))
                sw._load = lambda name: 0   # SPLAT stays the better one
                self.assertTrue(await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), sw.tasks[tid], "returned ERROR"))
                self.assertEqual(sw.tasks[tid]["lead"], "ZORP", how)

    async def test_a_rate_limit_reroutes_to_a_goober_that_is_not_rate_limited(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            sw = h.swarm
            tid = h.task()
            t = sw.tasks[tid]
            self.assertEqual(sw._candidates("goal", exclude=("BLOOP",), n=1), ["SPLAT"])   # tie: first in roster
            sw._on_turn("SPLAT", "RATE")
            self.assertTrue(await sw._reroute(P.Msg(tid, "ORCHESTRATOR", "BLOOP", "goal", "go on"), t, "returned RATE"))
            self.assertEqual(t["lead"], "ZORP")
            self.assertEqual([m.target for m in h.queued("ZORP")], ["ZORP"])
            self.assertEqual(h.queued("SPLAT"), [])
            self.assertIn("handing to ZORP", h.messages(kind="REROUTE")[-1].body)

    async def test_a_rate_limit_expires_instead_of_banning(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            sw = h.swarm
            before = sw._prescore("SPLAT", "x")
            sw._on_turn("SPLAT", "RATE")
            at = sw.stats["SPLAT"]["limit_at"]
            self.assertTrue(sw._rate_now("SPLAT", now=at + P.RATE_COOLDOWN - 1))
            self.assertFalse(sw._rate_now("SPLAT", now=at + P.RATE_COOLDOWN + 1))
            with mock.patch.object(P.time, "time", return_value=at + P.RATE_COOLDOWN + 1):
                # the limit penalty is gone; only the answer rate still remembers the missed turn
                expected = before - 0.3 * 0.5 * (0.5 - sw._answer_rate("SPLAT"))
                self.assertAlmostEqual(sw._prescore("SPLAT", "x"), expected, places=6)
                self.assertIn("SPLAT", sw._candidates("x", exclude=("BLOOP",), n=6))
