"""Message and help-request retries must be idempotent while legacy messages still work."""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import link  # noqa: E402


class TestVerseMessageIdempotency(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "verse.json"
        self.patch_state = patch.object(link, "STATE", self.state)
        self.patch_state.start()
        self.addCleanup(self.patch_state.stop)
        self.addCleanup(self.tmp.cleanup)
        self.verse = link.Verse()
        self.friend = "a" * 64
        self.verse.s["friends"][self.friend] = {"name": "Friend", "color": "#123456"}
        self.room = "b" * 10
        self.verse._new_room(self.room, self.friend, "Test topic")

    def test_repeated_say_with_same_id_is_stored_once(self):
        body = {"t": "say", "id": "c" * 16, "room": self.room, "who": "🧑 Friend", "text": "Hello"}

        async def deliver_twice():
            first = self.verse._on_say(self.friend, body)
            second = self.verse._on_say(self.friend, body)
            await asyncio.sleep(0)
            return first, second

        first, second = asyncio.run(deliver_twice())
        self.assertEqual(first, {"t": "ok"})
        self.assertEqual(second, {"t": "ok"})
        self.assertEqual(len(self.verse.s["rooms"][self.room]["msgs"]), 1)

    def test_legacy_say_without_id_is_still_accepted(self):
        body = {"t": "say", "room": self.room, "who": "🧑 Friend", "text": "Older peer"}

        async def deliver():
            return self.verse._on_say(self.friend, body)

        self.assertEqual(asyncio.run(deliver()), {"t": "ok"})
        self.assertEqual(len(self.verse.s["rooms"][self.room]["msgs"]), 1)

    def test_repeated_help_request_from_same_friend_is_idempotent(self):
        body = {"t": "help", "req": "d" * 10, "brief": "Please help", "files": {}}
        first = self.verse._on_help(self.friend, body)
        second = self.verse._on_help(self.friend, body)
        self.assertEqual(first, {"t": "ok"})
        self.assertEqual(second, {"t": "ok", "note": "already received"})
        self.assertEqual(len(self.verse.s["help"]), 1)

    def test_help_request_id_cannot_be_replayed_by_another_friend(self):
        other = "e" * 64
        self.verse.s["friends"][other] = {"name": "Other", "color": "#654321"}
        body = {"t": "help", "req": "f" * 10, "brief": "Please help", "files": {}}
        self.assertEqual(self.verse._on_help(self.friend, body), {"t": "ok"})
        self.assertEqual(self.verse._on_help(other, body), {"t": "refused", "why": "bad request"})
        self.assertEqual(len(self.verse.s["help"]), 1)

    def test_help_task_instructs_goober_done_tool(self):
        source = (Path(__file__).resolve().parents[1] / "link.py").read_text()
        self.assertIn("goober_done tool", source)
        self.assertNotIn("@DONE", source)


if __name__ == "__main__":
    unittest.main()
