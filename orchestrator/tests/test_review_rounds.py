"""#103: a reviewer sees its @READ results, the review note counts reads, and a lead can't skip a review that
blocked or asked for changes: a different Goober reviews again, and after REVIEW_ROUNDS the task finishes marked."""
import unittest

from harness import Harness, P


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def _review(self, h, lead_done="@DONE:built it"):
        h.swarm.settings["run_mode"] = "off"   # no verify gate here
        tid = h.task()
        t = h.swarm.tasks[tid]
        t["files"] = ["a.py"]
        await h.handle(tid, "BLOOP", "do it")
        sub = t["subtasks"][-1]
        self.assertTrue(sub.get("review"))
        return tid, t, sub

    async def test_reviewer_read_results_reach_its_next_turn(self):
        async with Harness(names=("BLOOP", "SPLAT"),
                           scripts={"BLOOP": ["@DONE:built it"], "SPLAT": ["@READ:a.py", "@DONE:APPROVED read a.py"]}) as h:
            tid, t, sub = await self._review(h)
            (m,) = h.queued("SPLAT")
            await h.handle(m)
            (fb,) = h.queued("SPLAT")
            await h.handle(fb)
            prompt = h.agents.calls[-1][1]
            self.assertIn("print('hi')", prompt)          # the file's content came back to the reviewer
            self.assertEqual(t["status"], "DONE")
            self.assertEqual(sub["read"], ["a.py"])
            self.assertTrue(any("Files it read: 1: a.py" in x.body for x in h.messages(kind="DONE", tid=tid)))

    async def test_blocked_review_means_another_review(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP"),
                           scripts={"BLOOP": ["@DONE:built it", "@DONE:fixed"],
                                    "SPLAT": ["@BLOCKED:can't see the files"], "ZORP": ["@DONE:APPROVED ok"]}) as h:
            tid, t, sub = await self._review(h)
            reviewer = sub["to"]
            (m,) = h.queued(reviewer)
            h.script(reviewer, "@BLOCKED:can't see the files")
            await h.handle(m)
            self.assertEqual(t["status"], "RUNNING")
            (back,) = h.queued("BLOOP")
            self.assertIn("A different Goober reviews again", back.body)
            await h.handle(back)                          # the lead says @DONE again
            sub2 = t["subtasks"][-1]
            self.assertTrue(sub2.get("review"))
            self.assertNotEqual(sub2["id"], sub["id"])
            self.assertNotEqual(sub2["to"], reviewer)
            self.assertEqual(t["status"], "RUNNING")

    async def test_after_the_rounds_the_task_finishes_marked(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP"), scripts={"BLOOP": ["@DONE:v1", "@DONE:v2", "@DONE:v3"]}) as h:
            tid, t, _ = await self._review(h)
            for _ in range(P.REVIEW_ROUNDS):
                rev = t["subtasks"][-1]["to"]
                h.script(rev, "@DONE:CHANGES NEEDED tests missing")
                (m,) = h.queued(rev)
                await h.handle(m)
                (back,) = h.queued("BLOOP")
                await h.handle(back)
            self.assertEqual(t["status"], "DONE")
            self.assertIn("Not approved in review", t["result"])

    async def test_leading_free_text_verdicts_approve(self):
        verdicts = (
            "APPROVED checked",
            "APPROVE checked",
            "PASS checked",
            "VERDICT: PASS — no fixes needed",
            "LGTM checked",
            "  pass: checked",
        )
        for verdict in verdicts:
            with self.subTest(verdict=verdict):
                async with Harness(names=("BLOOP", "SPLAT"),
                                   scripts={"BLOOP": ["@DONE:built it"]}) as h:
                    tid, t, sub = await self._review(h)
                    reviewer = sub["to"]
                    (m,) = h.queued(reviewer)
                    h.script(reviewer, f"@DONE:{verdict}")
                    await h.handle(m)
                    self.assertEqual(t["status"], "DONE")
                    self.assertIn(f"Approved by {reviewer}", t["result"])
                    self.assertEqual(t["reviewed_by"], reviewer)
                    self.assertEqual(t["review_verdict"], "approved")
                    self.assertFalse(any("Not approved in review" in x.body
                                         for x in h.messages(kind="DONE", tid=tid)))

    async def test_non_approval_text_is_not_rescued_by_later_pass(self):
        for verdict in ("CHANGES NEEDED tests missing", "CHANGES NEEDED: does not pass", "FAIL tests",
                        "VERDICT: FAIL tests", "looks fine"):
            with self.subTest(verdict=verdict):
                async with Harness(names=("BLOOP", "SPLAT"),
                                   scripts={"BLOOP": ["@DONE:built it"]}) as h:
                    _, t, sub = await self._review(h)
                    reviewer = sub["to"]
                    (m,) = h.queued(reviewer)
                    h.script(reviewer, f"@DONE:{verdict}")
                    await h.handle(m)
                    self.assertEqual(t["status"], "RUNNING")
                    self.assertEqual(t["reviewed_by"], reviewer)
                    self.assertEqual(t["review_verdict"], "changes_needed")

    async def test_structured_review_verdicts_control_approval(self):
        cases = (("approved", "checked, no leading verdict", "DONE", "approved"),
                 ("changes_needed", "PASS, but a fix is required", "RUNNING", "changes_needed"))
        for verdict, report, status, expected_verdict in cases:
            with self.subTest(verdict=verdict):
                async with Harness(names=("BLOOP", "SPLAT"),
                                   scripts={"BLOOP": ["@DONE:built it"]}) as h:
                    _, t, sub = await self._review(h)
                    reviewer = sub["to"]
                    await h.swarm._report(t, reviewer, sub["id"], "DONE", report, verdict)
                    self.assertEqual(t["status"], status)
                    self.assertEqual(t["reviewed_by"], reviewer)
                    self.assertEqual(t["review_verdict"], expected_verdict)
                    if status == "DONE":
                        self.assertIn(f"Approved by {reviewer}", t["result"])


if __name__ == "__main__":
    unittest.main()
