"""Long-running jobs (#384): the real supervisor, run here without the sandbox by a stand-in for the task runner."""
import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import jobs
import protocol as P
import task_runner as R
import task_sandbox as S
from harness import Harness


class LocalRunner(R.Runner):
    """The runner's own sync and fetch; its commands run on this machine, with /workspace as the private copy."""

    def __init__(self):
        super().__init__(os.getuid()); self.procs, self.headers = {}, []

    async def call(self, h, payload=b"", timeout=60):
        self.headers.append(h)
        try: return await self.dispatch(h, payload)
        except (ValueError, RuntimeError, OSError) as e: raise S.SandboxError(str(e)) from None

    def popen(self, space, h, **kw):
        cmd = h["command"].replace("/workspace", str(space.ws))
        env = {"PATH": os.environ["PATH"], "HOME": str(space.home), "PORT": str(h.get("port", 0))}
        return subprocess.Popen(["/bin/sh", "-c", cmd], cwd=space.ws, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)

    async def serve(self, space, h):
        self.sites(h); space.ensure()
        p = self.procs[h["space"]] = self.popen(space, h)
        for _ in range(100):
            if await jobs.look({"port": h["port"]}, 1): return {"up": True, "log": ""}
            if p.poll() is not None: break
            await asyncio.sleep(0.05)
        return {"up": False, "log": p.stdout.read().decode()}

    async def run(self, space, h):
        p = self.popen(space, h)
        out, _ = await asyncio.to_thread(p.communicate)
        return {"exit": p.returncode, "output": out.decode(), "changes": []}

    def end(self, key):
        if p := self.procs.pop(key, None):
            subprocess.run(["pkill", "-KILL", "-P", str(p.pid)]); p.kill(); p.wait(); p.stdout.close()

    async def dispatch(self, h, payload):
        if h["op"] in ("stop", "drop"): self.end(h["space"])
        return await super().dispatch(h, payload)


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._t = tempfile.TemporaryDirectory(); self.addCleanup(self._t.cleanup)
        p = unittest.mock.patch.object(R, "STATE", Path(self._t.name) / "state"); p.start(); self.addCleanup(p.stop)
        self.h = Harness(names=("BLOOP", "SPLAT")); self.addAsyncCleanup(self.h.close)
        self.sw, self.repo = self.h.swarm, self.h.repo
        self.runner = self.sw.sandbox = LocalRunner()
        self.addCleanup(lambda: [self.runner.end(k) for k in list(self.runner.procs)])
        self.sw.settings.update(run_mode="all", sandbox=True, review=False)
        self.tid = self.h.task(); self.t = self.sw.tasks[self.tid]

    async def start(self, cmd, **kw):
        return await self.sw._request_run(self.tid, "BLOOP", cmd, "", job=True, **kw)

    async def ended(self, jid="j1"):
        j = self.sw._job(self.tid, jid)
        for _ in range(100):
            await self.sw._look_at_job(self.t, j)
            if j["state"] != "running": return j
            await asyncio.sleep(0.1)
        self.fail(f"still running: {j}")

    def inbox(self, who="BLOOP"):
        q, out = self.sw.queues.get(who), []
        while q and not q.empty(): out.append(q.get_nowait())
        return out


