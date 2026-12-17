"""#118: the task ledger. Every part reads it; @NOTE (and goober_note) add to it; part reports land in it; one
running progress note; a new lead is pointed at it."""
import unittest

from harness import Harness, P
import goober_tools as G  # noqa: E402

O = P.SwarmOrchestrator


class LedgerTests(unittest.TestCase):
    def test_note_and_text(self):
        t = {}
        self.assertIn("NOTE OK", O.note(t, "A", "interface", "parse() returns a dict"))
        O.note(t, "A", "progress", "step 1 done")
        O.note(t, "B", "progress", "step 2 done")
        O.note(t, "B", "weird", "kept as a finding")
        self.assertEqual([e["kind"] for e in t["ledger"]], ["interface", "progress", "finding"])
        txt = O.ledger_text(t)
        self.assertIn("Progress (by B): step 2 done", txt)
        self.assertIn("[interface] A: parse() returns a dict", txt)
        self.assertEqual(O.ledger_text({}), "")
        self.assertIn("NOTE ERROR", O.note(t, "A", "finding", "  "))

    def test_caps(self):
        t = {}
        for i in range(P.LEDGER_MAX + 10): O.note(t, "A", "finding", f"n{i} " + "x" * 300)
        self.assertEqual(len(t["ledger"]), P.LEDGER_MAX)
        self.assertLess(len(O.ledger_text(t)), P.LEDGER_CHARS + 400)
        self.assertIn(f"n{P.LEDGER_MAX + 9}", O.ledger_text(t))   # newest kept

    def test_tool_mapping(self):
        self.assertEqual(G.to_command("note", {"kind": "decision", "text": "use json"}), ("cmd", "NOTE", "decision|use json"))


class LedgerInTheLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_parts_see_notes_and_reports(self):
        async with Harness(scripts={"BLOOP": ["@NOTE:interface|load() returns rows\n@SPLIT:build x|x.py\n@WAIT"],
                                    "SPLAT": ["@DONE:built x.py"]}) as h:
            tid = h.task()
            t = h.swarm.tasks[tid]
            await h.handle(tid, "BLOOP", "do it")
            self.assertFalse(h.queued("BLOOP"))           # a note alone doesn't cost an extra turn
            (m,) = h.queued("SPLAT")
            await h.handle(m)
            self.assertIn("load() returns rows", h.agents.calls[-1][1])   # the helper's prompt had the ledger
            self.assertEqual(t["ledger"][-1]["kind"], "result")
            self.assertIn("s1: built x.py", t["ledger"][-1]["text"])

    async def test_new_lead_is_pointed_at_the_ledger(self):
        async with Harness(scripts={"BLOOP": [("TIMEOUT", "")]}) as h:
            tid = h.task()
            await h.handle(tid, "BLOOP", "go")
            (m,) = h.queued("SPLAT")
            self.assertIn("TASK LEDGER", m.body)


if __name__ == "__main__":
    unittest.main()
