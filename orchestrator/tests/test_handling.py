"""Message handling for SwarmOrchestrator (protocol.py), on the scripted harness.

Standard library only:  python3 -m unittest discover -s orchestrator/tests -v
"""
import unittest

from harness import Harness, P


class HandlingTests(unittest.IsolatedAsyncioTestCase):
    async def test_lead_done_in_reply_with_read_is_held(self):
        """A lead cannot say @DONE in the same turn as a @READ, before seeing the result."""
        async with Harness(scripts={"BLOOP": ["@READ:a.py\n@DONE:ok", "@DONE:ok"]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")

            self.assertEqual(t["status"], "RUNNING")
            self.assertFalse(h.messages(kind="DONE", tid=tid))
            fb = h.queued("BLOOP")
            self.assertEqual(len(fb), 1)
            self.assertIn("print('hi')", fb[0].body)
            self.assertIn("[DONE HELD]", fb[0].body)

            await h.handle(fb[0])
            self.assertEqual(t["status"], "DONE")

    async def test_looking_without_acting_is_nudged_then_insisted_on(self):
        """Turn after turn of only @SEARCH/@READ (the commonest stall): the 8th turn says act now, the 14th insists,
        and a change resets the count."""
        n = P.LOOK_TURNS_FIRM
        replies = [f"@SEARCH:thing{i}" for i in range(n)] + ["@WRITE:x.py\n```\nX = 1\n```", "@SEARCH:again"]
        async with Harness(scripts={"BLOOP": replies}) as h:
            tid = h.task()
            seen = []
            await h.handle(tid, "BLOOP", "do it")
            for _ in range(len(replies) - 1):
                fb = h.queued("BLOOP")
                seen.append("[FOCUS]" in fb[-1].body if fb else None)
                if fb: await h.handle(fb[-1])
            focus = [i + 1 for i, s in enumerate(seen) if s]
            self.assertEqual(focus, [P.LOOK_TURNS_NUDGE, n])
            self.assertEqual(h.swarm._looking[(tid, "BLOOP")], 1)   # the write reset it; one look since

    async def test_unfenced_edit_is_applied_and_an_empty_one_is_reported(self):
        """Models often write @EDIT hunks without the ``` fence: apply them. An @EDIT with no hunks at all gets an
        error back instead of vanishing (a real task lost its main change that way)."""
        reply = ("@EDIT:a.py\n<<<<<<< SEARCH\nprint('hi')\n=======\nprint('hello')\n>>>>>>> REPLACE\n"
                 "@EDIT:b.py\n")
        async with Harness(scripts={"BLOOP": [reply, "@DONE:ok"]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            self.assertIn("print('hello')", (h.ws.active_repo / "a.py").read_text())
            fb = h.queued("BLOOP")
            self.assertIn("[EDIT ERROR] b.py: no change found", fb[0].body)

    async def test_web_search_results_come_back_and_hold_done(self):
        """@WEB is a look: its results come back next turn (a @DONE in the same reply waits), through the shared
        WebSearch (one polite pace for the whole swarm), and the user sees that a search ran."""
        async with Harness(scripts={"BLOOP": ["@WEB:groq free tier limits\n@DONE:ok", "@DONE:ok"]}) as h:
            asked = []
            class FakeWeb:
                def search(self, q):
                    asked.append(q); return 'WEB "groq free tier limits" (DuckDuckGo), top 1:\n1. Rate limits'
            h.swarm.web = FakeWeb()
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            self.assertEqual(asked, ["groq free tier limits"])
            fb = h.queued("BLOOP")
            self.assertEqual(len(fb), 1)
            self.assertIn("1. Rate limits", fb[0].body)
            self.assertIn("[DONE HELD]", fb[0].body)
            self.assertTrue(any("web search: groq free tier limits" in m.body for m in h.messages(kind="FETCH", tid=tid)))
            self.assertIn("@WEB:query", "".join(t for _, t in P.TAG_LINES))

    async def test_done_whose_report_is_a_command_is_held(self):
        """'@DONE:@RUN npm install x' never ran the command: hold it, the Goober must run it and report."""
        async with Harness(scripts={"BLOOP": ["@DONE:@RUN npm install x", "@DONE:installed, it works"]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            self.assertEqual(t["status"], "RUNNING")
            fb = h.queued("BLOOP")
            self.assertEqual(len(fb), 1)
            self.assertIn("is a command, not a result", fb[0].body)
            await h.handle(fb[0])
            self.assertEqual(t["status"], "DONE")

    async def test_followup_on_reviewed_task_gets_a_new_review(self):
        """A user follow-up reopens a reviewed task; the next @DONE starts a fresh review."""
        async with Harness(scripts={
            "BLOOP": ["@DONE:first version", "@DONE:second version"],
            "SPLAT": ["@DONE:APPROVED first", "@DONE:APPROVED second"],
        }) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            t["files"] = ["b.py"]          # a task with work to review
            h.swarm._save(t)

            await h.handle(tid, "BLOOP", "do it")
            self.assertTrue(t["reviewed"])
            self.assertEqual(t["pending_done"], "first version")
            self.assertEqual(t["status"], "RUNNING")   # held for review, not DONE
            review1 = h.queued("SPLAT")
            self.assertEqual(len(review1), 1)
            self.assertEqual(review1[0].sub, "s1")

            await h.handle(review1[0])                 # reviewer approves
            self.assertEqual(t["status"], "DONE")

            await h.swarm.continue_task(tid, "one more thing")
            self.assertNotIn("reviewed", t)            # follow-up cleared the review
            self.assertEqual(t["status"], "RUNNING")
            followup = h.queued("BLOOP")
            self.assertEqual(len(followup), 1)

            await h.handle(followup[0])
            self.assertTrue(t["reviewed"])             # reviewed afresh
            self.assertEqual(t["pending_done"], "second version")
            self.assertEqual(t["status"], "RUNNING")
            review2 = h.queued("SPLAT")
            self.assertEqual(len(review2), 1)
            self.assertEqual(review2[0].sub, "s2")

    async def test_lead_cancel_stops_subtask_and_late_report_is_ignored(self):
        """@CANCEL:s2 by the lead marks s2 cancelled; a later report from s2's helper is dropped."""
        async with Harness(names=("BLOOP", "SPLAT"), scripts={
            "BLOOP": ["@TO:SPLAT|do s1\n@TO:SPLAT|do s2", "@CANCEL:s2"],
        }) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "split work")

            self.assertEqual([s["id"] for s in t["subtasks"]], ["s1", "s2"])
            assigned = h.queued("SPLAT")
            self.assertEqual([m.sub for m in assigned], ["s1", "s2"])

            await h.handle(tid, "BLOOP", "cancel s2")
            self.assertEqual(h.swarm._sub(t, "s2")["status"], "cancelled")

            before = len(h.messages(kind="DONE", tid=tid))
            late = P.Msg(tid, "SPLAT", "BLOOP", "goal", "@DONE:late report", "s2")
            await h.handle(late)
            self.assertEqual(h.swarm._sub(t, "s2")["status"], "cancelled")
            self.assertEqual(len(h.messages(kind="DONE", tid=tid)), before)

    async def test_message_queued_for_old_lead_goes_to_new_lead(self):
        """After a reroute changes the lead, a turn still queued for the old lead is reposted to the new one."""
        async with Harness(names=("BLOOP", "SPLAT"), scripts={"SPLAT": ["@DONE:ok"]}) as h:
            tid = h.task(lead="BLOOP")
            t = h.swarm.tasks[tid]
            h.swarm.agents.agents["BLOOP"].auth_status = "NEEDS_AUTH"   # old lead cannot take a turn

            await h.handle(tid, "BLOOP", "do it")
            self.assertEqual(t["lead"], "SPLAT")
            self.assertEqual(len(h.queued("SPLAT")), 1)                 # the rerouted original turn

            old = P.Msg(tid, "USER", "BLOOP", "goal", "message for the old lead")
            await h.handle(old)
            moved = h.queued("SPLAT")
            self.assertEqual(len(moved), 1)
            self.assertEqual(moved[0].target, "SPLAT")
            self.assertIn("message for the old lead", moved[0].body)
            self.assertEqual(h.queued("BLOOP"), [])

    async def test_helper_may_not_cancel(self):
        """Only the lead cancels: a helper's @CANCEL is refused and its part stays open."""
        async with Harness(names=("BLOOP", "SPLAT"), scripts={
            "BLOOP": ["@TO:SPLAT|do s1"],
            "SPLAT": ["@CANCEL:s1"],
        }) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "split work")
            assigned = h.queued("SPLAT")
            self.assertEqual([m.sub for m in assigned], ["s1"])

            await h.handle(assigned[0])
            self.assertEqual(h.swarm._sub(t, "s1")["status"], "running")
            feedback = h.queued("SPLAT")
            self.assertTrue(any("Only the lead cancels parts" in m.body for m in feedback))


async def run_handoff(h, m, arg, log=()):
    """Apply one @HANDOFF the way the deferred loop of a tool turn does: after the turn, with its tool log."""
    task = h.swarm.tasks[m.tid]
    is_lead = task["lead"] == m.target and not m.sub
    ctx = P.TurnCtx(m, task, is_lead, not is_lead, "", span="")
    ctx.log = list(log)
    await h.swarm.run_tool(ctx, "cmd", "HANDOFF", arg)
    return ctx


class HandoffTests(unittest.IsolatedAsyncioTestCase):
    async def _part(self, h, tid):
        """The one part of a task started with @TO, and the turn queued for its helper."""
        await h.handle(tid, "BLOOP", "split work")
        s = h.swarm.tasks[tid]["subtasks"][0]
        return s, h.queued(s["to"])[0]

    async def test_helper_handoff_moves_part_with_context_and_notifies_lead(self):
        """@HANDOFF:name|reason hands the helper's current part to that teammate: the new turn carries the original
        brief, the reason and the completed turn's tool log, the part keeps its id and stays open, and the lead
        gets a one-line notice."""
        async with Harness(names=("BLOOP", "SPLAT", "CHONK"), scripts={"BLOOP": ["@TO:SPLAT|do s1"]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            s, m = await self._part(h, tid)
            self.assertEqual((s["id"], s["to"]), ("s1", "SPLAT"))

            ctx = await run_handoff(h, m, "CHONK|needs vision", ["@READ:a.py", "@EDIT:a.py"])

            self.assertEqual(s["to"], "CHONK")
            self.assertEqual(s["handoffs"], 1)
            self.assertEqual(s["status"], "running")
            self.assertTrue(ctx.routed)          # no extra feedback turn for the Goober that handed it off

            moved = h.queued("CHONK")
            self.assertEqual(len(moved), 1)
            self.assertEqual(moved[0].sub, "s1")
            self.assertIn("do s1", moved[0].body)            # the brief
            self.assertIn("needs vision", moved[0].body)     # the reason
            self.assertIn("@READ:a.py", moved[0].body)       # what it did in the turn
            self.assertIn("@EDIT:a.py", moved[0].body)

            notice = h.queued("BLOOP")
            self.assertEqual(len(notice), 1)
            self.assertIn("HANDOFF: SPLAT handed s1 to CHONK", notice[0].body)
            self.assertTrue(h.messages(kind="HANDOFF", sender="SPLAT", tid=tid))

    async def test_handoff_without_a_name_picks_a_free_teammate(self):
        """Name left out: the best free teammate takes the part (never the Goober handing it off, nor the lead)."""
        async with Harness(names=("BLOOP", "SPLAT", "CHONK"), scripts={"BLOOP": ["@TO:SPLAT|do s1"]}) as h:
            tid = h.task()
            s, m = await self._part(h, tid)
            await run_handoff(h, m, "|cannot reach the file")
            self.assertEqual(s["to"], "CHONK")
            self.assertEqual(s["handoffs"], 1)
            self.assertIn("cannot reach the file", h.queued("CHONK")[0].body)

    async def test_third_handoff_of_a_part_is_refused(self):
        """At most 2 handoffs per part across successive owners: the third changes nothing and says why."""
        async with Harness(names=("BLOOP", "SPLAT", "CHONK"), scripts={"BLOOP": ["@TO:SPLAT|do s1"]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            s, m = await self._part(h, tid)

            await run_handoff(h, m, "CHONK|first")
            await run_handoff(h, h.queued("CHONK")[0], "SPLAT|second")
            self.assertEqual((s["to"], s["handoffs"]), ("SPLAT", 2))

            ctx = await run_handoff(h, h.queued("SPLAT")[0], "CHONK|third")
            self.assertEqual((s["to"], s["handoffs"]), ("SPLAT", 2))
            self.assertTrue(any("[HANDOFF] Refused" in x for x in ctx.fb))
            self.assertEqual(h.queued("CHONK"), [])
            self.assertFalse(ctx.routed)

    async def test_lead_may_not_handoff(self):
        """Only a helper hands off its part; the lead already routes work with @TO/@SPLIT."""
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            ctx = await run_handoff(h, P.Msg(tid, "USER", "BLOOP", "goal", "lead turn"), "SPLAT|tired")
            self.assertTrue(any("[ROUTER]" in x and "lead" in x for x in ctx.fb))
            self.assertEqual(h.queued("SPLAT"), [])
            self.assertEqual(t["subtasks"], [])


if __name__ == "__main__":
    unittest.main()
