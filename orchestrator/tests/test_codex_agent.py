"""CHONK (Codex CLI) runs with Codex's own shell turned off, so it answers with the swarm's @ tags instead of trying
commands in `codex exec`'s read-only sandbox and blocking on "read-only filesystem"."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A


class TestCodexAgent(unittest.TestCase):
    def test_command_turns_off_codex_shell_and_approvals(self):
        mgr = A.AgentManager.__new__(A.AgentManager)
        chonk = A.AgentState(next(c for c in A.ROSTER if c.name == "CHONK"))
        with mock.patch.object(A.AgentManager, "_load_env", return_value={}), \
                mock.patch.object(A.AgentManager, "model_for", return_value=""):
            cmd, _ = mgr.command_for(chonk, "hi there")
        self.assertEqual(cmd[:2], ["codex", "exec"])
        joined = " ".join(cmd)
        self.assertIn("--disable shell_tool", joined)
        self.assertIn("--disable unified_exec", joined)
        self.assertIn("approval_policy=never", joined)
        self.assertEqual(cmd[-1], "hi there")   # the prompt stays last (image args come after it)


if __name__ == "__main__":
    unittest.main()
