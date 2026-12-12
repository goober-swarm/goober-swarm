"""goober-task.service runs `python3 -I /usr/local/lib/goober/task_runner.py`. -I keeps the script's folder off
sys.path, so the runner must find its sibling modules itself. Copy the files provision.sh installs into a temporary
folder and start the runner there the same way (with --help, so nothing is served)."""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORCH = ROOT / "orchestrator"


class TaskRunnerIsolatedStart(unittest.TestCase):
    def test_runner_starts_under_python_dash_I(self):
        prov = (ROOT / "scripts" / "provision.sh").read_text()
        files = re.search(r"for f in (task_runner\.py[^;]*);", prov).group(1).split()
        self.assertIn("task_transfer.py", files)
        with tempfile.TemporaryDirectory() as d:
            for f in files + ["egress.py"]:
                shutil.copy(ORCH / f, Path(d) / f)
            p = subprocess.run([sys.executable, "-I", str(Path(d) / "task_runner.py"), "--help"],
                               cwd=tempfile.gettempdir(), capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        self.assertIn("--socket", p.stdout)


if __name__ == "__main__":
    unittest.main()


class TaskRunnerUnitLetsBwrapMountProc(unittest.TestCase):
    def test_no_proc_overmounts_in_goober_task_unit(self):
        """bwrap mounts a fresh /proc per sandbox; systemd's ProtectKernelTunables/Logs overmount /proc and make the
        kernel refuse it, so every sandboxed @RUN failed on a fresh VM."""
        prov = (ROOT / "scripts" / "provision.sh").read_text()
        unit = prov.split("goober-task.service >/dev/null", 1)[1].split("INNER_EOF", 1)[0]
        self.assertIn("User=goober-task", unit)
        for line in unit.splitlines():
            self.assertNotIn(line.strip(), ("ProtectKernelTunables=yes", "ProtectKernelLogs=yes", "ProtectProc=invisible"))
        self.assertIn("CapabilityBoundingSet=", unit)
