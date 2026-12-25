"""Static checks for the data disk that keeps the swarm's state across rebuilds (#171)."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


def read(rel):
    return (ROOT / rel).read_text()


def unit(provision, name):
    start = provision.index(f"sudo tee /etc/systemd/system/{name}.service")
    start = provision.index("\n", start) + 1
    return provision[start:provision.index("\nINNER_EOF", start)]


class TestPersistScript(unittest.TestCase):
    def setUp(self):
        self.script = read("scripts/goober-persist.sh")

    def test_keeps_the_state_folders(self):
        for folder in ("/home/aiuser home/aiuser aiuser:aiuser", "/var/lib/goober-link goober-link",
                       "/var/lib/goober-task goober-task"):
            self.assertIn(f"keep {folder}", self.script)
        self.assertIn('mount --bind "$dest" "$src"', self.script)

    def test_formats_only_a_blank_disk(self):
        self.assertIn('cmp -s -n 1048576 "$DEV" /dev/zero', self.script)
        fmt = self.script.index("mkfs.ext4")
        self.assertLess(self.script.index("cmp -s -n 1048576"), fmt)

    def test_copies_as_the_owner_not_root(self):
        # root following a symlink a Goober left in its home could write anywhere
        self.assertIn('runuser -u "${owner%%:*}" -- cp -a -u', self.script)
        self.assertNotRegex(self.script, r"(?m)^\s*cp -a")

    def test_no_data_disk_changes_nothing(self):
        self.assertRegex(self.script, r'if \[\[ ! -e "\$DEV" \]\]; then\n[^\n]*\n\s*exit 0')


class TestImage(unittest.TestCase):
    def setUp(self):
        self.provision = read("scripts/provision.sh")

    def test_installed_and_enabled(self):
        self.assertIn('source      = "${path.root}/../scripts/goober-persist.sh"', read("packer/ai-vm.pkr.hcl"))
        self.assertIn("install -o root -g root -m 0755 /tmp/goober-persist.sh /usr/local/sbin/goober-persist",
                      self.provision)
        self.assertIn("systemctl enable goober-persist.service", self.provision)
        self.assertIn("Type=oneshot", unit(self.provision, "goober-persist"))

    def test_state_services_require_it(self):
        for name in ("ai-orchestrator", "chrome-headless", "goober-link", "goober-task", "goober-egress"):
            lines = unit(self.provision, name).splitlines()
            for key in ("Requires", "After"):
                self.assertTrue(any(ln.startswith(f"{key}=goober-persist.service") for ln in lines), (name, key))
        # strict makes /run read-only: the runner must still be able to create its socket there
        task = unit(self.provision, "goober-task").splitlines()
        self.assertIn("ProtectSystem=strict", task)
        self.assertIn("ReadWritePaths=/run/goober-task", task)
        before = unit(self.provision, "goober-persist")
        self.assertIn("systemd-user-sessions.service", before)


class TestVmSh(unittest.TestCase):
    def setUp(self):
        self.vm = read("vm.sh")

    def func(self, name):
        start = self.vm.index(f"{name}() {{")
        return self.vm[start:self.vm.index("\n}\n", start)]

    def test_rebuild_keeps_the_data_disk(self):
        rebuild = self.func("cmd_rebuild")
        self.assertIn('rm -f "$STATE_IMG"', rebuild)
        self.assertNotIn("DATA_IMG\"\n", rebuild.split('rm -f "$STATE_IMG"')[1])
        self.assertNotRegex(rebuild, r'rm [^\n]*\$DATA_IMG')

    def test_old_vm_is_backed_up_before_anything_is_deleted(self):
        rebuild = self.func("cmd_rebuild")
        self.assertLess(rebuild.index("cmd_backup || exit 1"), rebuild.index("cmd_down"))
        self.assertLess(rebuild.index('make_data_disk "$LAST_BACKUP"'), rebuild.index('rm -f "$STATE_IMG"'))
        self.assertLess(rebuild.index("cmd_build"), rebuild.index('rm -f "$STATE_IMG"'))

    def test_data_disk_attached_with_its_serial(self):
        drive = self.func("data_drive")
        self.assertIn("virtio-blk-pci,drive=goober-data,serial=goober-data", drive)
        self.assertNotRegex(drive, r"-drive [^\n]*serial=")   # newer QEMU refuses serial= on -drive
        up = self.func("cmd_up")
        self.assertIn('"${data_args[@]}"', up)
        # the system disk boots first, whatever QEMU's device order (the BIOS once tried the data disk and stopped)
        self.assertIn("-device virtio-blk-pci,drive=system,bootindex=0", up)
        self.assertLess(up.index("drive=system,bootindex=0"), up.index('"${data_args[@]}"'))
        self.assertNotIn("bootindex=", self.func("data_drive"))

    def test_reset_state_wipes_both(self):
        self.assertIn('rm -f "$STATE_IMG" "$DATA_IMG"', self.func("cmd_reset_state"))

    def test_backup_is_private_and_consistent(self):
        backup = self.func("cmd_backup")
        self.assertIn("umask 077", backup)
        self.assertIn("s.backup(d)", self.vm)   # sqlite's online backup, not a copy of a live file
        self.assertIn("BatchMode=yes", self.func("vm_ssh"))


if __name__ == "__main__":
    unittest.main()
