"""The lead delegates: it plans and hands parts to teammates, its own building is capped, a turn that runs out of time
keeps its finished steps, and a new lead after a handoff builds on the old one's work.

Standard library only:  python3 -m unittest discover -s orchestrator/tests -v
"""
import unittest

from harness import Harness, P

FENCE = chr(96) * 3


def write(path, body="X = 1"):
    return f"@WRITE:{path}\n{FENCE}\n{body}\n{FENCE}\n"


class LeadPromptTests(unittest.IsolatedAsyncioTestCase):
    async def test_lead_prompt_pushes_delegation_and_names_the_team(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP")) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            prompt = h.agents.calls[-1][1]
            self.assertIn("You plan, delegate, review and integrate", prompt)
            self.assertIn("Teammates who can take parts now: 2 (SPLAT, ZORP)", prompt)
            self.assertIn(f"about {P.TURN_MINUTES} minutes", prompt)
            self.assertNotIn("Small, focused goals: do the work yourself", prompt)

    async def test_lone_lead_is_told_to_do_it_itself(self):
        async with Harness(names=("BLOOP",)) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            self.assertIn("No teammates are available right now", h.agents.calls[-1][1])

    async def test_helper_prompt_names_the_time_limit(self):
        async with Harness(scripts={"BLOOP": ["@SPLIT:build y|y.py"]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            (m,) = h.queued("SPLAT")
            await h.handle(m)
            prompt = h.agents.calls[-1][1]
            self.assertIn("ONE part of a larger goal", prompt)
            self.assertIn(f"about {P.TURN_MINUTES} minutes", prompt)


class LeadWriteBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_lead_building_everything_is_refused_past_the_budget(self):
        n = P.LEAD_WRITE_BUDGET
        reply = "".join(write(f"f{i}.py") for i in range(n + 1))
        async with Harness(scripts={"BLOOP": [reply]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            for i in range(n):
                self.assertTrue((h.ws.active_repo / f"f{i}.py").exists())
            self.assertFalse((h.ws.active_repo / f"f{n}.py").exists())
            (fb,) = h.queued("BLOOP")
            self.assertIn(f"[DELEGATE] Not written: f{n}.py", fb.body)
            self.assertIn("@SPLIT", fb.body)

    async def test_files_already_changed_stay_free(self):
        """Rewriting its own files, and fixing files a part changed (integration), never counts."""
        n = P.LEAD_WRITE_BUDGET
        first = "".join(write(f"f{i}.py") for i in range(n))
        again = write("f0.py", "X = 2") + write("helper.py", "Y = 2")
        async with Harness(scripts={"BLOOP": [first, again]}) as h:
            tid = h.task()
            h.swarm.tasks[tid]["files"].append("helper.py")   # a part wrote it
            await h.handle(tid, "BLOOP", "do it")
            h.queued("BLOOP")
            await h.handle(tid, "BLOOP", "go on")
            self.assertEqual((h.ws.active_repo / "f0.py").read_text(), "X = 2\n")
            self.assertEqual((h.ws.active_repo / "helper.py").read_text(), "Y = 2\n")

    async def test_edits_count_too(self):
        n = P.LEAD_WRITE_BUDGET
        edit = "@EDIT:a.py\n<<<<<<< SEARCH\nprint('hi')\n=======\nprint('yo')\n>>>>>>> REPLACE\n"
        async with Harness(scripts={"BLOOP": ["".join(write(f"f{i}.py") for i in range(n)) + edit]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            self.assertEqual((h.ws.active_repo / "a.py").read_text(), "print('hi')\n")
            self.assertIn("[DELEGATE] Not written: a.py", h.queued("BLOOP")[0].body)

    async def test_no_budget_when_nobody_else_can_help(self):
        n = P.LEAD_WRITE_BUDGET
        async with Harness(names=("BLOOP",), scripts={"BLOOP": ["".join(write(f"f{i}.py") for i in range(n + 2))]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            self.assertTrue((h.ws.active_repo / f"f{n + 1}.py").exists())

    async def test_helpers_have_no_budget(self):
        n = P.LEAD_WRITE_BUDGET
        many = "".join(write(f"h{i}.py") for i in range(n + 2)) + "@RUN:true\n"
        async with Harness(scripts={"BLOOP": ["@SPLIT:build them|h.py"], "SPLAT": [many]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            (m,) = h.queued("SPLAT")
            await h.handle(m)
            self.assertTrue((h.ws.active_repo / f"h{n + 1}.py").exists())


class TimeoutSalvageTests(unittest.IsolatedAsyncioTestCase):
    async def test_cut_off_turn_keeps_its_complete_steps_and_its_lead(self):
        reply = (write("x.py") + "@SPLIT:build the y module|y.py\n@DONE:all done\n"
                 + f"@WRITE:z.py\n{FENCE}\nhalf a fi")   # the cut came here
        async with Harness(scripts={"BLOOP": [("TIMEOUT", reply)]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            self.assertTrue((h.ws.active_repo / "x.py").exists())
            self.assertFalse((h.ws.active_repo / "z.py").exists())   # half a file is never written
            self.assertEqual(t["lead"], "BLOOP")
            self.assertEqual(t["status"], "RUNNING")                  # its @DONE was dropped
            self.assertEqual([s["to"] for s in t["subtasks"]], ["SPLAT"])   # the part went out
            (fb,) = h.queued("BLOOP")
            self.assertIn("[TIMEOUT]", fb.body)
            self.assertIn("@SPLIT", fb.body)
            self.assertTrue(h.queued("SPLAT"))

    async def test_salvage_is_limited_then_the_lead_hands_over(self):
        cut = ("TIMEOUT", write("x.py"))
        async with Harness(scripts={"BLOOP": [cut] * (P.MAX_SALVAGE + 1)}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            for _ in range(P.MAX_SALVAGE):
                (fb,) = h.queued("BLOOP")
                await h.handle(fb)
            self.assertEqual(t["lead"], "SPLAT")
            (m,) = h.queued("SPLAT")
            self.assertTrue(m.body.startswith("[HANDOFF] You take over as LEAD from BLOOP"))

    async def test_timeout_with_nothing_usable_hands_over_with_running_parts(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP"),
                           scripts={"BLOOP": ["@SPLIT:part one|one.py", ("TIMEOUT", "thinking about it...")]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            helper = t["subtasks"][0]["to"]
            await h.handle(tid, "BLOOP", "go on")
            self.assertNotEqual(t["lead"], "BLOOP")
            (m,) = [x for x in h.queued(t["lead"]) if not x.sub]
            self.assertIn("[HANDOFF]", m.body)
            self.assertIn(f"s1 ({helper})", m.body)
            self.assertIn("go on", m.body)

    def test_salvage_drops_ending_tags(self):
        self.assertEqual(P.SwarmOrchestrator._salvage("just prose, cut off"), "")
        self.assertEqual(P.SwarmOrchestrator._salvage("@DONE:finished"), "")
        kept = P.SwarmOrchestrator._salvage("@READ:a.py\n@GIT:COMMIT:wip\n@ASK:what?")
        self.assertIn("@READ:a.py", kept)
        self.assertNotIn("@GIT", kept)
        self.assertNotIn("@ASK", kept)


class PartialOutputTests(unittest.TestCase):
    def test_stream_session_keeps_the_answer_so_far(self):
        import agents as A
        st = A.AgentState(config=A.AgentConfig(name="X", provider="Fake", cmd=[], auth_cmd=[], talents="", tier="free"))
        sess = object.__new__(A.StreamSession)
        sess.a, sess.partial = st, []
        for d in ("@READ:a", ".py\n"):
            sess._on_event({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": d}})
        self.assertEqual("".join(sess.partial), "@READ:a.py\n")


if __name__ == "__main__":
    unittest.main()
