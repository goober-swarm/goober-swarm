"""MCP is the only way Goobers work (#116): text tags in a tool turn do nothing, and Goobers reach each other
through the orchestrator with goober_consult."""
import unittest

from harness import Harness, P
import goober_tools as G


def tool_goobers(h, *names):
    h.swarm.turn_tools = tt = G.TurnTools(h.swarm)
    for n in names: h.agents.agents[n].config.oc_session = True
    return tt


class TextTagsTests(unittest.IsolatedAsyncioTestCase):
    async def test_tags_written_as_text_do_nothing_in_a_tool_turn(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tool_goobers(h, "BLOOP", "SPLAT")
            tid = h.task(lead="BLOOP")

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                return "OK", "@WRITE:new.py\n```python\nx = 1\n```\n@DONE:wrote it"
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "add new.py")
            self.assertFalse((h.ws.active_repo / "new.py").exists())
            self.assertEqual(h.swarm.tasks[tid]["status"], "RUNNING")
            (m,) = h.queued("BLOOP")
            self.assertIn("[TOOLS] You wrote @ tags as text", m.body)

    async def test_tool_calls_still_apply(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tt = tool_goobers(h, "BLOOP", "SPLAT")
            tid = h.task(lead="BLOOP")

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                auth = f"Bearer {extra_env['GOOBER_TURN_TOKEN']}"
                await tt.call(auth, "write", {"path": "new.py", "content": "x = 1\n"})
                return "OK", "done"
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "add new.py")
            self.assertEqual((h.ws.active_repo / "new.py").read_text().strip(), "x = 1")

    async def test_looking_turns_are_counted_from_tool_calls(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tt = tool_goobers(h, "BLOOP", "SPLAT")
            tid = h.task(lead="BLOOP")
            n = {"i": 0}

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                n["i"] += 1
                await tt.call(f"Bearer {extra_env['GOOBER_TURN_TOKEN']}", "search", {"pattern": f"x{n['i']}"})
                return "OK", "still looking"
            h.agents.run_raw = run_raw
            for _ in range(P.LOOK_TURNS_NUDGE):
                await h.handle(tid, "BLOOP", "find it")
            self.assertTrue(any("[FOCUS]" in m.body for m in h.queued("BLOOP")))


class ConsultTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_teammate_answers_within_the_turn(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tt = tool_goobers(h, "BLOOP", "SPLAT")
            tid = h.task(lead="BLOOP")
            seen = {}

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                if name == "SPLAT":
                    seen["prompt"], seen["env"] = prompt, extra_env
                    return "OK", "Use a dict, not a list."
                seen["answer"] = await tt.call(f"Bearer {extra_env['GOOBER_TURN_TOKEN']}", "consult",
                                               {"name": "splat", "question": "dict or list?"})
                return "OK", "ok"
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "decide")
            self.assertIn("[CONSULT] SPLAT answers:", seen["answer"])
            self.assertIn("Use a dict", seen["answer"])
            self.assertIn("QUESTION from BLOOP: dict or list?", seen["prompt"])
            self.assertIsNone(seen["env"])            # an answer-only turn: no tool token
            self.assertEqual(h.swarm.tasks[tid]["consults"], 1)

    async def test_the_swarm_picks_a_free_teammate_and_refuses_self_and_strangers(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tt = tool_goobers(h, "BLOOP", "SPLAT")
            tid = h.task(lead="BLOOP")
            out = {}

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                if name == "SPLAT": return "OK", "yes"
                auth = f"Bearer {extra_env['GOOBER_TURN_TOKEN']}"
                out["any"] = await tt.call(auth, "consult", {"question": "is this safe?"})
                out["self"] = await tt.call(auth, "consult", {"name": "BLOOP", "question": "q"})
                out["nobody"] = await tt.call(auth, "consult", {"name": "NOPE", "question": "q"})
                return "OK", "ok"
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "check")
            self.assertIn("SPLAT answers", out["any"])
            self.assertIn("That is you", out["self"])
            self.assertIn("No teammate is called NOPE", out["nobody"])

    async def test_questions_per_task_are_capped(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tt = tool_goobers(h, "BLOOP", "SPLAT")
            tid = h.task(lead="BLOOP")
            h.swarm.tasks[tid]["consults"] = P.CONSULTS_PER_TASK
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", "g", "b"), h.swarm.tasks[tid], True, False, "")
            token = tt.open(ctx)
            self.assertIn("decide yourself", await tt.call(f"Bearer {token}", "consult", {"question": "q"}))

    def test_to_command(self):
        self.assertEqual(G.to_command("consult", {"question": " q ", "name": "SPLAT"}), ("consult", "SPLAT", "q"))
        with self.assertRaises(ValueError): G.to_command("consult", {"name": "SPLAT"})


class ToolChoiceNoneTests(unittest.IsolatedAsyncioTestCase):
    """#168: Groq refuses a tool call made on OpenCode's last, tools-off step."""
    ERR = '{"name": "UnknownError", "data": {"message": "Tool choice is none, but model called a tool"}}'

    async def test_after_tool_calls_the_turn_ends_and_the_goober_carries_on(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tt = tool_goobers(h, "BLOOP", "SPLAT")
            tid = h.task(lead="BLOOP")

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                await tt.call(f"Bearer {extra_env['GOOBER_TURN_TOKEN']}", "write", {"path": "n.py", "content": "x = 1"})
                return "ERROR", self.ERR
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "add n.py")
            self.assertTrue((h.ws.active_repo / "n.py").exists())
            self.assertEqual(h.queued("SPLAT"), [])
            (m,) = h.queued("BLOOP")
            self.assertIn("[TURN] Your turn ended", m.body)

    async def test_without_tool_calls_it_is_still_a_failure(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            tool_goobers(h, "BLOOP", "SPLAT")
            tid = h.task(lead="BLOOP")

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                return "ERROR", self.ERR
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "add n.py")
            self.assertEqual(len(h.queued("SPLAT")), 1)


if __name__ == "__main__":
    unittest.main()
