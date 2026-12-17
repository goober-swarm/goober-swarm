"""Plan step 19: an eval set from the repo's own history (SWE-bench style), scored by the fix's tests, per version."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from harness import Harness  # noqa: F401  (puts orchestrator/ on the path)
import evalset as E  # noqa: E402


def git(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


class EvalSetTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        r = self.repo = self.root / "repo"
        (r / "orchestrator" / "tests").mkdir(parents=True)
        git(r, "init", "-q"); git(r, "config", "user.email", "t@t"); git(r, "config", "user.name", "t")
        (r / "orchestrator" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
        git(r, "add", "-A"); git(r, "commit", "-qm", "start")
        (r / "orchestrator" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        (r / "orchestrator" / "tests" / "test_calc.py").write_text(
            "import sys, unittest\nsys.path.insert(0, '..')\nimport calc\n\n"
            "class T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(calc.add(2, 2), 4)\n")
        git(r, "add", "-A"); git(r, "commit", "-qm", "Fix add (#7)")
        (r / "README").write_text("x\n")
        git(r, "add", "-A"); git(r, "commit", "-qm", "docs (#8)")   # no code + test: not a case

    def tearDown(self):
        self._tmp.cleanup()

    def test_build_prepare_score(self):
        (case,) = E.build_cases(self.repo)
        self.assertEqual((case["issue"], case["goal"], case["tests"]), ("7", "Fix add", ["orchestrator/tests/test_calc.py"]))
        co = E.prepare(self.repo, case, self.root / "runs" / case["id"])
        self.assertIn("a - b", (co / "orchestrator" / "calc.py").read_text())     # the base, without the fix
        self.assertTrue((co / "orchestrator" / "tests" / "test_calc.py").exists())  # with the fix's tests
        self.assertEqual(subprocess.run(["git", "remote"], cwd=co, capture_output=True, text=True).stdout, "")
        self.assertIn("unittest", (co / ".goober" / "verify").read_text())
        self.assertFalse(E.score(co, case)["passed"])
        (co / "orchestrator" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        self.assertTrue(E.score(co, case)["passed"])
        self.assertIn("do not commit", E.goal_for(case))

    def test_record_and_summarize(self):
        p = self.root / "results.jsonl"
        c = {"id": "abc"}
        E.record(p, "v1", c, {"passed": True}, {"steps": 10, "usage": {"tokens": 1000}})
        E.record(p, "v1", c, {"passed": False}, {"steps": 20})
        E.record(p, "v2", c, {"passed": True}, {"steps": 6})
        s = E.summarize(p)
        self.assertEqual(s["v1"], {"runs": 2, "passed": 1, "pass_rate": 0.5, "mean_turns": 15.0, "mean_tokens": 500})
        self.assertEqual(s["v2"]["pass_rate"], 1.0)
        self.assertEqual(E.summarize(self.root / "none.jsonl"), {})


if __name__ == "__main__":
    unittest.main()