class Jobs(Case):
    async def test_it_runs_on_its_own_and_its_files_come_back(self):
        out = await self.start("echo one; echo two > new.txt; mkdir -p d; echo three > d/x; echo changed > a.py; sleep 0.5; echo last; exit 3")
        self.assertIn("JOB j1 STARTED", out)
        self.assertEqual((self.repo / "a.py").read_text(), "print('hi')\n")   # its own copy
        j = await self.ended()
        self.assertEqual((j["state"], j["exit"]), ("done", 3)); self.assertIn("last", j["tail"])
        self.assertEqual([(self.repo / f).read_text() for f in ("new.txt", "d/x", "a.py")], ["two\n", "three\n", "changed\n"])
        (m,) = self.inbox()
        self.assertIn("exit 3", m.body); self.assertIn("new.txt (new)", m.body)
        self.assertFalse((R.STATE / "work" / j["space"]).exists())            # its copy is gone

    async def test_what_a_job_left_in_the_background_counts(self):
        await self.start("(sleep 1; echo late > late.txt) > /dev/null 2>&1 &")
        await asyncio.sleep(0.3)
        await self.sw._look_at_job(self.t, self.t["jobs"][0])
        self.assertEqual(self.t["jobs"][0]["state"], "running")
        await self.ended()
        self.assertEqual((self.repo / "late.txt").read_text(), "late\n")

    async def test_stopping_it_keeps_what_it_made(self):
        await self.start("echo half > half.txt; exec sleep 60")
        await asyncio.sleep(0.4)
        proc = self.runner.procs[self.t["jobs"][0]["space"]]
        out = await self.sw.stop_job(self.tid, "j1", by="USER")
        self.assertIn("The user stopped it", out); self.assertIn("The user stopped it", self.inbox()[0].body)
        self.assertEqual((self.repo / "half.txt").read_text(), "half\n")
        self.assertIsNotNone(proc.poll())
        with self.assertRaises(ValueError): await self.sw.stop_job(self.tid, "j1", by="USER")

    async def test_the_same_rules_as_a_command(self):
        self.sw.settings["run_mode"] = "ask"
        self.assertIsNone(await self.start("touch x"))
        (r,) = self.sw.pending_runs.values()
        self.assertTrue(r["job"]); self.assertEqual(self.t.get("jobs"), None)
        await self.sw.decide_run(r["id"], "allow")
        await self.ended(); self.assertTrue((self.repo / "x").exists())
        self.sw.settings["run_mode"] = "all"
        self.assertIsNone(await self.start("[sites x.example] make"))         # a new site asks
        await self.sw.decide_run(next(iter(self.sw.pending_runs)), "allow")
        self.assertEqual([h["sites"] for h in self.runner.headers if h["op"] == "serve"], [[], ["x.example"]])
        self.sw.settings["run_mode"] = "off"
        self.assertIn("[RUN DISABLED]", await self.start("ls"))
        self.sw.settings.update(run_mode="all", sandbox=False)
        self.assertIn("[JOB ERROR]", await self.start("touch y"))

    async def test_a_goober_waits_and_the_end_wakes_it(self):
        self.h.script("BLOOP", "@JOB:start sleep 0.5; echo ok", "@DONE:all done")
        await self.h.handle(self.tid, "BLOOP", "go"); self.inbox()
        await self.h.handle(self.tid, "BLOOP", "go")                          # @DONE while it runs: it waits instead
        self.assertEqual((self.t["status"], self.inbox()), ("RUNNING", []))
        self.assertEqual(self.t["job_wait"], "BLOOP"); self.assertIsNotNone(self.t["waiting_since"])   # the clock stands still
        await self.ended()
        (m,) = self.inbox(); self.assertIn("exit 0", m.body)
        self.h.script("BLOOP", "@DONE:all done")
        await self.sw._handle(m)
        self.assertEqual(self.t["status"], "DONE"); self.assertNotIn("waiting_since", self.t)

    async def test_a_restart_of_the_orchestrator_finds_it_again(self):
        await self.start("sleep 0.6; echo later > later.txt")
        t = self.h.db.load_tasks()[self.tid]
        S.SPACES.clear()
        sw = P.SwarmOrchestrator(self.h.agents, self.h.ws, self.h.db)
        sw.sandbox = self.runner
        t = sw.tasks[self.tid]
        while t["jobs"][0]["state"] == "running": await sw._look_at_job(t, t["jobs"][0]); await asyncio.sleep(0.1)
        self.assertEqual((t["jobs"][0]["state"], (self.repo / "later.txt").read_text()), ("done", "later\n"))
        self.assertEqual(len(sw.parked[self.tid]), 1)                         # it hears of it when the task goes on

    async def test_a_restart_of_the_vm_ends_it_but_not_its_files(self):
        await self.start("echo kept > kept.txt; sleep 60"); await asyncio.sleep(0.4)
        self.runner.end(self.t["jobs"][0]["space"])
        for _ in range(jobs.LOST_AFTER): await self.sw._look_at_job(self.t, self.t["jobs"][0])
        self.assertEqual((self.t["jobs"][0]["state"], (self.repo / "kept.txt").read_text()), ("lost", "kept\n"))

    async def test_the_end_of_the_task_ends_its_jobs(self):
        await self.start("sleep 60")
        proc = self.runner.procs[self.t["jobs"][0]["space"]]
        self.sw.cancel_task(self.tid); await asyncio.sleep(0.5)
        self.assertIsNotNone(proc.poll())
        self.assertEqual(self.h.db.load_tasks()[self.tid]["jobs"][0]["state"], "stopped")

    async def test_limits(self):
        for _ in range(jobs.MAX_PER_TASK): self.assertIn("STARTED", await self.start("sleep 60"))
        self.assertIn("[JOB ERROR] At most", await self.start("sleep 60"))
        with unittest.mock.patch.dict(jobs.T.LIMITS, max_file_bytes=1000):
            await self.sw.stop_job(self.tid, "j1", by="BLOOP")
            await self.start("head -c 2000 /dev/zero > big.bin; echo s > small.txt")
            await self.ended("j3")
        self.assertIn("NOT saved", self.inbox()[-1].body)
        self.assertEqual([(self.repo / f).exists() for f in ("big.bin", "small.txt")], [False, True])

    async def test_a_file_changed_meanwhile_is_not_overwritten(self):
        await self.start("echo job > a.py; sleep 0.3")
        (self.repo / "a.py").write_text("mine\n")
        await self.ended()
        self.assertEqual((self.repo / "a.py").read_text(), "mine\n"); self.assertIn("CONFLICT", self.inbox()[0].body)

    async def test_a_time_limit(self):
        j = await jobs.start(self.runner, self.h.ws.root, self.repo, self.tid, "x", "sleep 60", [], "x", hours=0.5 / 3600)
        for _ in range(60):
            if not (s := await jobs.look(j))["running"]: break
            await asyncio.sleep(0.1)
        self.assertEqual((s["running"], s["why"]), (False, "time limit"))


if __name__ == "__main__": unittest.main()
