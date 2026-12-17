"""#116 step 1: each command runs through its own handler, so a tool call can use the same path as a tag."""
import unittest

from harness import Harness, P


class HandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_handlers_called_directly(self):
        async with Harness() as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", "goal", ""), t, True, False, "")
            await h.swarm._do_cmd(ctx, "READ", "a.py")
            self.assertIn("print('hi')", ctx.fb[-1])
            await h.swarm._do_write(ctx, "b.py", "x = 1")
            self.assertTrue((h.ws.active_repo / "b.py").exists())
            self.assertIn("b.py", t["files"])
            await h.swarm._do_edit(ctx, "b.py", "<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE")
            self.assertEqual((h.ws.active_repo / "b.py").read_text(), "x = 2\n")
            await h.swarm._do_cmd(ctx, "SPLIT", "build c|c.py")
            self.assertTrue(ctx.routed)
            self.assertEqual(len(ctx.new_subs), 1)

    async def test_helper_split_is_refused(self):
        async with Harness() as h:
            tid = h.task()
            ctx = P.TurnCtx(P.Msg(tid, "BLOOP", "SPLAT", "goal", "", "s1"), h.swarm.tasks[tid], False, True, "")
            await h.swarm._do_cmd(ctx, "SPLIT", "more|x.py")
            self.assertFalse(ctx.routed)
            self.assertIn("Only the lead", ctx.fb[-1])


if __name__ == "__main__":
    unittest.main()
