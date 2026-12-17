"""Plan step 14: part dependencies (swarms' GraphWorkflow). @SPLIT:brief|files|after:s1 waits, then starts by itself
with the reports of what it builds on; a blocked prerequisite blocks it."""
import unittest

from harness import Harness, P
import goober_tools as G  # noqa: E402


class DepsTests(unittest.IsolatedAsyncioTestCase):
    async def test_fan_in(self):
        async with Harness(names=("BLOOP", "SPLAT", "ZORP"), scripts={
                "BLOOP": ["@SPLIT:make the parser|parse.py\n@SPLIT:make the cli on top|cli.py|after:s1\n@WAIT"]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            s1, s2 = t["subtasks"]
            self.assertEqual(s2["status"], "waiting")
            self.assertEqual(s2["after"], ["s1"])
            self.assertIn("Files you own: cli.py", s2["msg"])
            self.assertNotIn("after:", s2["msg"])
            self.assertIn(s2, h.swarm._open_subs(t))       # the lead keeps waiting for it
            (m,) = [x for x in h.queued(s1["to"]) if x.sub == "s1"]
            h.script(s1["to"], "@DONE:parse() returns a list of rows")
            await h.handle(m)
            await __import__("asyncio").sleep(0)
            self.assertIn(s2["status"], ("queued", "running"))
            self.assertIn("parse() returns a list of rows", s2["msg"])
            self.assertTrue(s2.get("to"))

    async def test_blocked_prerequisite_blocks_the_part(self):
        async with Harness(names=("BLOOP", "SPLAT"), scripts={
                "BLOOP": ["@SPLIT:a|a2.py\n@SPLIT:b|b.py|after:s1\n@WAIT"]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            (m,) = [x for x in h.queued("SPLAT") if x.sub == "s1"]
            h.script("SPLAT", "@BLOCKED:no idea")
            await h.handle(m)
            self.assertEqual(t["subtasks"][1]["status"], "blocked")
            self.assertTrue(any("was waiting for s1" in x.body for x in h.queued("BLOOP")))

    def test_after_parsing_and_tool(self):
        self.assertEqual(P.AFTER_RE.search("brief|x.py|after:s1, s3").group(1), "s1, s3")
        self.assertIsNone(P.AFTER_RE.search("do it after: lunch"))
        self.assertEqual(G.to_command("split", {"brief": "b", "files": "x.py", "after": "s1"}),
                         ("cmd", "SPLIT", "b|x.py|after:s1"))


if __name__ == "__main__":
    unittest.main()
