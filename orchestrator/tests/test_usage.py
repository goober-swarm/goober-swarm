"""#121: usage on results: turns, seconds and tokens per task, per Goober and per part."""
import unittest

from harness import Harness


class UsageTests(unittest.IsolatedAsyncioTestCase):
    async def test_usage_adds_up(self):
        async with Harness(scripts={"BLOOP": ["@SPLIT:part|x.py", "@WAIT"], "SPLAT": ["@DONE:did it"]}) as h:
            h.agents.agents["BLOOP"].last_tokens = 100
            h.agents.agents["SPLAT"].last_tokens = 40
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            (m,) = h.queued("SPLAT")
            await h.handle(m)
            u = t["usage"]
            self.assertEqual(u["turns"], 2)
            self.assertEqual(u["tokens"], 140)
            self.assertEqual(u["by"]["BLOOP"]["tokens"], 100)
            self.assertEqual(u["by"]["SPLAT"]["turns"], 1)
            self.assertEqual(t["subtasks"][0]["usage"]["tokens"], 40)
            self.assertGreaterEqual(u["secs"], 0)


if __name__ == "__main__":
    unittest.main()
