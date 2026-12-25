"""#116: the swarm's tools as tool calls. A call with the turn's token runs through the same handlers as the tags."""
import asyncio
import json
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
        self.assertEqual(G.to_command("handoff", {"reason": "need another owner"}),
                         ("cmd", "HANDOFF", "|need another owner"))
        self.assertEqual(G.to_command("handoff", {"name": "SPLAT", "reason": "other file"}),
                         ("cmd", "HANDOFF", "SPLAT|other file"))
        with self.assertRaises(ValueError): G.to_command("handoff", {"name": "SPLAT"})
        self.assertEqual(G.to_command("wait", {}), ("cmd", "WAIT", ""))
        kind, path, body = G.to_command("edit", {"path": "a.py", "search": "x\n", "replace": "y"})
        self.assertEqual((kind, path), ("edit", "a.py"))
        self.assertEqual(P.parse_hunks(body), [("x", "y")])
        self.assertEqual(G.to_command("write", {"path": "n.py", "content": ""}), ("write", "n.py", ""))

    def test_handoff_tool_is_explicitly_for_helpers(self):
        self.assertIn("HELPER ONLY", G.TOOLS["handoff"][0])
        self.assertIn("goober_handoff", G.tools_help("lead"))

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
            # #266: a review part may pass a structured verdict; it is normalized for the review summary.
            self.assertIn("Recorded", await tt.call(f"Bearer {token}", "done",
                                                   {"report": "ok", "verdict": "Approved"}))
            self.assertEqual(ctx.done_verdict, "approved")
            self.assertEqual(ctx.deferred, [("DONE", "ok")])
            self.assertEqual(h.swarm.tasks[tid]["status"], "RUNNING")
            # The verdict is optional: without it nothing is recorded (free text is read later).
            ctx2 = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", "goal", ""), h.swarm.tasks[tid], True, False, "")
            token2 = tt.open(ctx2)
            self.assertIn("Recorded", await tt.call(f"Bearer {token2}", "done", {"report": "ok"}))
            self.assertEqual(ctx2.done_verdict, "")
            self.assertEqual(ctx2.deferred, [("DONE", "ok")])
            # The tool help (helpers include reviewers) says how to pass it.
            self.assertIn("verdict='approved'", G.TOOLS["done"][0])
            self.assertIn("verdict='approved'", G.tools_help("helper"))
            self.assertIn("verdict='approved'", G.tools_help("lead"))

    async def test_handoff_is_deferred(self):
        async with Harness(names=("BLOOP", "SPLAT", "CHONK"),
                           scripts={"BLOOP": ["@TO:SPLAT|do s1"]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "split work")
            sub = h.swarm.tasks[tid]["subtasks"][0]
            msg = h.queued("SPLAT")[0]
            ctx = P.TurnCtx(msg, h.swarm.tasks[tid], False, True, "")
            tt = G.TurnTools(h.swarm)
            token = tt.open(ctx)

            self.assertIn("Recorded", await tt.call(f"Bearer {token}", "handoff",
                                                       {"name": "CHONK", "reason": "needs vision"}))
            self.assertEqual(ctx.deferred, [("HANDOFF", "CHONK|needs vision")])
            self.assertEqual(sub["to"], "SPLAT")


class McpOnlyTests(unittest.IsolatedAsyncioTestCase):
    """MCP is the only way Goobers work (the person's call, 2026-12-18): no tag wording reaches an MCP Goober."""
    def test_tag_wording_becomes_tool_names(self):
        self.assertEqual(G.tags_to_tools("Use @READ:path, then @GIT:COMMIT:msg and @WAIT."),
                         "Use goober_read:path, then goober_git (commit):msg and goober_wait.")
        self.assertEqual(G.tags_to_tools("mail me @home or @Read"), "mail me @home or @Read")

    def test_git_shot_show_serve_map_to_their_commands(self):
        self.assertEqual(G.to_command("git", {"action": "commit", "arg": "Fix x"}), ("cmd", "GIT", "COMMIT:Fix x"))
        self.assertEqual(G.to_command("git", {"action": "status"}), ("cmd", "GIT", "STATUS"))
        self.assertEqual(G.to_command("git", {"action": "sync", "arg": "abort"}), ("cmd", "GIT", "SYNC:ABORT"))
        self.assertEqual(G.to_command("git", {"action": "comment", "arg": "12|thanks"}), ("cmd", "GIT", "COMMENT:12|thanks"))
        with self.assertRaises(ValueError): G.to_command("git", {"action": "push"})
        self.assertEqual(G.to_command("shot", {"target": "index.html", "size": "mobile", "steps": "click #a"}),
                         ("cmd", "SHOT", "index.html mobile | click #a"))
        self.assertEqual(G.to_command("show", {"path": "a.gif", "caption": "demo"}), ("cmd", "SHOW", "a.gif|demo"))
        self.assertEqual(G.to_command("serve", {"command": "python3 -m http.server 8000", "port": "8000"}),
                         ("cmd", "SERVE", "python3 -m http.server 8000|8000"))

    async def test_an_mcp_goober_prompt_has_tools_and_no_tags(self):
        async with Harness() as h:
            h.swarm.turn_tools = G.TurnTools(h.swarm)
            h.agents.agents["BLOOP"].config.oc_session = True
            tid = h.task(lead="BLOOP")
            t = h.swarm.tasks[tid]
            prompt = G.tags_to_tools(h.swarm.build_prompt(P.Msg(tid, "USER", "BLOOP", t["goal"], "go"), t))
            self.assertIn("goober_done", prompt)
            self.assertIn("goober_git", prompt)
            self.assertNotRegex(prompt, r"@(READ|EDIT|WRITE|RUN|SPLIT|WAIT|DONE|BLOCKED|GIT)\b")
            self.assertNotIn("Reply ONLY with tags", prompt)

    async def test_goobers_without_mcp_are_not_picked(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            h.swarm.turn_tools = G.TurnTools(h.swarm)
            h.agents.agents["BLOOP"].config.oc_session = True
            self.assertTrue(h.swarm._usable(h.agents.agents["BLOOP"]))
            self.assertFalse(h.swarm._usable(h.agents.agents["SPLAT"]))


class OtherCLIsTests(unittest.TestCase):
    """Codex, Copilot and Kilo get the same MCP tools (#116): MCP is the one way Goobers work."""
    def setUp(self):
        import tempfile, agents as A
        from unittest import mock
        self.A, self.tmp = A, tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name in ("KILO_CONFIG", "OC_CONFIG"):
            p = mock.patch.object(A, name, Path(self.tmp.name) / f"{name}.json"); p.start(); self.addCleanup(p.stop)
        self.am = A.AgentManager.__new__(A.AgentManager)
        self.am._load_env = lambda *a, **k: {"PATH": "/usr/bin"}
        self.am.model_for = lambda a: a.config.model or "m"

    def cmd(self, name, token="tok123"):
        a = self.A.AgentState(next(c for c in self.A.ROSTER if c.name == name))
        a.turn_env = {"GOOBER_TURN_TOKEN": token} if token else {}
        return self.am.command_for(a, "PROMPT")

    def test_codex_gets_the_server_and_reads_the_token_from_its_env(self):
        cmd, env = self.cmd("CHONK")
        self.assertIn(f'mcp_servers.goober.url="{G.MCP_URL}"', cmd)
        self.assertIn('mcp_servers.goober.bearer_token_env_var="GOOBER_TURN_TOKEN"', cmd)
        self.assertEqual(env["GOOBER_TURN_TOKEN"], "tok123")

    def test_copilot_gets_the_server_with_the_turn_token_and_may_call_it(self):
        cmd, _ = self.cmd("HONK")
        cfg = json.loads(cmd[cmd.index("--additional-mcp-config") + 1])
        self.assertEqual(cfg["mcpServers"]["goober"]["url"], G.MCP_URL)
        self.assertEqual(cfg["mcpServers"]["goober"]["headers"]["Authorization"], "Bearer tok123")
        self.assertEqual(cmd[cmd.index("--allow-tool") + 1], "goober")

    def test_kilo_config_has_the_server_and_its_env_the_token(self):
        cmd, env = self.cmd("ZONK")
        self.assertEqual(json.loads(self.A.KILO_CONFIG.read_text())["mcp"]["goober"], G.OPENCODE_MCP)
        self.assertEqual(env["GOOBER_TURN_TOKEN"], "tok123")

    def test_no_token_no_server(self):
        cmd, _ = self.cmd("HONK", token="")
        self.assertNotIn("--additional-mcp-config", cmd)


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

    async def test_a_tool_call_counts_as_activity(self):
        """Its CLI prints nothing until the step ends: the tool calls are what show the Goober is working."""
        async with Harness() as h:
            tt = h.swarm.turn_tools = G.TurnTools(h.swarm)
            h.agents.agents["BLOOP"].config.oc_session = True
            tid = h.task()
            seen = {}

            async def run_raw(name, prompt, timeout=0, oneshot=False, images=(), cwd=None, extra_env=None, **kw):
                a = h.agents.agents["BLOOP"]
                a.last_activity = 0.0
                await tt.call(f"Bearer {extra_env['GOOBER_TURN_TOKEN']}", "read", {"path": "a.py"})
                seen["activity"] = a.last_activity
                return "OK", "All set."
            h.agents.run_raw = run_raw
            await h.handle(tid, "BLOOP", "look")
            self.assertGreater(seen["activity"], 0)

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
