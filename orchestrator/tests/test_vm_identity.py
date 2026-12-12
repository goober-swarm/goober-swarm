"""Static checks for the production VM identity (#36): key-only SSH, no passwords, no sudo for aiuser, the egress
proxy as its own user from a root-owned copy, and a rebuild that never stacks an old overlay on a new base."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


def read(rel):
    return (ROOT / rel).read_text()


class TestCloudInit(unittest.TestCase):
    def setUp(self):
        self.config = read("packer/cloud-init/user-data.tftpl")

    def test_no_password_anywhere(self):
        self.assertFalse((ROOT / "packer/cloud-init/user-data").exists(), "the old password user-data is back")
        for bad in ("plain_text_passwd", "chpasswd", "hashed_passwd", "ssh_pwauth: true", "PasswordAuthentication yes",
                    "KbdInteractiveAuthentication yes"):
            self.assertNotIn(bad, self.config)
        self.assertIsNone(re.search(r"^\s*passwd:", self.config, re.M))
        self.assertEqual(self.config.count("lock_passwd: true"), 2)
        self.assertNotIn("lock_passwd: false", self.config)

    def test_key_only_ssh(self):
        for good in ("ssh_pwauth: false", "disable_root: true", "PasswordAuthentication no",
                     "KbdInteractiveAuthentication no", "PermitRootLogin no", "${ssh_public_key}"):
            self.assertIn(good, self.config)

    def test_admin_exists_only_in_dev_builds(self):
        dev_block = re.search(r"%\{ if dev_admin ~\}(.*?)%\{ endif ~\}", self.config, re.S)
        self.assertIsNotNone(dev_block)
        outside = self.config.replace(dev_block.group(0), "")
        self.assertIn("name: goober-admin", dev_block.group(1))
        self.assertNotIn("goober-admin", outside)


class TestPackerTemplate(unittest.TestCase):
    def setUp(self):
        self.template = read("packer/ai-vm.pkr.hcl")

    def test_key_auth_and_no_password(self):
        self.assertNotIn("ssh_password", self.template)
        self.assertNotIn("sudo -S", self.template)
        self.assertIn("ssh_private_key_file = var.ssh_private_key_file", self.template)
        self.assertIn('can(regex("^ssh-ed25519 [A-Za-z0-9+/]{68}( .*)?$", trimspace(var.ssh_public_key)))', self.template)
        self.assertIn('templatefile("${path.root}/cloud-init/user-data.tftpl"', self.template)
        self.assertNotIn("cd_files", self.template)

    def test_dev_admin_is_off_by_default(self):
        block = self.template.split('variable "dev_admin"', 1)[1].split("}", 1)[0]
        self.assertIn("default     = false", block)

    def test_image_is_only_saved_after_finalize(self):
        self.assertIn('shutdown_command = "sudo /usr/local/sbin/goober-finalize-image"', self.template)
        self.assertIn("scripts/finalize-image.sh", self.template)
        self.assertIn("orchestrator/egress.py", self.template)


class TestOsLayer(unittest.TestCase):
    """The OS layer (packer/os.pkr.hcl) is a reused intermediate: same key-only identity, never the saved base image."""

    def setUp(self):
        self.template = read("packer/os.pkr.hcl")
        self.main = read("packer/ai-vm.pkr.hcl")

    def test_key_auth_and_no_password(self):
        self.assertNotIn("ssh_password", self.template)
        self.assertIn("ssh_private_key_file = var.ssh_private_key_file", self.template)
        self.assertIn('can(regex("^ssh-ed25519 [A-Za-z0-9+/]{68}( .*)?$", trimspace(var.ssh_public_key)))', self.template)
        self.assertIn('templatefile("${path.root}/cloud-init/user-data.tftpl"', self.template)
        block = self.template.split('variable "dev_admin"', 1)[1].split("}", 1)[0]
        self.assertIn("default     = false", block)

    def test_layers_share_one_cloud_init_instance(self):
        # Same instance-id: booting the OS layer again must not make cloud-init redo users and keys.
        ids = re.findall(r'"meta-data" = "(instance-id: [^"\\]+)', self.template + self.main)
        self.assertEqual(ids, ["instance-id: goober-ai-orchestrator"] * 2)

    def test_os_layer_writes_somewhere_else_and_runs_only_os_provisioning(self):
        self.assertIn('output_directory = "../images/os"', self.template)
        self.assertNotIn("images/base", self.template)
        self.assertIn('script = "../scripts/provision-os.sh"', self.template)
        self.assertNotIn("provision.sh", self.template.replace("provision-os.sh", ""))
        self.assertNotIn("goober-finalize-image", self.template)


class TestFinalize(unittest.TestCase):
    def setUp(self):
        self.script = read("scripts/finalize-image.sh")

    def test_removes_aiuser_sudo_and_stops_cloud_init(self):
        self.assertIn("set -euo pipefail", self.script)
        self.assertIn("rm -f /etc/sudoers.d/90-cloud-init-users", self.script)
        self.assertIn("gpasswd -d aiuser", self.script)
        self.assertIn("passwd -l aiuser", self.script)
        self.assertIn("touch /etc/cloud/cloud-init.disabled", self.script)
        self.assertIn("visudo -c", self.script)

    def test_powers_off_only_after_every_check(self):
        checks = [m.start() for m in re.finditer(r"\bfail\b \"", self.script)]
        self.assertGreaterEqual(len(checks), 10)
        poweroff = self.script.index("shutdown -P now")
        self.assertEqual(self.script.count("shutdown -P now"), 1)
        self.assertGreater(poweroff, max(checks))
        for check in ("aiuser still has a sudo rule", "a sudoers file still names aiuser", "has supplementary groups",
                      "SSH password login is on", "SSH root login is on", "the ubuntu user exists",
                      "egress.py is not root-owned", "goober-egress does not run as goober-egress"):
            self.assertIn(check, self.script)

    def test_admin_rule_is_separate_from_aiuser(self):
        self.assertIn('"goober-admin ALL=(ALL) NOPASSWD:ALL"', self.script)
        self.assertNotIn("aiuser ALL=", self.script)


class TestProvision(unittest.TestCase):
    def setUp(self):
        self.prov = read("scripts/provision.sh")
        self.egress_unit = self.prov.split("goober-egress.service >/dev/null", 1)[1].split("INNER_EOF", 1)[0]

    def test_egress_runs_as_its_own_user_from_the_image(self):
        self.assertIn("useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin goober-egress",
                      self.prov)
        self.assertIn("install -o root -g root -m 0644 /tmp/egress.py /usr/local/lib/goober/egress.py", self.prov)
        self.assertIn("User=goober-egress", self.egress_unit)
        self.assertNotIn("User=aiuser", self.egress_unit)
        self.assertNotIn("/mnt/orchestrator", self.egress_unit)
        self.assertIn("ExecStart=/usr/bin/python3 -I /usr/local/lib/goober/egress.py", self.egress_unit)

    def test_egress_unit_is_hardened(self):
        for line in ("NoNewPrivileges=yes", "CapabilityBoundingSet=", "ProtectSystem=strict", "ProtectHome=yes",
                     "PrivateTmp=yes", "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX", "SystemCallFilter=@system-service"):
            self.assertIn(line, self.egress_unit)

    def test_source_mount_is_aiuser_only(self):
        self.assertIn("sudo chown root:aiuser /mnt && sudo chmod 0750 /mnt", self.prov)

    def test_finalizer_is_installed_root_only(self):
        self.assertIn("sudo install -o root -g root -m 0700 /tmp/goober-finalize-image /usr/local/sbin/goober-finalize-image",
                      self.prov)


class TestVmScript(unittest.TestCase):
    def setUp(self):
        self.vm = read("vm.sh")

    def test_key_lives_outside_the_repo(self):
        self.assertIn('KEY_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/goober"', self.vm)
        self.assertIn("ssh-keygen -q -t ed25519 -N ''", self.vm)
        self.assertIn("umask 077", self.vm)
        self.assertIn('PKR_VAR_ssh_private_key_file="$SSH_KEY"', self.vm)
        self.assertNotIn("aiuser@127.0.0.1\"\n", self.vm.replace('"$user@127.0.0.1"', ""))
        for bad in ("sshpass", "SSH_ASKPASS", "ssh_password", "aiuser:aiuser"):
            self.assertNotIn(bad, self.vm)

    def test_rebuild_never_rebases_an_old_overlay(self):
        rebuild = self.vm.split("cmd_rebuild() {", 1)[1].split("\n}\n", 1)[0]
        self.assertNotIn("rebase", rebuild)
        self.assertIn('rm -f "$STATE_IMG"', rebuild)
        self.assertIn("GOOBER_YES", rebuild)
        self.assertLess(rebuild.index("cmd_build"), rebuild.index('rm -f "$STATE_IMG"'))

    def test_build_reuses_the_os_layer_only_while_its_inputs_match(self):
        build = self.vm.split("cmd_build() {", 1)[1].split("\n}\n", 1)[0]
        hashfn = self.vm.split("os_layer_hash() {", 1)[1].split("\n}\n", 1)[0]
        for f in ("packer/os.pkr.hcl", "scripts/provision-os.sh", "packer/cloud-init/user-data.tftpl", "$SSH_KEY.pub"):
            self.assertIn(f, hashfn)
        self.assertIn("dev_admin=$PKR_VAR_dev_admin", hashfn)
        self.assertIn("GOOBER_REBUILD_OS", build)
        self.assertIn("GOOBER_OS_MAX_AGE_DAYS", build)
        # The stamp is cleared before an OS build and written only after it succeeds, and the OS layer comes first.
        self.assertLess(build.index('rm -f "$OS_STAMP"'), build.index("build_progress.py\" os.pkr.hcl"))
        self.assertLess(build.index("build_progress.py\" os.pkr.hcl"), build.index('> "$OS_STAMP"'))
        self.assertLess(build.index("os.pkr.hcl os-ai.qcow2"), build.index("ai-vm.pkr.hcl base-ai.qcow2"))
        self.assertIn('PKR_VAR_os_image="$OS_IMG"', build)

    def test_build_driver_has_no_host_specific_paths(self):
        driver = read("scripts/build_progress.py")
        self.assertNotIn("/home/", driver)
        self.assertIn("Path(__file__).resolve().parents[1]", driver)


if __name__ == "__main__":
    unittest.main()
