"""A Goober's turn times out when it goes quiet, not when it is merely long (free models are slow but working)."""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A


def state():
    return A.AgentState(A.ROSTER[0])


class TestWhileActive(unittest.TestCase):
    def test_busy_turn_outlives_the_idle_timeout(self):
        a = state()

        async def chatty():
            for _ in range(8):          # 0.8 s in all, output every 0.1 s
                await asyncio.sleep(0.1)
                a.push_bytes(b".")
            return "done"
        self.assertEqual(asyncio.run(A.AgentManager._while_active(a, chatty(), idle=0.3, hard=5)), "done")

    def test_quiet_turn_times_out(self):
        a = state()

        async def silent():
            await asyncio.sleep(5)
        with self.assertRaises(asyncio.TimeoutError):
            asyncio.run(A.AgentManager._while_active(a, silent(), idle=0.3, hard=5))

    def test_hard_limit_stops_an_endless_talker(self):
        a = state()
        cancelled = []

        async def endless():
            try:
                while True:
                    await asyncio.sleep(0.05)
                    a.push_bytes(b".")
            except asyncio.CancelledError:
                cancelled.append(True)
                raise
        with self.assertRaises(asyncio.TimeoutError):
            asyncio.run(A.AgentManager._while_active(a, endless(), idle=0.3, hard=0.6))
        self.assertEqual(cancelled, [True])   # the turn itself is stopped, not left running


if __name__ == "__main__":
    unittest.main()
