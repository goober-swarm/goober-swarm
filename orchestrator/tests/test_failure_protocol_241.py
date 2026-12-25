"""#241: the protocol reports repeated gate, edit-format and tool errors; intended refusals do not count."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import failure_issues as F
from harness import Harness, P


class FakeGitHub:
    def __init__(self):
        self.calls = []

    def api(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET": return True, []
        if path.endswith("/issues"): return True, {"html_url": "https://github.com/o/r/issues/1"}
        return True, {}


class RecordingReporter:
    """Records the canonical reporter methods the protocol calls; never files anything."""
    def __init__(self):
        self.calls = []

    def gate(self, name, model="", reason=""):
        self.calls.append(("gate", name, model, reason))
        return None

    def edit_format(self, name, model="", reason=""):
        self.calls.append(("edit_format", name, model, reason))
        return None

    def tool_error(self, name, model="", reason=""):
        self.calls.append(("tool_error", name, model, reason))
        return None


class ProtocolFailureReporterTests(unittest.IsolatedAsyncioTestCase):
    async def test_edit_format_error_reports_goober_and_model(self):
        async with Harness() as h:
            h.agents.agents["BLOOP"].config.model = "m-edit"
            h.swarm.reporter = RecordingReporter()
            tid = h.task()
            task = h.swarm.tasks[tid]
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", task["goal"], ""), task, True, False, "")
            for _ in range(5):
                await h.swarm._do_edit(ctx, "a.py", None)   # missing hunks -> [EDIT ERROR]
            self.assertEqual([c[0] for c in h.swarm.reporter.calls], ["edit_format"] * 5)
            self.assertTrue(all(c[1] == "BLOOP" and c[2] == "m-edit" for c in h.swarm.reporter.calls))

    async def test_refusals_are_not_failures(self):
        async with Harness(names=("BLOOP", "SPLAT")) as h:
            h.swarm.reporter = RecordingReporter()
            tid = h.task()
            task = h.swarm.tasks[tid]
            # OWNED: an open part owns the file
            task["subtasks"].append({"id": "s1", "from": "BLOOP", "to": "SPLAT", "msg": "x", "status": "running",
                                     "result": "", "created_at": 0, "owns": ["owned.py"]})
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", task["goal"], ""), task, True, False, "")
            await h.swarm._do_write(ctx, "owned.py", "x = 1")
            self.assertTrue(ctx.fb[-1].startswith("[OWNED]"))
            await h.swarm._do_edit(ctx, "owned.py", "<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE")
            self.assertTrue(ctx.fb[-1].startswith("[OWNED]"))
            await h.swarm._do_edit(ctx, "owned.py", None)   # refusal wins even with missing hunks
            self.assertTrue(ctx.fb[-1].startswith("[OWNED]"))
            # DELEGATE: the lead has used its own write budget
            task["lead_writes"] = ["f1", "f2", "f3", "f4"]
            await h.swarm._do_write(ctx, "new.py", "x = 1")
            self.assertTrue(ctx.fb[-1].startswith("[DELEGATE]"))
            await h.swarm._do_edit(ctx, "new.py", "<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE")
            self.assertTrue(ctx.fb[-1].startswith("[DELEGATE]"))
            await h.swarm._do_edit(ctx, "new.py", None)
            self.assertTrue(ctx.fb[-1].startswith("[DELEGATE]"))
            # a denied approval is a working refusal, not a tool error
            with mock.patch.object(h.swarm, "_request_run",
                                   mock.AsyncMock(return_value="[RUN DENIED] The user did not allow `rm x`.")):
                await h.swarm._do_cmd(ctx, "RUN", "rm x")
            self.assertEqual(h.swarm.reporter.calls, [])

    async def test_tool_errors_report_goober_and_model(self):
        async with Harness() as h:
            h.agents.agents["BLOOP"].config.model = "m-tool"
            h.swarm.reporter = RecordingReporter()
            tid = h.task()
            task = h.swarm.tasks[tid]
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", task["goal"], ""), task, True, False, "")
            for _ in range(5):
                await h.swarm._do_cmd(ctx, "SEARCH", "")   # [SEARCH ERROR]
            await h.swarm._do_cmd(ctx, "SERVE", "not a port")
            self.assertEqual([c[0] for c in h.swarm.reporter.calls], ["tool_error"] * 6)
            self.assertTrue(all(c[1] == "BLOOP" and c[2] == "m-tool" for c in h.swarm.reporter.calls))
            # [FS ERROR] from a write is also a tool error
            with mock.patch.object(h.ws, "write_file", side_effect=OSError("disk full")):
                await h.swarm._do_write(ctx, "x.py", "x = 1")
            self.assertEqual(h.swarm.reporter.calls[-1][0], "tool_error")

    async def test_read_errors_report_tool_error(self):
        async with Harness() as h:
            h.agents.agents["BLOOP"].config.model = "m-read"
            h.swarm.reporter = RecordingReporter()
            tid = h.task()
            task = h.swarm.tasks[tid]
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", task["goal"], ""), task, True, False, "")
            for _ in range(F.THRESHOLD):
                await h.swarm._do_cmd(ctx, "READ", "missing/file.py")
            self.assertEqual([c[0] for c in h.swarm.reporter.calls], ["tool_error"] * F.THRESHOLD)
            self.assertTrue(all(c[1] == "BLOOP" and c[2] == "m-read" for c in h.swarm.reporter.calls))
            self.assertIn("[FS ERROR]", ctx.fb[-1])
            # A file whose contents mention [FS ERROR] is not itself a tool error (we check read_file's return,
            # not a substring of the wrapped "FILE …" result)
            (Path(h.ws.active_repo) / "note.txt").write_text("a quoted [FS ERROR] log line\n")
            await h.swarm._do_cmd(ctx, "READ", "note.txt")
            self.assertEqual(len(h.swarm.reporter.calls), F.THRESHOLD)

    async def test_gate_failure_reports_lead_and_model(self):
        async with Harness() as h:
            h.agents.agents["BLOOP"].config.model = "m-gate"
            h.swarm.reporter = RecordingReporter()
            h.swarm.settings["run_mode"] = "all"
            tid = h.task()
            task = h.swarm.tasks[tid]
            task["files"] = ["a.py"]
            with mock.patch.object(P.verify, "checks_for", return_value=[("tests", "false")]), \
                    mock.patch.object(h.swarm, "_run", mock.AsyncMock(return_value="boom")):
                hold, _ = await h.swarm._verify_gate(task, tid)
            self.assertTrue(hold.startswith("[VERIFY FAILED]"))
            self.assertEqual([c[0] for c in h.swarm.reporter.calls], ["gate"])
            self.assertEqual(h.swarm.reporter.calls[0][1], "BLOOP")
            self.assertEqual(h.swarm.reporter.calls[0][2], "m-gate")

    async def test_repeated_edit_errors_reach_threshold_and_file_one_issue(self):
        async with Harness() as h:
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            gh = FakeGitHub()
            h.swarm.reporter = F.FailureReporter(gh=gh, repo="o/r", path=Path(tmp.name) / "f.json")
            h.agents.agents["BLOOP"].config.model = "m-edit"
            tid = h.task()
            task = h.swarm.tasks[tid]
            ctx = P.TurnCtx(P.Msg(tid, "USER", "BLOOP", task["goal"], ""), task, True, False, "")
            for _ in range(F.THRESHOLD):
                await h.swarm._do_edit(ctx, "private/file.py", None)
            for _ in range(50):
                await asyncio.sleep(0.01)
                if any(c[0] == "POST" and c[1].endswith("/issues") for c in gh.calls): break
            posts = [c for c in gh.calls if c[0] == "POST" and c[1].endswith("/issues")]
            self.assertEqual(len(posts), 1)
            self.assertIn("BLOOP", posts[0][2]["title"])
            self.assertIn("m-edit", posts[0][2]["title"])
            self.assertIn(f"{F.THRESHOLD} times", posts[0][2]["body"])


if __name__ == "__main__":
    unittest.main()
