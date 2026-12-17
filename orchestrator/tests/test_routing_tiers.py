"""Plan steps 12-13: measured fit decides routing. The lead goes to the most reliable Goober; builders are also
judged on speed and first-try edits; a self-reported bid counts less than the track record."""
import unittest

from harness import Harness


class TierTests(unittest.IsolatedAsyncioTestCase):
    async def test_lead_prefers_reliable_parts_prefer_clean_edits(self):
        async with Harness(names=("STEADY", "QUICK")) as h:
            sw = h.swarm
            sw.stats["STEADY"] = {"done": 9, "blocked": 0, "fails": 0, "turns": 20, "secs": 2400.0, "recent": "oooooooooo",
                                  "edits": 10, "edit_fails": 6}
            sw.stats["QUICK"] = {"done": 3, "blocked": 2, "fails": 1, "turns": 20, "secs": 200.0, "recent": "ooooxooooo",
                                 "edits": 10, "edit_fails": 0}
            self.assertGreater(sw._prescore("STEADY", "x", "lead"), sw._prescore("QUICK", "x", "lead"))
            self.assertGreater(sw._prescore("QUICK", "x", "part"), sw._prescore("STEADY", "x", "part"))
            self.assertEqual(sw._candidates("x", n=1, role="lead"), ["STEADY"])
            self.assertEqual(sw._candidates("x", n=1), ["QUICK"])

    def test_rates_start_neutral(self):
        import protocol as P
        o = P.SwarmOrchestrator.__new__(P.SwarmOrchestrator)
        o.stats = {}
        self.assertEqual(o._speed("NEW"), 0.5)
        self.assertAlmostEqual(o._edit_rate("NEW"), 2 / 3)


if __name__ == "__main__":
    unittest.main()
