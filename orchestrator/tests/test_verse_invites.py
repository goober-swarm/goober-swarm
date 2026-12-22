"""Plaza invitations accept the same legacy and CORVAX links as direct joining."""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import link  # noqa: E402


class TestPlazaInviteCompatibility(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "verse.json"
        self.patch_state = patch.object(link, "STATE", self.state)
        self.patch_state.start()
        self.addCleanup(self.patch_state.stop)
        self.addCleanup(self.tmp.cleanup)
        self.verse = link.Verse()
        self.sender = "a" * 64
        self.address = ("ybndrfg8ejkmcpqxot1uwisza345h769" * 2)[:52]
        self.secret = "secret-123456"
        self.legacy = f"{link.SITE}#endpoint{'a' * 20}.{self.secret}"
        self.corvax = f"{link.SITE}#cx.{self.address}.{self.secret}"

    def _deliver(self, invite):
        return asyncio.run(self.verse._on_msg(self.sender, {
            "t": "knock",
            "plaza_invite": invite,
            "name": "Inviting swarm",
            "color": "#123456",
        }))

    def test_plaza_accepts_legacy_endpoint_invite(self):
        reply = self._deliver(self.legacy)
        self.assertEqual(reply, {"t": "ok"})
        self.assertEqual(self.verse.s["pinv"][self.sender]["link"], self.legacy)

    def test_plaza_accepts_corvax_post_address_invite(self):
        reply = self._deliver(self.corvax)
        self.assertEqual(reply, {"t": "ok"})
        self.assertEqual(self.verse.s["pinv"][self.sender]["link"], self.corvax)

    def test_plaza_rejects_malformed_invite(self):
        reply = self._deliver(f"{link.SITE}#cx.not-an-address.{self.secret}")
        self.assertEqual(reply, {"t": "refused", "why": "bad invite"})
        self.assertNotIn(self.sender, self.verse.s["pinv"])


if __name__ == "__main__":
    unittest.main()
