"""ZONK (Kilo CLI) runs as the swarm's `goober` agent: Kilo's own tools are denied, so a headless run doesn't end
in an auto-rejected tool call and lose the turn. Every test points OC_CONFIG/KILO_CONFIG at a temporary folder, so
the suite never reads or writes the real ~/.config/opencode or ~/.config/kilo of whoever runs it."""
import contextlib
import io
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
        self.oc = self.tmp / "opencode" / "opencode.json"
        self.kilo = self.tmp / "kilo" / "kilo.jsonc"
        self.p = [mock.patch.object(A, "OC_CONFIG", self.oc),
                  mock.patch.object(A, "KILO_CONFIG", self.kilo)]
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
        agent = json.loads(self.kilo.read_text())["agent"]["goober"]
        self.assertEqual(agent["permission"]["bash"], "deny")

    def test_slim_agent_keeps_only_the_swarms_mcp_tools(self):
        """Groq Goobers run the slim agent: `"*": False` alone also switched off the goober MCP tools (#116)."""
        A.ensure_slim_agent()
        slim = json.loads(self.oc.read_text())["agent"][A.SLIM_AGENT]
        self.assertEqual(slim["tools"], {"*": False, "goober_*": True})
        self.assertNotIn("@READ", slim["prompt"])
        self.assertIn("goober_read", slim["prompt"])

    def test_existing_kilo_settings_are_kept_and_comments_left_alone(self):
        self.kilo.parent.mkdir(parents=True)
        self.kilo.write_text(json.dumps({"$schema": "x", "model": "mine"}))
        A.ensure_slim_agent()
        got = json.loads(self.kilo.read_text())
        self.assertEqual(got["model"], "mine")
        self.assertIn("goober", got["agent"])

    def test_commented_kilo_config_is_left_unchanged_without_an_error(self):
        """A JSONC config (comments) is left exactly as it is, with a one-line note, never a parse error."""
        self.kilo.parent.mkdir(parents=True)
        original = '{ // my notes\n "model": "mine" /* keep me */\n}\n'
        self.kilo.write_text(original)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            A.ensure_slim_agent()          # must not raise
        self.assertEqual(self.kilo.read_text(), original)       # untouched
        self.assertIn("comments", out.getvalue())               # clear one-line note
        self.assertNotIn("Expecting property name", out.getvalue())


if __name__ == "__main__":
    unittest.main()
