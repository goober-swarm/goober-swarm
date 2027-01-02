"""MCP task tools for clients (#365): context files, JSON answers, task_summary and cancelling. Standard library only."""
import ast
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Harness, P   # noqa: E402
import goober_tools              # noqa: E402
import db as DB                  # noqa: E402
import task_context as C         # noqa: E402
import webguard                  # noqa: E402


class Names(unittest.TestCase):
    def test_paths_that_could_leave_the_folder_are_refused(self):
        for bad in ("../x", "a/../b", "/etc/passwd", "a\\b", "C:/x", "C:x", "", ".", "a//b", "a/", "./a", ".env", "a/.git/config",
                    "a\nb", "a\x00b", "a/b. ", "~/x", "x" * 201):
            with self.assertRaises(ValueError, msg=repr(bad)): C.check({bad: "x"})

    def test_ordinary_names_pass(self):
        self.assertEqual(C.check({"context/brief.md": "hi", "æble 1.txt": "ø"}), {"context/brief.md": b"hi", "æble 1.txt": "ø".encode()})
        self.assertEqual(C.check(None), {})

    def test_limits_count_bytes(self):
        half = "ø" * (C.MAX_FILE_BYTES // 2)
        C.check({"a": half})
        for bad in ({"a": half + "x"}, {str(i): "x" for i in range(C.MAX_FILES + 1)},
                    {str(i): "x" * C.MAX_FILE_BYTES for i in range(C.MAX_TOTAL_BYTES // C.MAX_FILE_BYTES + 1)}):
            with self.assertRaises(ValueError): C.check(bad)

    def test_names_that_collide_and_wrong_types_are_refused(self):
        for bad in ({"a": "x", "A": "y"}, {"a": "x", "a/b": "y"}, {"a": 1}, {"a": "\ud800"}, ["a"]):
            with self.assertRaises(ValueError): C.check(bad)

    def test_symlinks_are_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "secret").write_text("s")
            C.write(root, "task-1", {"a": b"x"})
            f = C.folder(root, "task-1") / "a"
            f.unlink(); f.symlink_to(root / "secret")
            with self.assertRaises(ValueError): C.lines(root, "task-1", "a")
            C.remove(root, "task-1")
            self.assertEqual((root / "secret").read_text(), "s")
            (root / "other").mkdir(); (root / "other" / "keep").write_text("k")
            C.folder(root, "task-2").symlink_to(root / "other")
            with self.assertRaises(OSError): C.write(root, "task-2", {"a": b"x"})
            C.remove(root, "task-2")
            self.assertEqual(os.listdir(root / "other"), ["keep"])


class Tasks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.h = Harness()
        for args in (["add", "-A"], ["commit", "-qm", "x"]):   # (a task's own checkout needs a commit to start from)
            subprocess.run(["git", *args], cwd=self.h.repo, check=True, capture_output=True)
        self.sw = self.h.swarm

    async def asyncTearDown(self):
        await self.h.close()

    async def test_the_bridges_commit_runs_in_the_tasks_own_checkout(self):
        """#393: from outside a turn `ws` is the shared folder, so the commit would have taken the wrong files."""
        tid = await self.submit()
        own, used = self.sw.task_ws(self.sw.tasks[tid]), []
        self.assertIsNot(own, self.sw.ws_main)
        async def write(task, tid, action, arg): used.append((self.sw.ws, action, arg)); return "[GIT OK]"
        with unittest.mock.patch.object(self.sw, "_git_write", write):
            self.assertEqual(await self.sw.ship_task(tid, "Fixes #1: x"), "[GIT OK]")
        self.assertEqual(used, [(own, "COMMIT", "Fixes #1: x")])
        self.assertIs(self.sw.ws, self.sw.ws_main)
        self.assertIn("nothing was pushed", await self.sw.ship_task("task-none", "x"))

    async def submit(self, **kw):
        tid = await self.sw.submit_task("summarise context/brief.md", "BLOOP", **kw)
        self.assertEqual(self.sw.tasks[tid]["status"], "RUNNING", self.sw.tasks[tid]["result"])
        return tid

    async def turn(self, reply):
        self.h.script("BLOOP", reply)
        await self.h.handle(self.h.queued("BLOOP")[0])

    def folder(self, tid): return C.folder(self.h.ws.root, tid)

    async def test_the_goober_reads_an_attached_file_and_the_web_guard_knows(self):
        tid = await self.submit(context_files={"context/brief.md": "blue goobers"})
        self.assertFalse(self.folder(tid).is_relative_to(self.h.repo))
        await self.turn("@READ:task-context/context/brief.md\n@READ:context/brief.md\n@READ:task-context/nope.md")
        self.assertIn("task-context/context/brief.md", self.h.agents.calls[0][1])
        body = self.h.queued("BLOOP")[0].body
        self.assertEqual(body.count("blue goobers"), 2)
        self.assertIn("No such attached file: nope.md", body)
        self.assertEqual(self.sw.tasks[tid]["untrusted"], [webguard.CONTEXT])
        self.assertEqual(DB.SwarmDB(str(self.h.db.db_path)).load_tasks()[tid]["untrusted"], [webguard.CONTEXT])   # over a restart

    async def test_tasks_made_in_the_same_millisecond_are_two_tasks(self):
        with unittest.mock.patch.object(P.time, "time", return_value=1700000000.0):
            self.assertEqual(len({self.h.task(goal=str(i)) for i in range(3)}), 3)

    async def test_a_repo_file_keeps_its_own_name(self):
        tid = await self.submit(context_files={"a.py": "attached"})
        self.assertIsNone(self.sw._read_context(self.sw.tasks[tid], "a.py", 0, 0))
        self.assertIn("attached", self.sw._read_context(self.sw.tasks[tid], "task-context/a.py", 0, 0))

    async def test_an_attached_file_is_found_behind_a_guessed_folder(self):
        tid = await self.submit(context_files={"mine.py": "attached", "a.py": "attached"})
        t, repo = self.sw.tasks[tid], self.h.ws.active_repo
        for p in (f"{repo}/mine.py", "src/mine.py", "mine.py"): self.assertIn("attached", self.sw._read_context(t, p, 0, 0), p)
        for p in (f"{repo}/a.py", "src/a.py", "src/other.py"): self.assertIsNone(self.sw._read_context(t, p, 0, 0), p)

    async def test_all_of_one_very_long_line_can_be_read(self):
        tid = await self.submit(context_files={"big.json": "x" * 60000 + "END"})
        t = self.sw.tasks[tid]
        self.assertIn("31 lines in all", self.sw._read_context(t, "task-context/big.json", 0, 0))
        self.assertIn("END", self.sw._read_context(t, "task-context/big.json", 25, 31))

    async def test_files_go_when_the_task_ends_and_stay_while_it_is_paused(self):
        for status in ("DONE", "FAILED", "CANCELLED", "BLOCKED"):
            tid = await self.submit(context_files={"a": "x"})
            await self.sw.toggle_task(tid)
            self.assertEqual(self.sw.tasks[tid]["status"], "PAUSED")
            self.assertTrue((self.folder(tid) / "a").exists())
            self.sw._finish(tid, status, "r")
            self.assertFalse(self.folder(tid).exists(), status)

    async def test_a_restart_keeps_the_files_of_open_tasks_only(self):
        tid = await self.submit(context_files={"a": "x"})
        C.write(self.h.ws.root, "task-gone", {"a": b"x"})
        again = P.SwarmOrchestrator(self.h.agents, self.h.ws, self.h.db)
        self.assertTrue((self.folder(tid) / "a").exists())
        self.assertFalse(self.folder("task-gone").exists())
        s = again.task_summary(tid)
        self.assertEqual(s["status"], "PAUSED")
        self.assertIn("restarted", s["reason"])

    async def test_an_ended_task_with_files_is_not_continued_without_them(self):
        tid = await self.submit(context_files={"a": "x"})
        self.sw.cancel_task(tid)
        for again in (self.sw.continue_task(tid, "more"), self.sw.retry_task(tid), self.sw.add_subtask(tid, "more")):
            with self.assertRaisesRegex(ValueError, "deleted when it ended"): await again
        self.assertEqual(self.sw.tasks[tid]["status"], "CANCELLED")

    async def test_files_from_the_person_reach_the_goober_and_outlive_the_task(self):
        tid = await self.submit()
        self.sw._finish(tid, "DONE", "r")
        await self.sw.continue_task(tid, "here is the files", files=[("fix (1).py", "print(1"), (".env", "A=1")])
        t = self.sw.tasks[tid]
        self.assertEqual((t["status"], t["user_files"]), ("RUNNING", ["fix _1_.py", "_.env"]))
        said = [m for m in self.h.db.load_task_messages(tid) if m["kind"] == "FOLLOWUP"][-1]["body"]
        self.assertEqual(said, "here is the files\n\n📎 `fix _1_.py`, `_.env`")
        self.assertIn("task-context/fix _1_.py", self.h.queued("BLOOP")[-1].body)
        self.assertIn("print(1", self.sw._read_context(t, "task-context/fix _1_.py", 0, 0))
        self.assertEqual(t["untrusted"], [webguard.CONTEXT])
        self.sw._finish(tid, "DONE", "r")
        P.SwarmOrchestrator(self.h.agents, self.h.ws, self.h.db)   # (a restart sweeps)
        await self.sw.continue_task(tid, "", files=[("fix (1).py", "print(2)")])   # the newer version takes its place
        self.assertIn("print(2)", self.sw._read_context(t, "task-context/fix _1_.py", 0, 0))
        self.assertEqual(len(t["context_files"]), 2)
        self.sw.delete_task(tid)
        self.assertFalse(self.folder(tid).exists())

    async def test_files_from_the_person_next_to_a_clients(self):
        tid = await self.submit(context_files={"a": "x"})
        await self.sw.continue_task(tid, "hi", files=[("b", "y")])
        self.sw._finish(tid, "DONE", "r")
        self.assertEqual(os.listdir(self.folder(tid)), ["b"])
        with self.assertRaisesRegex(ValueError, "deleted when it ended"): await self.sw.continue_task(tid, "", files=[("c", "z")])
        self.assertEqual(os.listdir(self.folder(tid)), ["b"])

    async def test_too_much_from_the_person_changes_nothing(self):
        tid = await self.submit()
        self.sw._finish(tid, "DONE", "r")
        for files in ([("a", "x" * (C.MAX_FILE_BYTES + 1))], [(f"{i}", "x") for i in range(C.MAX_FILES + 1)]):
            with self.assertRaises(ValueError): await self.sw.continue_task(tid, "x", files=files)
        self.assertEqual(self.sw.tasks[tid]["status"], "DONE")
        self.assertNotIn("user_files", self.sw.tasks[tid])
        self.assertEqual(list(C.tidy([("a.b", "1"), ("A.b", "2"), ("x/../..", "3"), ("C:\\d\\e.py", "4")])), ["a.b", "A-2.b", "_", "e.py"])

    async def test_bad_input_starts_no_task(self):
        for kw in ({"output_format": "xml"}, {"context_files": {"../a": "x"}}):
            with self.assertRaises(ValueError): await self.sw.submit_task("g", "BLOOP", **kw)
        self.assertEqual(self.sw.tasks, {})

    async def test_json_answer(self):
        for reply in ('@DONE:{"a": 1}', '@DONE:```json\n{"a": 1}\n```', '{"a": 1}'):
            tid = await self.submit(output_format="json")
            await self.turn(reply)
            s = self.sw.task_summary(tid)
            self.assertEqual((s["status"], s["final_output"], s["error"], s["reason"], s["turns"]), ("DONE", '{"a": 1}', None, None, 1))
        self.assertIn("ANSWER FORMAT", self.h.agents.calls[0][1])

    async def test_json_answer_of_a_goober_with_tool_calls(self):
        tt = self.sw.turn_tools = goober_tools.TurnTools(self.sw)
        self.h.agents.agents["BLOOP"].config.oc_session = True

        async def run_raw(name, prompt, extra_env=None, **kw):
            async def call(tool, **args): return await tt.call("Bearer " + extra_env["GOOBER_TURN_TOKEN"], tool, args)
            self.assertIn("goober_read:task-context/", prompt.replace("goober_read ", "goober_read:"))
            self.assertIn("blue", await call("read", path="task-context/a.md"))
            if by_tool: await call("done", report=answers.pop(0)); return "OK", "Reported."
            return "OK", answers.pop(0)
        self.h.agents.run_raw = run_raw
        for by_tool, answers, status, last in ((True, ['{"a": 1}'], "DONE", '{"a": 1}'), (False, ['{"a": 1}'], "DONE", '{"a": 1}'),
                                               (True, ["no", "[2]"], "DONE", "[2]"), (True, ["no", "still no"], "FAILED", "still no")):
            tid = await self.submit(output_format="json", context_files={"a.md": "blue"})
            while q := self.h.queued("BLOOP"): await self.h.handle(q[0])
            s = self.sw.task_summary(tid)
            self.assertEqual((s["status"], s["final_output"], answers), (status, last, []))

    async def test_json_retries_once_then_fails_with_the_raw_answer(self):
        tid = await self.submit(output_format="json")
        await self.turn("@DONE:Here you go: {a}")
        self.assertEqual(self.sw.tasks[tid]["status"], "RUNNING")
        await self.turn("@DONE:NaN")
        s = self.sw.task_summary(tid)
        self.assertEqual((s["status"], s["final_output"], s["turns"]), ("FAILED", "NaN", 2))
        self.assertIn("not valid JSON", s["error"])
        self.assertEqual(self.h.queued("BLOOP"), [])

    async def test_json_retry_can_succeed(self):
        tid = await self.submit(output_format="json")
        await self.turn("@DONE:nope")
        await self.turn("@DONE:[1]")
        self.assertEqual(self.sw.task_summary(tid)["final_output"], "[1]")

    async def test_a_json_task_changes_no_files(self):
        await self.submit(output_format="json")
        await self.turn("@WRITE:b.py\n```\nx\n```\n@GIT:COMMIT:x")
        self.assertEqual(self.h.queued("BLOOP")[0].body.count("[JSON TASK DENIED]"), 2)
        self.assertFalse((self.h.repo / "b.py").exists())

    async def test_an_ordinary_task_is_as_before(self):
        tid = await self.submit()
        await self.turn("@DONE:not json")
        s = self.sw.task_summary(tid)
        self.assertEqual((s["status"], s["final_output"], s["lead_agent"]), ("DONE", "not json", "BLOOP"))
        self.assertGreaterEqual(s["duration_ms"], 0)

    async def test_the_summary_says_why(self):
        tid = await self.submit()
        self.assertIsNone(self.sw.task_summary(tid)["reason"])
        self.sw.on.clear()
        self.assertIn("switched off", self.sw.task_summary(tid)["reason"])
        self.sw.on.set()
        await self.sw.toggle_task(tid)
        self.assertIn("until they resume", self.sw.task_summary(tid)["reason"])
        await self.sw.toggle_task(tid)
        self.assertIsNone(self.sw.task_summary(tid)["reason"])
        t = self.sw.tasks[tid]
        t["asking"] = {"text": "red or blue?"}
        self.assertIn("red or blue?", self.sw.task_summary(tid)["reason"])
        t.pop("asking")
        self.sw._stall(t, P.Msg(tid, "USER", "BLOOP", "g", "b"), "BLOOP is unavailable")
        self.assertIn("BLOOP is unavailable", self.sw.task_summary(tid)["reason"])
        self.sw._finish(tid, "BLOCKED", "no access")
        s = self.sw.task_summary(tid)
        self.assertEqual((s["error"], s["reason"], s["final_output"]), ("no access", "no access", ""))

    async def test_cancel(self):
        tid = await self.submit()
        self.assertTrue(self.sw.cancel_task(tid))
        self.assertFalse(self.sw.cancel_task(tid))
        s = self.sw.task_summary(tid)
        self.assertEqual((s["status"], s["error"], s["reason"]), ("CANCELLED", None, "Cancelled by user."))
        with self.assertRaises(ValueError): self.sw.task_summary("task-0")


class Tools(unittest.TestCase):
    def test_the_mcp_server_offers_them(self):
        tree = ast.parse((Path(P.__file__).parent / "main.py").read_text())
        tools = {f.name: [a.arg for a in f.args.args] for f in tree.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and any(ast.unparse(d) == "mcp.tool()" for d in f.decorator_list)}
        self.assertEqual(tools["submit_task"], ["goal", "lead_agent", "output_format", "context_files", "deny_all", "library"])
        self.assertEqual(tools["get_task"], ["task_id"])
        self.assertEqual(tools["cancel_task"], ["task_id"])


if __name__ == "__main__":
    unittest.main()
