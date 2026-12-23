"""#154: every Goober in a reroute chain failed. Codex's and Grok's "used up" messages read as plain errors (so they
were retried on every task), and OpenCode's own "Unexpected server error" on a stored session was never cleared."""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A   # noqa: E402

CODEX = ("ERROR: You\u2019ve hit your usage limit. Upgrade to Plus to continue using Codex "
         "(https://chatgpt.com/explore/plus), or try again at Jan 2nd, 2027 12:34 PM.")
GROK = ("personal-team-blocked:spending-limit: You have run out of credits or need a Grok subscription. "
        "Add credits at https://grok.com/?_s=usage or upgrade at https://grok.com/supergrok")
OC = '{"name": "UnknownError", "data": {"message": "Unexpected server error. Check server logs for details.", "ref": "err_81d2579e"}}'


class UsedUpIsACooldown(unittest.TestCase):
    def test_codex_and_grok_are_rate_not_error(self):
        self.assertEqual(A.classify(1, CODEX), "RATE")
        self.assertEqual(A.classify(1, GROK), "RATE")
        self.assertEqual(A.classify(1, OC), "SERVER_ERROR")

    def test_absolute_reset_time(self):
        import datetime
        now = datetime.datetime(2026, 12, 18, 7, 23).timestamp()
        want = datetime.datetime(2027, 1, 2, 12, 34).timestamp() - now
        self.assertEqual(A._reset_at_secs(CODEX, now), int(want))
        self.assertEqual(A._reset_at_secs("try again at Jan 2nd, 2027 12:34 AM", now),
                         int(datetime.datetime(2027, 1, 2, 0, 34).timestamp() - now))
        self.assertEqual(A._reset_at_secs("boom", now), 0)
        self.assertEqual(A.reset_secs("rate limit, try again in 3m"), 180)   # relative form still wins when given

    def _settled(self, out):
        mgr = A.AgentManager.__new__(A.AgentManager)
        mgr.on_settle = None
        mgr._record_usage = mgr.persist = mgr._save_cooldown = mock.Mock()
        a = A.AgentState(next(c for c in A.ROSTER if c.name == "GRONK"))
        mgr._settle(a, "GRONK", "RATE", out, 1)
        return a.cooldown_until - time.time()

    def test_no_credit_waits_hours_not_minutes(self):
        self.assertGreater(self._settled(GROK), 5 * 3600)
        self.assertLess(self._settled("429 too many requests"), 1000)


class OpenCodeServerError(unittest.IsolatedAsyncioTestCase):
    def _mgr(self, results):
        mgr = A.AgentManager.__new__(A.AgentManager)
        mgr.on_settle, mgr.ws_dir = None, "/tmp"
        mgr._record_usage = mgr.persist = mgr._save_cooldown = mock.Mock()
        mgr._oc_seen, mgr._oc_reason, mgr.agents = None, {}, {}
        calls = []

        async def turn(a, prompt, timeout, cwd, images=()):
            calls.append(a.conversation_id)
            return results.pop(0)
        mgr._opencode_turn = turn
        mgr._save_conversation = lambda a, cid: setattr(a, "conversation_id", cid)
        a = A.AgentState(next(c for c in A.ROSTER if c.oc_session))
        a.note = lambda *x, **k: None
        return mgr, a, calls

    async def test_stored_session_is_dropped_and_turn_retried(self):
        mgr, a, calls = self._mgr([("SERVER_ERROR", OC), ("OK", "done")])
        a.conversation_id = "ses_old"
        verdict, out = await mgr._run_locked(a, a.config.name, "hi", 10, None, False, ())
        self.assertEqual((verdict, out), ("OK", "done"))
        self.assertEqual(calls, ["ses_old", ""])

    async def test_no_session_no_retry_and_says_where_to_look(self):
        mgr, a, calls = self._mgr([("SERVER_ERROR", OC)])
        a.conversation_id = ""
        verdict, out = await mgr._run_locked(a, a.config.name, "hi", 10, None, False, ())
        self.assertEqual(verdict, "SERVER_ERROR")
        self.assertEqual(len(calls), 1)
        self.assertIn("~/.local/share/opencode/log", out)

    async def test_a_shared_server_error_does_not_retry_or_pick_another_opencode_goober(self):
        # #139: another OpenCode Goober failing with the same error within a minute is one server fault. The turn
        # is not retried on a fresh session, and every OpenCode Goober is cooled down so the reroute goes elsewhere.
        mgr, a, calls = self._mgr([("SERVER_ERROR", OC), ("OK", "done")])
        mgr._oc_server_out("SOMENAME", OC)          # another Goober hit the same server first
        a.conversation_id = "ses_old"
        a2 = next(A.AgentState(c) for c in A.ROSTER if c.oc_session and c.name != a.config.name)
        mgr.agents = {a.config.name: a, a2.config.name: a2}
        verdict, out = await mgr._run_locked(a, a.config.name, "hi", 10, None, False, ())
        self.assertEqual(verdict, "SERVER_ERROR")
        self.assertEqual(len(calls), 1)             # no retry on a fresh session: the server, not the session, is broken
        self.assertIn("OpenCode's own server failed", out)
        self.assertFalse(a.is_available())
        self.assertFalse(a2.is_available())         # the reroute must not hand the turn to another OpenCode Goober
        self.assertTrue(mgr._oc_reason[a.config.name].startswith("OpenCode server error"))


if __name__ == "__main__":
    unittest.main()
