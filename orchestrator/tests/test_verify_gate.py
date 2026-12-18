"""#120: the deterministic verify gate. The repo's own checks run when a lead says @DONE on a task with changed
files; red holds the @DONE (a few times), green goes on to the reviewer with the result as fact."""
import json
import tempfile
import unittest
from pathlib import Path

from harness import Harness, P
import verify  # noqa: E402


class ChecksForTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_none(self):
        self.assertEqual(verify.checks_for(self.root), [])

    def test_verify_file_wins(self):
        (self.root / ".goober").mkdir()
        (self.root / ".goober" / "verify").write_text("# checks\nmake test\n\nmake lint\n")
        (self.root / "pytest.ini").write_text("[pytest]\n")
        self.assertEqual(verify.checks_for(self.root), [("verify 1", "make test"), ("verify 2", "make lint")])

    def test_goober_swarm_itself(self):
        (self.root / "orchestrator" / "tests").mkdir(parents=True)
        self.assertEqual([c for _, c in verify.checks_for(self.root)],
                         ["python3 -m compileall -q orchestrator", "python3 -m unittest discover -s orchestrator/tests"])

    def test_pytest_and_npm(self):
        (self.root / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
        self.assertEqual(verify.checks_for(self.root), [("tests", "python3 -m pytest -q -x")])
        (self.root / "pyproject.toml").unlink()
        (self.root / "package.json").write_text(json.dumps({"scripts": {"test": "echo \"Error: no test specified\""}}))
        self.assertEqual(verify.checks_for(self.root), [])
        (self.root / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run"}}))
        self.assertEqual(verify.checks_for(self.root), [("tests", "npm test --silent")])

    def test_passed(self):
        self.assertTrue(verify.passed("RUN x -> exit 0\n```\nok\n```"))
        self.assertTrue(verify.passed("RUN x -> exit 0 (sandboxed)\n"))
        self.assertFalse(verify.passed("RUN x -> exit 1\n"))
        self.assertFalse(verify.passed("RUN x -> exit timeout after 180s\n"))


class GateInTheLoopTests(unittest.IsolatedAsyncioTestCase):
    async def _setup(self, h, ok):
        (h.ws.active_repo / ".goober").mkdir(exist_ok=True)
        (h.ws.active_repo / ".goober" / "verify").write_text("check-it\n")
        h.swarm.settings["run_mode"] = "all"
        h.swarm.settings["review"] = False
        ran = []

        async def run(cmd, tid=""):
            ran.append(cmd)
            return f"RUN {cmd} -> exit {0 if ok() else 1}\n```\n{'fine' if ok() else 'boom'}\n```"
        h.swarm._run = run
        tid = h.task()
        h.swarm.tasks[tid]["files"] = ["a.py"]
        return tid, ran

    async def test_red_holds_then_green_passes(self):
        state = {"ok": False}
        async with Harness(scripts={"BLOOP": ["@DONE:fixed", "@DONE:fixed now"]}) as h:
            tid, ran = await self._setup(h, lambda: state["ok"])
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            self.assertEqual(t["status"], "RUNNING")
            (fb,) = h.queued("BLOOP")
            self.assertIn("[VERIFY FAILED]", fb.body)
            self.assertIn("boom", fb.body)
            state["ok"] = True
            await h.handle(fb)
            self.assertEqual(t["status"], "DONE")
            self.assertEqual(ran, ["check-it", "check-it"])
            self.assertIn("✓ verify 1", t["verify_summary"])

    async def test_still_red_after_the_holds_goes_through_marked(self):
        async with Harness(scripts={"BLOOP": ["@DONE:x"] * (verify.MAX_HOLDS + 1)}) as h:
            tid, _ = await self._setup(h, lambda: False)
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            for _ in range(verify.MAX_HOLDS):
                (fb,) = h.queued("BLOOP")
                await h.handle(fb)
            self.assertEqual(t["status"], "DONE")
            self.assertIn("Verify gate still failing", t["result"])

    async def test_ask_mode_runs_only_allowed_checks(self):
        async with Harness(scripts={"BLOOP": ["@DONE:x"]}) as h:
            tid, ran = await self._setup(h, lambda: False)
            h.swarm.settings["run_mode"] = "ask"
            await h.handle(tid, "BLOOP", "do it")
            self.assertEqual(ran, [])
            t = h.swarm.tasks[tid]
            self.assertIn("skipped", t["verify_summary"])
            self.assertIn("Not tested", t["result"])   # #169: the person sees it in the result, not only the brief

    async def test_reviewer_gets_the_gate_result(self):
        async with Harness(scripts={"BLOOP": ["@DONE:x"]}) as h:
            tid, _ = await self._setup(h, lambda: True)
            h.swarm.settings["review"] = True
            await h.handle(tid, "BLOOP", "do it")
            sub = h.swarm.tasks[tid]["subtasks"][-1]
            self.assertTrue(sub.get("review"))
            self.assertIn("✓ verify 1: `check-it`", sub["msg"])


if __name__ == "__main__":
    unittest.main()
