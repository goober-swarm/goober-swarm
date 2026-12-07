"""Provider-wide routing behaviour for issue #7 milestone 2."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protocol  # noqa: E402


class FakeAgents:
    def __init__(self, agents):
        self.agents = agents

    def get(self, name):
        return self.agents.get(name)


def agent(provider_id, model, cooldown_until=0):
    return SimpleNamespace(config=SimpleNamespace(provider_id=provider_id, model=model),
                           cooldown_until=cooldown_until)


class TestProviderAwareRouting(unittest.TestCase):
    def setUp(self):
        self.swarm = protocol.SwarmOrchestrator.__new__(protocol.SwarmOrchestrator)
        self.swarm.agents = FakeAgents({
            "POOL_A": agent("opencode-pool", "opencode/model-a"),
            "POOL_B": agent("opencode-pool", "opencode/model-b"),
            "ROUTER": agent("openrouter", "openrouter/model-c"),
            "LEGACY": agent("", "legacy/model-d"),
        })
        self.swarm.stats = {}

    def test_group_uses_provider_not_model_namespace(self):
        self.assertEqual(self.swarm._group("POOL_A"), "opencode-pool")
        self.assertEqual(self.swarm._group("POOL_B"), "opencode-pool")
        self.assertEqual(self.swarm._group("ROUTER"), "openrouter")
        self.assertEqual(self.swarm._group("LEGACY"), "legacy")

    def test_rate_limit_cools_down_other_profiles_on_same_provider(self):
        self.swarm.agents.agents["POOL_A"].cooldown_until = 100_900
        self.assertTrue(self.swarm._provider_rate_limited("POOL_B", now=100_000))
        self.assertFalse(self.swarm._provider_rate_limited("ROUTER", now=100_000))

    def test_provider_cooldown_expires_after_fifteen_minutes(self):
        self.swarm.agents.agents["POOL_A"].cooldown_until = 100_900
        self.assertFalse(self.swarm._provider_rate_limited("POOL_B", now=100_901))

    def test_missing_rate_limit_timestamp_does_not_cool_provider(self):
        self.assertFalse(self.swarm._provider_rate_limited("POOL_B", now=100_000))

    def test_long_provider_reset_is_respected(self):
        self.swarm.agents.agents["POOL_A"].cooldown_until = 200_000
        self.assertTrue(self.swarm._provider_rate_limited("POOL_B", now=100_000))


if __name__ == "__main__":
    unittest.main()
