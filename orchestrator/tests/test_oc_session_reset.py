"""A free OpenCode Goober that stalls on its saved session starts a fresh one next turn (long sessions hang them)."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A   # noqa: E402


class Fake:
    """Just enough of AgentManager for _opencode_turn."""
    _while_active = staticmethod(A.AgentManager._while_active)
    _kill = staticmethod(A.AgentManager._kill)

    def __init__(self):
        self.saved = []

    def _show_prompt(self, a, p): pass
    def model_for(self, a): return "opencode/some-free-model"
    def _image_args(self, a, images): return []
    def _load_env(self, *a, **k): return dict(os.environ)

    def _save_conversation(self, a, cid):
        a.conversation_id = cid
        self.saved.append(cid)


class TestOcSessionReset(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        bin_ = Path(self.tmp.name)
        oc = bin_ / "opencode"
        oc.write_text("#!/bin/sh\nsleep 5\n")   # says nothing: the stall seen on grown sessions
        oc.chmod(0o755)
        self.env = mock.patch.dict(os.environ, {"PATH": f"{bin_}:{os.environ['PATH']}"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def oc_agent(self):
        cfg = next(c for c in A.ROSTER if c.oc_session)
        a = A.AgentState(cfg)
        a.conversation_id = "ses_grown"
        return a

    def test_timeout_drops_the_saved_session(self):
        a, fake = self.oc_agent(), Fake()

        async def turn():
            r = await A.AgentManager._opencode_turn(fake, a, "hi", 0.3, self.tmp.name)
            await asyncio.sleep(0.2)   # let the killed process be reaped before the loop closes
            return r
        verdict, _ = asyncio.run(turn())
        self.assertEqual(verdict, "TIMEOUT")
        self.assertEqual(a.conversation_id, "")
        self.assertEqual(fake.saved, [""])

    def test_opencode_sessions_are_capped_short(self):
        self.assertLessEqual(A.OC_MAX_TURNS, 16)
        self.assertTrue(all(c.max_turns <= A.OC_MAX_TURNS for c in A.ROSTER if c.oc_session))


if __name__ == "__main__":
    unittest.main()
