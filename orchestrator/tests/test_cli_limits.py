"""What the AI CLIs may do by themselves, and which keys they get (#351). check_cli_tools.py tries the CLIs themselves."""
import json, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A

ROSTER = {c.name: c for c in A.ROSTER}


class Keys(unittest.TestCase):
    ENV = {"PATH": "/bin", "OPENROUTER_API_KEY": "or", "ANTHROPIC_API_KEY": "an", "GEMINI_API_KEY": "ge", "GOOGLE_GENERATIVE_AI_API_KEY": "ge",
           "CLOUDFLARE_API_KEY": "cf", "CLOUDFLARE_ACCOUNT_ID": "id", "GROQ_API_KEY": "gq", "XAI_API_KEY": "xa", "SOME_TOKEN": "t",
           "GH_TOKEN": "gh", "OTEL_EXPORTER_OTLP_HEADERS": "k=v", "DERP_MODEL": "m"}

    def has(self, name): return set(A.AgentManager.own_keys(ROSTER[name], self.ENV)) - {"PATH", "DERP_MODEL"}

    def test_each_cli_gets_only_its_own_key(self):
        self.assertEqual(self.has("SNARF"), {"ANTHROPIC_API_KEY"})
        self.assertEqual(self.has("GRONK"), {"XAI_API_KEY"})
        self.assertEqual(self.has("GLORP"), {"OPENROUTER_API_KEY"})
        self.assertEqual(self.has("HONK"), {"GH_TOKEN"})
        for name in ("DERP", "CHONK", "SPLAT", "KLONK"): self.assertEqual(self.has(name), set(), name)

    def test_every_goober_that_needs_a_key_gets_it(self):
        for c in A.ROSTER:
            keys = {k for k in (c.requires_env, c.key_env, c.account_env) if k}
            self.assertEqual(set(A.AgentManager.own_keys(c, dict.fromkeys(keys, "x"))), keys, c.name)
        gem = next(c for c in A.ROSTER if c.requires_env == "GEMINI_API_KEY")
        self.assertIn("GOOGLE_GENERATIVE_AI_API_KEY", A.AgentManager.own_keys(gem, self.ENV))


class Tools(unittest.TestCase):
    def test_every_cli_is_limited_or_marked(self):
        limits = {"agy": "command(*)", "codex": "shell_tool", "copilot": "--deny-tool", "vibe": "--disabled-tools", "grok": "--tools",
                  "claude": "--tools", "amp": str(A.CLI_DIR / "amp.json"), "acli": str(A.CLI_DIR / "rovodev.yml"), "kiro-cli": "--trust-tools="}
        for c in A.ROSTER:
            if c.cmd[0] in ("opencode", "kilo", "venice"): continue    # their own agent settings; Venice is a chat without tools
            self.assertIn(limits[c.cmd[0]], " ".join(c.cmd), c.name)
        self.assertIn("command(*)", " ".join(ROSTER["DERP"].session_cmd))
        self.assertEqual({c.name for c in A.ROSTER if c.own_tools}, {"DERP", "SNOOT", "KLONK", "ZAPP"})

    def test_the_settings_files(self):
        files = {p.name: t for p, t in A.CLI_FILES.items()}
        self.assertEqual(json.loads(files["amp.json"])["amp.tools.disable"], ["builtin:*"])
        self.assertEqual(json.loads(files["goober.json"])["tools"], [])
        self.assertNotIn("allow", files["rovodev.yml"]); self.assertIn("  default: deny\n", files["rovodev.yml"])
        json.loads(A.AGY_SETTINGS)


if __name__ == "__main__":
    unittest.main()
