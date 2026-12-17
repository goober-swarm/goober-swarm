"""#115: the commonest edit-format mistakes are tolerated (as aider's edit blocks do), still needing one match."""
import unittest

from harness import Harness, P

SRC = "def f():\n    x = 1\n    if x:\n        return x\n    return 0\n"


class ApplyHunkTests(unittest.TestCase):
    def test_exact(self):
        out, why = P.apply_hunk(SRC, "    x = 1\n", "    x = 2\n")
        self.assertEqual(why, "")
        self.assertIn("x = 2", out)

    def test_ambiguous_and_missing(self):
        self.assertEqual(P.apply_hunk("a\na\n", "a", "b"), (None, "matches 2 times"))
        self.assertEqual(P.apply_hunk(SRC, "nothing like it", "b")[0], None)

    def test_line_numbers_copied_from_read(self):
        old = "    2      x = 1\n    3      if x:"
        new = "    2      x = 5\n    3      if x:"
        out, why = P.apply_hunk(SRC, old, new)
        self.assertEqual(why, "")
        self.assertEqual(out, SRC.replace("x = 1", "x = 5"))

    def test_trailing_whitespace(self):
        out, _ = P.apply_hunk("a = 1   \nb = 2\n", "a = 1\nb = 2", "a = 3\nb = 2")
        self.assertEqual(out, "a = 3\nb = 2\n")

    def test_dedented_block_is_reindented(self):
        out, why = P.apply_hunk(SRC, "if x:\n    return x", "if x > 0:\n    return x * 2")
        self.assertEqual(why, "")
        self.assertIn("    if x > 0:\n        return x * 2\n", out)

    def test_fuzzy_still_needs_one_match(self):
        self.assertIsNone(P.apply_hunk("  a\n    a\n", "a", "b")[0])


class EditStatsTests(unittest.IsolatedAsyncioTestCase):
    async def test_edit_failures_are_counted(self):
        bad = "@EDIT:a.py\n```\n<<<<<<< SEARCH\nnot there\n=======\nx\n>>>>>>> REPLACE\n```"
        good = "@EDIT:a.py\n```\n<<<<<<< SEARCH\nprint('hi')\n=======\nprint('yo')\n>>>>>>> REPLACE\n```"
        async with Harness(scripts={"BLOOP": [bad, good]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "do it")
            (fb,) = h.queued("BLOOP")
            await h.handle(fb)
            st = h.swarm.stats_for("BLOOP")
            self.assertEqual((st["edits"], st["edit_fails"]), (2, 1))


if __name__ == "__main__":
    unittest.main()
