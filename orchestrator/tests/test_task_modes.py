"""Plan step 15: task modes from the goal's shape (SwarmRouter / Antigravity modes / least orchestration that works)."""
import unittest

from harness import Harness, P


class ChooseModeTests(unittest.TestCase):
    def test_modes(self):
        self.assertEqual(P.choose_mode("Fix the typo in README.md"), "solo")
        self.assertEqual(P.choose_mode("Add three providers:\n- Groq\n- Mistral\n- Cerebras"), "swarm")
        self.assertEqual(P.choose_mode("Refactor the routing in protocol.py and agents.py so leads are chosen by score"),
                         "team")
        self.assertEqual(P.choose_mode("Audit the docs"), "team")


class ModeEffectTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_tasks_get_a_mode_and_solo_has_no_write_budget(self):
        async with Harness() as h:
            t = h.swarm._new_task("Fix the typo in README.md", "BLOOP")
            self.assertEqual(t["mode"], "solo")
            for i in range(P.LEAD_WRITE_BUDGET + 2):
                self.assertTrue(h.swarm._lead_may_write(t, "BLOOP", f"f{i}.py"))
            self.assertIn("MODE solo", h.swarm.build_prompt(P.Msg(t["id"], "USER", "BLOOP", t["goal"], "go"), t))
            chat = h.swarm._new_task("hi", "BLOOP", kind="chat", participants=[])
            self.assertNotIn("mode", chat)

    async def test_swarm_mode_prompt(self):
        async with Harness() as h:
            tid = h.task("x", mode="swarm")
            t = h.swarm.tasks[tid]
            self.assertIn("MODE swarm", h.swarm.build_prompt(P.Msg(tid, "USER", "BLOOP", "x", "go"), t))


if __name__ == "__main__":
    unittest.main()
