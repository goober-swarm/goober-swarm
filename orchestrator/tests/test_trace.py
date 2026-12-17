"""Plan step 18: spans per turn, tool call and handoff, as JSONL; OTLP/HTTP JSON export when configured."""
import json
import tempfile
import unittest
from pathlib import Path

from harness import Harness
import spans as T  # noqa: E402


class TracerTests(unittest.TestCase):
    def test_spans_and_summary(self):
        with tempfile.TemporaryDirectory() as d:
            tr = T.Tracer(Path(d))
            turn = tr.span("task-1", "turn", 100.0, 103.0, agent="A")
            tr.span("task-1", "tool", 103.0, 103.5, parent=turn, tool="READ", arg="x" * 2000)
            spans = tr.read("task-1")
            self.assertEqual([s["name"] for s in spans], ["turn", "tool"])
            self.assertEqual(spans[1]["parent_id"], turn)
            self.assertEqual(spans[0]["trace_id"], spans[1]["trace_id"])
            self.assertEqual(len(spans[1]["attrs"]["arg"]), T.MAX_ATTR)
            self.assertEqual(tr.summary("task-1"), {"turn": {"count": 1, "secs": 3.0}, "tool": {"count": 1, "secs": 0.5}})

    def test_otlp_export(self):
        sent = {}

        class Resp:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def opener(req, timeout=0):
            sent["url"], sent["body"], sent["auth"] = req.full_url, json.loads(req.data), req.get_header("Authorization")
            return Resp()
        spans = [{"trace_id": "a" * 32, "span_id": "b" * 16, "parent_id": "", "name": "turn", "start": 1.0, "end": 2.0,
                  "attrs": {"agent": "A", "tokens": 5}}]
        self.assertEqual(T.export(spans, "http://collector:4318", "Authorization=Bearer%20k", opener=opener), "")
        self.assertEqual(sent["url"], "http://collector:4318/v1/traces")
        self.assertEqual(sent["auth"], "Bearer k")
        span = sent["body"]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        self.assertEqual((span["name"], span["startTimeUnixNano"]), ("turn", "1000000000"))
        self.assertIn({"key": "tokens", "value": {"intValue": "5"}}, span["attributes"])
        self.assertEqual(T.export(spans, ""), "")          # not configured: nothing to do
        self.assertIn("http", T.export(spans, "ftp://x"))


class TraceInTheLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_turn_and_tool_spans(self):
        with tempfile.TemporaryDirectory() as d:
            async with Harness(scripts={"BLOOP": ["@READ:a.py\n@SEARCH:nothing_here"]}) as h:
                h.swarm.tracer = T.Tracer(Path(d))
                tid = h.task()
                await h.handle(tid, "BLOOP", "go")
                spans = h.swarm.tracer.read(tid)
                turn = next(s for s in spans if s["name"] == "turn")
                tools = [s for s in spans if s["name"] == "tool"]
                self.assertEqual([s["attrs"]["tool"] for s in tools], ["READ", "SEARCH"])
                self.assertTrue(all(s["parent_id"] == turn["span_id"] for s in tools))
                self.assertEqual(turn["attrs"]["verdict"], "OK")


if __name__ == "__main__":
    unittest.main()
