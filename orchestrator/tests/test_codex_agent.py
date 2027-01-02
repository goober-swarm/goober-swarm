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

    def test_our_tools_need_no_approval_and_only_ours(self):
        """Without this Codex refused every goober_* call: "requires approval, but approval policy is never"."""
        args = next(c for c in A.ROSTER if c.name == "CHONK").mcp_args
        self.assertIn('mcp_servers.goober.default_tools_approval_mode="approve"', args)
        self.assertEqual([a for a in args if "approval" in a and not a.startswith("mcp_servers.goober.")], [])


NODE = ("(node:202533) [UNDICI-EHPA] Warning: EnvHttpProxyAgent is experimental, expect them to change at any time.\n"
        "(Use `node --trace-warnings ...` to show where the warning was created)\n")
RUN = ("OpenAI Codex v0.179.0\n--------\nworkdir: /w\nmodel: m\n--------\nuser\n\nmcp: goober/know started\n"
       "mcp: goober/know (completed)\ncodex\n{\"title\":\"A\"}\ntokens used\n14,795\n{\"title\":\"A\"}\n")


class TestTheAnswerAlone(unittest.TestCase):
    def test_warnings_before_the_banner_dont_hide_the_answer(self):
        for before in ("", NODE, "WARNING: proceeding, even though something\n", NODE + "Reading additional input\n"):
            out = A.clean_output((before + RUN).encode())
            self.assertEqual(A.codex_answer(out), '{"title":"A"}', before)

    def test_an_answer_that_only_mentions_codex_stays_whole(self):
        for text in ("I looked at it.\ncodex\nis a CLI", "codex\nOpenAI Codex v1 is out", "plain"):
            self.assertEqual(A.codex_answer(text), text)

    def test_nodes_warning_is_removed_for_every_cli_and_nothing_else_is(self):
        self.assertEqual(A.clean_output((NODE + "Waiting on s1.").encode()), "Waiting on s1.")
        self.assertEqual(A.clean_output(b"(node:1) Warning: x is old\nHi"), "Hi")
        keep = "The log says (node:1) Warning: x\n(Use `node --trace-warnings ...` to debug)"
        self.assertEqual(A.clean_output(keep.encode()), keep)


if __name__ == "__main__":
    unittest.main()
