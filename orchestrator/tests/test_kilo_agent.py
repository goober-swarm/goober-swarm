"""ZONK (Kilo CLI) runs as the swarm's `goober` agent: Kilo's own tools are denied, so a headless run doesn't end
in an auto-rejected tool call and lose the turn."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A


class TestKiloAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = [mock.patch.object(A, "OC_CONFIG", self.tmp / "opencode" / "opencode.json"),
                  mock.patch.object(A, "KILO_CONFIG", self.tmp / "kilo" / "kilo.jsonc")]
        for x in self.p: x.start()

    def tearDown(self):
        for x in self.p: x.stop()

    def test_command_uses_the_goober_agent_with_tools_denied(self):
        mgr = A.AgentManager.__new__(A.AgentManager)
        zonk = A.AgentState(next(c for c in A.ROSTER if c.name == "ZONK"))
        with mock.patch.object(A.AgentManager, "_load_env", return_value={}), \
                mock.patch.object(A.AgentManager, "model_for", return_value="kilo/kilo-auto/free"):
            cmd, _ = mgr.command_for(zonk, "hi")
        self.assertEqual(cmd[:4], ["kilo", "run", "--agent", "goober"])
        self.assertEqual(cmd[-1], "hi")
        agent = json.loads((self.tmp / "kilo" / "kilo.jsonc").read_text())["agent"]["goober"]
        self.assertEqual(agent["permission"]["bash"], "deny")

    def test_existing_kilo_settings_are_kept_and_comments_left_alone(self):
        cfg = self.tmp / "kilo" / "kilo.jsonc"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"$schema": "x", "model": "mine"}))
        A.ensure_slim_agent()
        got = json.loads(cfg.read_text())
        self.assertEqual(got["model"], "mine")
        self.assertIn("goober", got["agent"])
        cfg.write_text('{ // my notes\n "model": "mine" }')
        A.ensure_slim_agent()
        self.assertIn("// my notes", cfg.read_text())


if __name__ == "__main__":
    unittest.main()
