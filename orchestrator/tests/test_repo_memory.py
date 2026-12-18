"""Plan 20: cross-task memory. A finished work task's decisions, interfaces and findings (and a one-line outcome) are
kept per repo, and the next lead on that repo sees them."""
import tempfile
import unittest
from pathlib import Path

from harness import Harness, P
import repo_memory as M  # noqa: E402


class RepoMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def task(self, tid, **kw):
        return {"id": tid, "kind": "work", "goal": "add a parser", "status": "DONE", "result": "parser added",
                "ledger": [{"by": "A", "kind": "decision", "text": "use json, not yaml"},
                           {"by": "A", "kind": "progress", "text": "half done"},
                           {"by": "B", "kind": "interface", "text": "parse() returns a dict"}], **kw}

    def test_remember_and_text(self):
        self.assertEqual(M.text(self.root, "app"), "")
        self.assertEqual(M.remember(self.root, "app", self.task("t1")), 3)
        kinds = [e["kind"] for e in M.load(self.root, "app")]
        self.assertEqual(kinds, ["decision", "interface", "outcome"])
        txt = M.text(self.root, "app")
        self.assertIn("REPO MEMORY", txt)
        self.assertIn("[decision] use json, not yaml", txt)
        self.assertIn("[outcome] DONE: add a parser -> parser added", txt)
        self.assertNotIn("half done", txt)
        self.assertEqual(M.remember(self.root, "app", self.task("t2")), 1)   # same notes again: only the outcome
        self.assertEqual(M.repos(self.root), ["app"])
        self.assertTrue(M.forget(self.root, "app"))
        self.assertEqual(M.load(self.root, "app"), [])

    def test_skips_and_caps(self):
        self.assertEqual(M.remember(self.root, "app", self.task("e", eval_case="c1")), 0)
        self.assertEqual(M.remember(self.root, "app", self.task("c", kind="chat")), 0)
        for i in range(M.MEMORY_MAX + 5):
            M.remember(self.root, "app", {"id": f"t{i}", "kind": "work", "goal": f"g{i} " + "x" * 200, "status": "DONE"})
        self.assertEqual(len(M.load(self.root, "app")), M.MEMORY_MAX)
        txt = M.text(self.root, "app")
        self.assertLess(len(txt), M.MEMORY_CHARS + 400)
        self.assertIn(f"g{M.MEMORY_MAX + 4} ", txt)   # newest kept

    def test_repo_key(self):
        self.assertEqual(M.repo_key(self.root, self.root), "_workspace")
        self.assertEqual(M.repo_key(self.root / "shop", self.root), "shop")


class RepoMemoryInTheLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_next_lead_sees_the_last_task(self):
        async with Harness(scripts={"BLOOP": ["@NOTE:decision|store prices in cents\n@WAIT"]}) as h:
            t1 = h.task()
            await h.handle(t1, "BLOOP", "go")
            h.swarm._finish(t1, "DONE", "done")
            t2 = h.swarm.tasks[h.task()]
            self.assertEqual(t2["repo"], h.swarm.tasks[t1]["repo"])
            self.assertIn("store prices in cents", h.swarm.memory_text(t2))
