"""Tasks that ask nobody (submit_task's deny_all): what needs permission is refused at once, and other tasks ask as before."""
import subprocess, sys, unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import db as DB
import protocol as P
from harness import Harness


class DenyAll(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.h = Harness(names=("BLOOP", "SPLAT", "FIZZ")); self.addAsyncCleanup(self.h.close)
        for args in (["add", "-A"], ["commit", "-qm", "x"]):   # (a task's own checkout needs a commit to start from)
            subprocess.run(["git", *args], cwd=self.h.repo, check=True, capture_output=True)
        self.sw = self.h.swarm
        self.sw.settings.update(run_mode="ask", sandbox=False, review=False, questions="all")
        self.ran = []

        async def run(cmd, tid="", sites=(), agent=""): self.ran.append(cmd); return f"RUN {cmd} -> exit 0"
        self.sw._run = run

    async def submit(self, **kw): return await self.sw.submit_task("write a poem", "BLOOP", **kw)

    async def turn(self, reply):
        self.h.script("BLOOP", reply)
        await self.h.handle(self.h.queued("BLOOP")[0])

    async def test_a_command_is_refused_at_once_and_the_goober_goes_on(self):
        tid = await self.submit(deny_all=True)
        await self.turn("@RUN:make build")
        self.assertEqual((self.ran, self.sw.pending_runs), ([], {}))
        self.assertIn("NO PERMISSIONS", self.h.agents.calls[0][1])
        self.assertIn("[RUN DENIED]", self.h.queued("BLOOP")[0].body)      # it is told now, not when somebody answers
        self.assertIsNone(self.sw.task_summary(tid)["reason"])
        self.assertNotIn("APPROVE", [m.kind for m in self.sw.feed])

    async def test_every_kind_of_step_and_no_judge(self):
        tid = await self.submit(deny_all=True)
        for level in ("all", "fishy", "none"):
            self.sw.settings["questions"] = level
            self.sw._judge = lambda *a, **k: self.fail("judged")
            for res in (await self.sw._request_run(tid, "BLOOP", "make x", ""), await self.sw._request_run(tid, "BLOOP", "make serve", "", port=8000),
                        await self.sw._request_clone(tid, "BLOOP", "a/b", "", ""), await self.sw._request_pr(tid, "BLOOP", "t", "b", "")):
                self.assertIn("[RUN DENIED]", res)
        self.assertEqual((self.ran, self.sw.pending_runs), ([], {}))

    async def test_what_needs_no_permission_still_works(self):
        tid = await self.submit(deny_all=True)
        self.sw.settings["run_allow"] = ["make build"]
        self.assertIn("exit 0", await self.sw._request_run(tid, "BLOOP", "make build", ""))

    async def test_a_question_is_not_put_to_the_person(self):
        tid = await self.submit(deny_all=True)
        await self.turn("@ASK:Which colour?")
        self.assertNotIn("asking", self.sw.tasks[tid])
        self.assertIn("Nobody answers questions", self.h.queued("BLOOP")[0].body)

    async def test_other_tasks_ask_as_before_and_a_restart_keeps_it(self):
        tid, other = await self.submit(deny_all=True), await self.submit()
        self.assertIsNone(await self.sw._request_run(other, "BLOOP", "make x", ""))
        self.assertEqual([r["tid"] for r in self.sw.pending_runs.values()], [other])
        saved = DB.SwarmDB(str(self.h.db.db_path)).load_tasks()
        self.assertTrue(saved[tid]["deny_all"]); self.assertNotIn("deny_all", saved[other])


if __name__ == "__main__": unittest.main()
