"""The SearXNG URL saved in Settings is used again after the orchestrator restarts."""
import asyncio
import json
import unittest

from harness import Harness, P


class TestSearxngSettingSurvivesRestart(unittest.TestCase):
    def test_saved_url_reaches_web_search_on_start(self):
        async def go():
            async with Harness() as h:
                h.swarm.update_settings(searxng_url="http://127.0.0.1:8888/")
                self.assertEqual(json.loads(P.STATE_FILE.read_text())["searxng_url"], "http://127.0.0.1:8888")
                again = P.SwarmOrchestrator(h.agents, h.ws, h.db)   # what a restart builds
                self.assertEqual(again.web.searxng_url, "http://127.0.0.1:8888")
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
