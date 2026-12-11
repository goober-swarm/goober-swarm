"""A Goober's terminal is its process's controlling TTY, so TUIs get resizes (SIGWINCH) and Ctrl-C."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A

CHECK = "import os; open('/dev/tty').close(); print('CTTY-OK', os.get_terminal_size(0).columns)"


class TestSpawnTty(unittest.TestCase):
    def spawn(self, runner):
        mgr = A.AgentManager.__new__(A.AgentManager)
        st = A.AgentState(A.ROSTER[0])
        st.rows, st.cols = 30, 123

        async def go():
            p, mfd = await mgr._spawn(st, [sys.executable, "-c", CHECK], dict(os.environ), tempfile.gettempdir())
            await p.wait()
            await asyncio.sleep(0.1)
            out = b""
            while True:
                try: chunk = os.read(mfd, 4096)
                except (BlockingIOError, OSError): break
                if not chunk: break
                out += chunk
            os.close(mfd)
            return out.decode("utf-8", "replace")
        return runner(go())

    def test_controlling_tty_with_asyncio(self):
        out = self.spawn(asyncio.run)
        self.assertIn("CTTY-OK 123", out)
        self.assertNotIn("no controlling tty", out)

    def test_controlling_tty_with_uvloop(self):   # what uvicorn[standard] runs the orchestrator on
        try: import uvloop
        except ImportError: self.skipTest("uvloop not installed")
        out = self.spawn(uvloop.run)
        self.assertIn("CTTY-OK 123", out)
        self.assertNotIn("no controlling tty", out)


if __name__ == "__main__":
    unittest.main()
