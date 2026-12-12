"""The VM gets the orchestrator's source tree read-only (vm.sh's 9p share and the guest's fstab line).

The service runs as aiuser and so do the Goobers' CLIs: with a writable share a Goober could change the running,
hot-reloaded orchestrator (and its gate). A stray test file written there during a task showed it could.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class OrchestratorMountReadOnly(unittest.TestCase):
    def test_vm_sh_shares_the_tree_readonly(self):
        text = (ROOT / "vm.sh").read_text()
        shares = re.findall(r"-virtfs\s+(\S+)", text)
        self.assertTrue(shares, "vm.sh starts no 9p share")
        for share in shares:
            self.assertIn("readonly=on", share.split(","), share)

    def test_guest_mounts_it_ro(self):
        text = (ROOT / "scripts" / "provision.sh").read_text()
        lines = [l for l in text.splitlines() if "/mnt/orchestrator 9p" in l and "fstab" in l]
        self.assertTrue(lines, "provision.sh adds no fstab line for /mnt/orchestrator")
        for line in lines:
            opts = re.search(r"9p\s+(\S+)", line).group(1).split(",")
            self.assertIn("ro", opts)
            self.assertNotIn("rw", opts)


if __name__ == "__main__":
    unittest.main()
