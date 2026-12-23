"""The Apple silicon version (#274): both architectures build, and the host scripts stay runnable on a Mac.

The real runs are in .github/workflows/platforms.yml; these are the cheap checks that catch a Linux-only edit.
"""
from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HOST_SCRIPTS = ("vm.sh", "scripts/macos/install.sh")


def read(path):
    return (ROOT / path).read_text()


class TestHostScripts(unittest.TestCase):
    def test_no_bash_4_features(self):
        # macOS ships bash 3.2 and always will.
        for path in HOST_SCRIPTS:
            code = "\n".join(l for l in read(path).splitlines() if not l.lstrip().startswith("#"))
            for bad in (r"\bmapfile\b", r"\breadarray\b", r"(declare|local|typeset) -[aAn]*[An]", r"\$\{\w+(,,|\^\^)", r"&>>"):
                self.assertNotRegex(code, bad, path)

    def fake_host(self, system, machine, script):
        """Run part of vm.sh as if on another machine: uname is faked, and nothing is started."""
        with tempfile.TemporaryDirectory() as tmp:
            uname = Path(tmp) / "uname"
            uname.write_text(f'#!/bin/sh\n[ "$1" = "-s" ] && echo {system} || echo {machine}\n')
            uname.chmod(0o755)
            vm = Path(tmp) / "vm.sh"
            head = read("vm.sh").split('\nrequire_supported_mac\ncase "${1:-}" in', 1)[0]
            vm.write_text(head + "\n" + script)
            env = {k: v for k, v in os.environ.items() if not k.startswith("GOOBER_")}
            env.update(PATH=f"{tmp}:{os.environ['PATH']}", HOME=tmp)
            return subprocess.run(["bash", str(vm)], capture_output=True, text=True, env=env, timeout=30)

    def test_picks_qemu_and_acceleration_for_the_host(self):
        show = 'echo "$GUEST_ARCH $QEMU $ACCEL $CPU_MODEL"'
        self.assertEqual(self.fake_host("Linux", "x86_64", show).stdout, "amd64 qemu-system-x86_64 kvm host\n")
        self.assertEqual(self.fake_host("Darwin", "arm64", show).stdout, "arm64 qemu-system-aarch64 hvf host\n")
        self.assertEqual(self.fake_host("Linux", "aarch64", show).stdout, "arm64 qemu-system-aarch64 kvm host\n")

    def test_intel_macs_are_refused_with_a_reason(self):
        out = self.fake_host("Darwin", "x86_64", "require_supported_mac")
        self.assertEqual(out.returncode, 1)
        self.assertIn("Apple silicon", out.stdout)
        self.assertEqual(self.fake_host("Darwin", "arm64", "require_supported_mac").returncode, 0)


class TestImageArchitecture(unittest.TestCase):
    def test_nothing_in_the_image_is_tied_to_one_architecture(self):
        for path in ("scripts/provision-os.sh", "scripts/provision.sh", "scripts/install-searxng.sh"):
            code = "\n".join(l for l in read(path).splitlines() if not l.lstrip().startswith("#"))
            self.assertNotRegex(code, r"amd64|x86_64|arm64|aarch64", path)

    def test_release_has_a_goober_link_for_both(self):
        release = read(".github/workflows/appimage.yml")
        for machine in ("x86_64", "aarch64"):   # what `uname -m` says in the VM
            self.assertIn(f"dist/goober-link-{machine}", release)
        self.assertIn("goober-link-$(uname -m)", read("scripts/provision.sh"))


class TestLaunchers(unittest.TestCase):
    def test_they_wait_for_a_page_that_needs_no_login(self):
        # /api/... answers 401 to a launcher, which made it give up on a swarm that was running fine.
        text = read("scripts/appimage/AppRun")
        self.assertIn('"$URL/"', text)
        self.assertNotIn("$URL/api", text)
        self.assertIn('appURL = URL(string: "http://127.0.0.1:5700/")!', read("scripts/macos/app/main.swift"))


class TestMacApp(unittest.TestCase):
    def test_app_matches_what_the_installer_and_release_expect(self):
        build, install = read("scripts/build_macos_app.sh"), read("scripts/macos/install.sh")
        release = read(".github/workflows/appimage.yml")
        for text in (build, install, release):
            self.assertIn("GooberSwarm-macos-arm64.tar.gz", text)
        self.assertIn("dist/install-macos.sh", release)
        self.assertIn("needs: [link-arm64, mac-app]", release)   # a release without the Mac app would remove it
        self.assertIn("MIN_MACOS=15.0", build)
        self.assertIn("< 15 ))", install)
        self.assertTrue(re.search(r"main .*\n?\Z", install), "install.sh must do nothing until its last line")

    def test_a_mac_needs_no_tools_of_its_own(self):
        # Without Apple's command line tools /usr/bin/python3 is only a dialog, and the app promises no Homebrew.
        show = 'echo "${RUN_TOOLS[*]} | ${BUILD_TOOLS[*]}"'
        out = TestHostScripts().fake_host("Darwin", "arm64", show).stdout
        self.assertEqual(out, "qemu-system-aarch64 qemu-img | qemu-system-aarch64 qemu-img packer ssh-keygen\n")

    def test_the_progress_bar_knows_the_builds_own_words(self):
        app = read("scripts/macos/app/main.swift")
        said = read("vm.sh") + read("packer/os.pkr.hcl") + read("packer/ai-vm.pkr.hcl")
        for words in ("Downloading Packer", "Building the OS layer", "Building the base image", "Base image ready"):
            self.assertIn(words, app)
            self.assertIn(words, said)
        for path in ("scripts/provision-os.sh", "scripts/provision.sh"):
            self.assertRegex(read(path), r"==> \[STEP 1/\d+\] \w")


if __name__ == "__main__":
    unittest.main()
