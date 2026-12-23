"""#302: OpenCode retries a used-up quota quietly, so the turn only goes silent. The orchestrator reads OpenCode's log
and ends such a turn as RATE (a cooldown), not TIMEOUT (a handoff that burns the next Goober's quota too)."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A   # noqa: E402
from tests.test_oc_session_reset import Fake   # noqa: E402

QUOTA = 'level=ERROR service=llm providerID=openrouter modelID=some-free-model error="Rate limit exceeded: free-models-per-day"'


class LogScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.log = self.d / "2026-12-23T170000.log"

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_quota_line_after_the_snapshot_is_found_for_its_model(self):
        self.log.write_text("level=INFO service=llm modelID=some-free-model msg=start\n")
        snap = A.oc_log_snapshot(self.d)
        with self.log.open("a") as f: f.write(QUOTA + "\n")
        why = A.oc_log_rate(snap, ["ses_1", "some-free-model"], self.d)
        self.assertIn("Rate limit exceeded", why)
        self.assertEqual(A.classify(1, A.AgentManager._quota_out(why)), "RATE")

    def test_an_old_quota_line_from_before_the_turn_is_ignored(self):
        self.log.write_text(QUOTA + "\n")
        snap = A.oc_log_snapshot(self.d)
        with self.log.open("a") as f: f.write("level=INFO service=llm modelID=some-free-model msg=ok\n")
        self.assertEqual(A.oc_log_rate(snap, ["some-free-model"], self.d), "")

    def test_another_models_quota_is_not_this_turns(self):
        snap = A.oc_log_snapshot(self.d)
        self.log.write_text(QUOTA.replace("some-free-model", "other-model") + "\n")
        self.assertEqual(A.oc_log_rate(snap, ["ses_1", "some-free-model"], self.d), "")

    def test_a_quota_error_on_the_session_title_job_is_not_the_turns(self):
        snap = A.oc_log_snapshot(self.d)
        self.log.write_text('level=ERROR message="stream error" providerID=opencode modelID=some-free-model '
                            'session.id=ses_1 small=true agent=title error.error="Free usage limit reached"\n')
        self.assertEqual(A.oc_log_rate(snap, ["ses_1", "some-free-model"], self.d), "")

    def test_a_new_log_file_counts_from_its_start(self):
        snap = A.oc_log_snapshot(self.d)
        (self.d / "2026-12-23T171000.log").write_text(QUOTA + "\n")
        self.assertIn("free-models-per-day", A.oc_log_rate(snap, ["some-free-model"], self.d))


class SilentTurn(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.logs = root / "logs"; self.logs.mkdir()
        oc = root / "opencode"
        # a silent turn: nothing on stdout, a quota error in its own log, then it keeps retrying
        oc.write_text(f"#!/bin/sh\nsleep 0.2\necho '{QUOTA}' >> {self.logs}/run.log\nsleep 5\n")
        oc.chmod(0o755)
        self.patches = [mock.patch.dict(os.environ, {"PATH": f"{root}:{os.environ['PATH']}"}),
                        mock.patch.object(A, "OC_LOG_DIR", self.logs),
                        mock.patch.object(A, "OC_QUOTA_POLL", 0.3)]
        for p in self.patches: p.start()

    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        self.tmp.cleanup()

    def run_turn(self, idle):
        cfg = next(c for c in A.ROSTER if c.oc_session)
        a, fake = A.AgentState(cfg), Fake()
        fake._quota_out = A.AgentManager._quota_out
        a.conversation_id = "ses_1"

        async def turn():
            r = await A.AgentManager._opencode_turn(fake, a, "hi", idle, self.tmp.name)
            await asyncio.sleep(0.2)
            return r
        return a, asyncio.run(turn())

    def test_a_silent_turn_with_a_quota_error_in_the_log_ends_early_as_rate(self):
        a, (verdict, out) = self.run_turn(idle=30)   # well before the idle timeout
        self.assertEqual(verdict, "RATE")
        self.assertIn("free-models-per-day", out)
        self.assertEqual(a.conversation_id, "ses_1")   # a quota is not a grown session: keep it

    def test_a_timeout_with_a_quota_error_in_the_log_is_rate(self):
        with mock.patch.object(A, "OC_QUOTA_POLL", 60):   # the watcher doesn't look in time: the timeout path does
            _, (verdict, _) = self.run_turn(idle=0.6)
        self.assertEqual(verdict, "RATE")

    def test_a_silent_turn_without_one_is_still_a_timeout(self):
        oc = Path(self.tmp.name) / "opencode"
        oc.write_text("#!/bin/sh\nsleep 5\n")
        _, (verdict, _) = self.run_turn(idle=0.6)
        self.assertEqual(verdict, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
