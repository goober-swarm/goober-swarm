"""Repeated approval requests for the same command are not queued twice (issue #165).

A fresh VM queued 34 identical clone approvals because every retry asked again. The
orchestrator must answer ALREADY_WAITING while the first request is still pending.
"""
import unittest

from harness import Harness


class PendingApprovalDedupeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.h = Harness()
        self.h.swarm.settings["run_mode"] = "ask"

    async def test_duplicate_run_request_waits_once(self):
        tid = self.h.task()
        self.assertIsNone(await self.h.swarm._request_run(tid, "BLOOP", "make deploy", ""))
        self.assertEqual(len(self.h.swarm.pending_runs), 1)
        self.assertEqual(await self.h.swarm._request_run(tid, "BLOOP", "make deploy", ""), "ALREADY_WAITING")
        self.assertEqual(len(self.h.swarm.pending_runs), 1)

    async def test_duplicate_clone_request_waits_once(self):
        tid = self.h.task()
        url = "https://github.com/someone/somerepo.git"
        self.assertIsNone(await self.h.swarm._request_clone(tid, "BLOOP", url, "", ""))
        self.assertEqual(len(self.h.swarm.pending_runs), 1)
        self.assertEqual(await self.h.swarm._request_clone(tid, "BLOOP", url, "", ""), "ALREADY_WAITING")
        self.assertEqual(len(self.h.swarm.pending_runs), 1)


if __name__ == "__main__":
    unittest.main()
