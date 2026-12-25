import unittest
from pathlib import Path

from orchestrator.tests.harness import Harness


class ConductorSettingsTests(unittest.IsolatedAsyncioTestCase):
    def test_settings_api_wires_conductor(self):
        # SettingsReq and the /api/settings handler must accept and pass conductor.
        src = Path(__file__).resolve().parents[1].joinpath("main.py").read_text()
        self.assertIn("conductor: Optional[bool] = None", src)
        self.assertIn("req.conductor", src)

    async def test_update_settings_persists_conductor(self):
        async with Harness() as h:
            self.assertFalse(h.swarm.settings.get("conductor"))
            out = h.swarm.update_settings(conductor=True)
            self.assertTrue(out["conductor"])
            self.assertTrue(h.swarm.settings["conductor"])
            out = h.swarm.update_settings(conductor=False)
            self.assertFalse(out["conductor"])


class ConductorUiTests(unittest.TestCase):
    def test_settings_ui_has_conductor_toggle(self):
        html = Path(__file__).resolve().parents[1].joinpath("static/index.html").read_text()
        self.assertIn("setSetting('conductor'", html)
        self.assertIn("Conductor (advisory)", html)


if __name__ == "__main__":
    unittest.main()
