"""Plan step 16: tool tiering. Core tags always; @SHOT/@SHOW/@SERVE and @FETCH/@WEB only when the goal needs them;
the rest named in one line, and @TOOLS explains them all."""
import unittest

from harness import Harness, P


class TierTests(unittest.TestCase):
    def test_core_only_for_a_plain_goal(self):
        h = P.tags_help("helper", "fix the off-by-one in parser.py")
        self.assertIn("@READ:path", h)
        self.assertNotIn("@SHOT:target", h)
        self.assertNotIn("@WEB:query", h)
        self.assertIn("More tags you can use: @SHOT @SHOW @SERVE @FETCH @WEB", h)

    def test_extras_when_needed(self):
        self.assertIn("@SHOT:target", P.tags_help("lead", "make the landing page responsive"))
        self.assertIn("@WEB:query", P.tags_help("lead", "check the provider pricing docs"))

    def test_no_goal_means_everything(self):
        self.assertNotIn("More tags", P.tags_help("lead"))


class ToolsTagTests(unittest.IsolatedAsyncioTestCase):
    async def test_tools_tag_explains_all(self):
        async with Harness(scripts={"BLOOP": ["@TOOLS"]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "go")
            (fb,) = h.queued("BLOOP")
            self.assertIn("@SHOT:target", fb.body)


if __name__ == "__main__":
    unittest.main()
