"""#116: the swarm's tools as tool calls. A call with the turn's token runs through the same handlers as the tags."""
import asyncio
import unittest
from pathlib import Path

from harness import Harness, P
import goober_tools as G  # noqa: E402  (harness puts orchestrator/ on the path)


class ToCommandTests(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(G.to_command("read", {"path": "a.py", "start": 3, "end": 9}), ("cmd", "READ", "a.py:3-9"))
        self.assertEqual(G.to_command("read", {"path": "a.py", "start": 0, "end": ""}), ("cmd", "READ", "a.py"))
        self.assertEqual(G.to_command("search", {"pattern": "foo|bar", "glob": "*.py"}), ("cmd", "SEARCH", "foo|bar|*.py"))
        self.assertEqual(G.to_command("split", {"brief": "do x", "files": "x.py"}), ("cmd", "SPLIT", "do x|x.py"))
        self.assertEqual(G.to_command("to", {"name": "splat", "brief": "b"}), ("cmd", "TO", "splat|b"))
        self.assertEqual(G.to_command("wait", {}), ("cmd", "WAIT", ""))
        kind, path, body = G.to_command("edit", {"path": "a.py", "search": "x\n", "replace": "y"})
        self.assertEqual((kind, path), ("edit", "a.py"))
        self.assertEqual(P.parse_hunks(body), [("x", "y")])
        self.assertEqual(G.to_command("write", {"path": "n.py", "content": ""}), ("write", "n.py", ""))

    def test_bad_calls(self):
        with self.assertRaises(ValueError): G.to_command("rm", {})
        with self.assertRaises(ValueError): G.to_command("run", {"command": " "})


class TurnToolsTests(unittest.IsolatedAsyncioTestCase):
    async def test_calls_need_a_live_turn_token(self):
        async with Harness() as h:
            tt = G.TurnTools(h.swarm)
            tid = h.task()
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", "goal", ""), h.swarm.tasks[tid], True, False, "")
            token = tt.open(ctx)
            self.assertIn("print('hi')", await tt.call(f"Bearer {token}", "read", {"path": "a.py"}))
            self.assertEqual(ctx.fb, [])          # the result went back as the tool's answer, not as feedback
            self.assertEqual(ctx.log, ["@READ:a.py"])
            self.assertIn("[TOOL ERROR]", await tt.call("Bearer nope", "read", {"path": "a.py"}))
            self.assertIn("[TOOL ERROR]", await tt.call(token, "read", {"path": "a.py"}))   # no Bearer scheme
            tt.close(token)
            self.assertIn("[TOOL ERROR]", await tt.call(f"Bearer {token}", "read", {"path": "a.py"}))

    async def test_done_is_deferred(self):
        async with Harness() as h:
            tt = G.TurnTools(h.swarm)
            tid = h.task()
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", "goal", ""), h.swarm.tasks[tid], True, False, "")
            token = tt.open(ctx)
            self.assertIn("Recorded", await tt.call(f"Bearer {token}", "done", {"report": "ok"}))
            self.assertEqual(ctx.deferred, [("DONE", "ok")])
            self.assertEqual(h.swarm.tasks[tid]["status"], "RUNNING")


class InTheTurnTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_tool_turn_edits_now_and_finishes_at_the_end(self):
        async with Harness() as h:
            tt = h.swarm.turn_tools = G.TurnTools(h.swarm)
            h.swarm.settings["tool_goobers"] = ["BLOOP"]
            h.swarm.settings["review"] = False
            h.agents.agents["BLOOP"].config.oc_session = True
            tid = h.task()
            seen = {}

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                seen["prompt"], auth = prompt, f"Bearer {extra_env['GOOBER_TURN_TOKEN']}"
                seen["edit"] = await tt.call(auth, "edit", {"path": "a.py", "search": "print('hi')",
                                                            "replace": "print('bye')"})
                seen["done"] = await tt.call(auth, "done", {"report": "changed the greeting"})
                return "OK", "All set."
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "change the greeting")
            self.assertIn("goober_edit", seen["prompt"])
            self.assertTrue(seen["edit"].startswith("[FS OK]"), seen["edit"])
            self.assertEqual((h.ws.active_repo / "a.py").read_text(), "print('bye')\n")
            t = h.swarm.tasks[tid]
            self.assertEqual(t["status"], "DONE")
            self.assertIn("changed the greeting", t["result"])
            self.assertEqual(tt.turns, {})        # the token died with the turn

    async def test_tool_calls_work_in_the_tasks_own_checkout(self):
        """The MCP server calls in from outside the turn's context; a smoke test read the shared clone's old main."""
        import contextvars, subprocess
        async with Harness() as h:
            tt = h.swarm.turn_tools = G.TurnTools(h.swarm)
            h.swarm.settings["review"] = False
            h.agents.agents["BLOOP"].config.oc_session = True
            for args in (["add", "-A"], ["commit", "-qm", "base"]):
                subprocess.run(["git", *args], cwd=h.repo, check=True, capture_output=True)
            tid = h.task()
            path, why = h.swarm.ws_main.task_worktree(tid)
            self.assertTrue(path, why)
            h.swarm.tasks[tid]["worktree"] = path
            seen = {}

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                auth = f"Bearer {extra_env['GOOBER_TURN_TOKEN']}"
                call = tt.call(auth, "edit", {"path": "a.py", "search": "print('hi')", "replace": "print('bye')"})
                seen["edit"] = await asyncio.get_running_loop().create_task(call, context=contextvars.Context())
                return "OK", "All set."
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "change the greeting")
            self.assertTrue(seen["edit"].startswith("[FS OK]"), seen["edit"])
            self.assertEqual((Path(path) / "a.py").read_text(), "print('bye')\n")
            self.assertEqual((h.repo / "a.py").read_text(), "print('hi')\n")   # the shared checkout is untouched

    async def test_a_failed_turn_drops_its_done(self):
        async with Harness(names=("BLOOP",)) as h:
            tt = h.swarm.turn_tools = G.TurnTools(h.swarm)
            h.swarm.settings["tool_goobers"] = ["BLOOP"]
            h.agents.agents["BLOOP"].config.oc_session = True
            tid = h.task()

            async def run_raw(name, prompt, extra_env=None, **kw):
                await tt.call(f"Bearer {extra_env['GOOBER_TURN_TOKEN']}", "done", {"report": "ok"})
                return "ERROR", "boom"
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "go")
            self.assertNotEqual(h.swarm.tasks[tid]["status"], "DONE")

    async def test_on_by_default_for_every_goober_whose_cli_can_use_it(self):
        async with Harness() as h:
            h.swarm.turn_tools = G.TurnTools(h.swarm)
            self.assertFalse(h.swarm.uses_tools("BLOOP"))        # not an MCP-capable CLI
            h.agents.agents["BLOOP"].config.oc_session = True
            self.assertTrue(h.swarm.uses_tools("BLOOP"))         # "*" by default: everyone who can
            h.swarm.update_settings(tool_goobers=["splat"])
            self.assertFalse(h.swarm.uses_tools("BLOOP"))
            h.swarm.update_settings(tool_goobers=["bloop"])
            self.assertTrue(h.swarm.uses_tools("BLOOP"))

    def test_tools_port_is_not_the_egress_proxy_port(self):
        """The tools server failed to bind for days: 5763 was already the VM's egress proxy."""
        import egress
        self.assertNotEqual(G.TOOLS_PORT, egress.PORT)
        self.assertIn(G.TOOLS_PORT, egress.LOCAL_BLOCKED_PORTS)
        self.assertIn(f":{G.TOOLS_PORT}/", G.OPENCODE_MCP["url"])


if __name__ == "__main__":
    unittest.main()
