"""Nothing gets into the VM that isn't pinned with a checksum (#353): scripts/pins, and the scripts that install from it."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PINS = ROOT / "scripts" / "pins"
IMAGE_SCRIPTS = ("provision-os.sh", "provision.sh", "install-searxng.sh", "build_appimage.sh")


def code(path: Path):
    """The script's commands: no comments, continued lines joined."""
    text = "\n".join(l for l in path.read_text().splitlines() if not l.lstrip().startswith("#"))
    return re.sub(r"\\\n\s*", " ", text).splitlines()


class NothingUnpinned(unittest.TestCase):
    def test_every_download_in_the_image_scripts_is_a_pinned_one(self):
        ok_curl = ("$LINK_URL/", "127.0.0.1")   # goober-link, compared with SHA256SUMS; a local health check
        for name in IMAGE_SCRIPTS:
            for line in code(ROOT / "scripts" / name):
                with self.subTest(name, line=line.strip()[:120]):
                    self.assertNotRegex(line, r"\|\s*(sudo\s+)?(\S+=\S+\s+|env\s+)*(-u \w+ )?(ba)?sh\b", "a script piped into a shell")
                    if re.search(r"\b(curl|wget)\s+-", line) and not re.search(r"browser_download", line):
                        self.assertTrue(any(x in line for x in ok_curl), "use pinned_file or apt_key (scripts/pins/install.sh)")
                    if re.search(r"\bnpm (install|i|add|exec)\b|\bnpx\b", line): self.fail("npm ci, from scripts/pins/package-lock.json")
                    if re.search(r"\bpip3?\b.* install\b|\"\$\{pip\[@\]\}\"", line):
                        self.assertRegex(line, r"--require-hashes|--no-deps|^\s*pip=\(")
                    self.assertNotRegex(line, r"\buv tool install\b|\buvx\b|\bpipx\b")
                    if "git " in line and " fetch " in line: self.assertIn("$SEARXNG_REV", line)

    def test_goober_link_is_compared_with_the_release_workflows_checksums(self):
        prov = (ROOT / "scripts/provision.sh").read_text()
        self.assertLess(prov.index("matches /tmp/goober-link sha256"), prov.index("/usr/local/bin/goober-link\n"))
        release = (ROOT / ".github/workflows/appimage.yml").read_text()
        self.assertIn("sha256sum goober-link-x86_64 goober-link-aarch64", release)
        self.assertIn("dist/SHA256SUMS", release)

    def test_both_layers_get_the_pins_and_a_change_rebuilds_the_os_layer(self):
        for f in ("os.pkr.hcl", "ai-vm.pkr.hcl"): self.assertIn('/../scripts/pins"', (ROOT / "packer" / f).read_text())
        vm = (ROOT / "vm.sh").read_text().split("os_layer_hash() {", 1)[1].split("}", 1)[0]
        for f in ("install.sh", "uv.txt", "pins.json"): self.assertIn(f"scripts/pins/{f}", vm)


class ThePins(unittest.TestCase):
    def test_npm_versions_are_exact_and_everything_has_a_checksum(self):
        deps = json.loads((PINS / "package.json").read_text())["dependencies"]
        lock = json.loads((PINS / "package-lock.json").read_text())["packages"]
        for name, v in deps.items():
            self.assertRegex(v, r"^\d+\.\d+\.\d+(-g[0-9a-f]+)?$", name)
            self.assertEqual(lock[f"node_modules/{name}"]["version"], v)
        for path, x in lock.items():
            if path and not x.get("inBundle"): self.assertRegex(x.get("integrity", ""), r"^sha512-", path)
        for cpu in ("x64", "arm64"): self.assertTrue(any(f"linux-{cpu}" in p for p in lock), cpu)

    def test_python_requirements_have_hashes(self):
        for name in ("orchestrator", "vibe", "uv", "searxng"):
            reqs = re.sub(r"\\\n\s*", " ", (PINS / f"{name}.txt").read_text()).splitlines()
            reqs = [r for r in reqs if r.strip() and not r.startswith("#")]
            self.assertTrue(reqs, name)
            for r in reqs: self.assertRegex(r, r"^[\w.\[\],-]+==\S+.*--hash=sha256:[0-9a-f]{64}", name)

    def test_files_name_one_version_and_a_checksum(self):
        pins = json.loads((PINS / "pins.json").read_text())
        for name, x in pins["files"].items():
            arches = ("amd64",) if name.startswith("appimage") else ("amd64", "arm64")
            for a in arches:
                self.assertNotIn("latest", x[a]["url"], name)
                self.assertRegex(x[a].get("sha256") or x[a]["sha512"], r"^([0-9a-f]{64}|[0-9a-f]{128})$", name)
        self.assertRegex(pins["rust"], r"^\d+\.\d+\.\d+$")


class Installing(unittest.TestCase):
    def run_sh(self, script, pins):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pins.json").write_text(json.dumps(pins))
            return subprocess.run(["bash", "-euc", f'source "{PINS}/install.sh"\n{script}\necho CARRIED ON'], cwd=tmp,
                                  env={**os.environ, "PINS": tmp}, capture_output=True, text=True)

    def file(self, sha, url=None):
        src = url or f"file://{ROOT}/LICENSE"
        return {"files": {"x": {a: {"url": src, **sha} for a in ("amd64", "arm64")}}}

    def test_a_file_with_another_checksum_stops_the_build(self):
        data = (ROOT / "LICENSE").read_bytes()
        for kind in ("sha256", "sha512"):
            good = self.run_sh("pinned_file x out && ls out", self.file({kind: hashlib.new(kind, data).hexdigest()}))
            self.assertIn("CARRIED ON", good.stdout, good.stderr)
            bad = self.run_sh("if pinned_file x out; then echo installed; fi", self.file({kind: hashlib.new(kind, b"x").hexdigest()}))
            self.assertEqual(bad.returncode, 1); self.assertIn("STOPPED", bad.stdout)
            self.assertNotIn("installed", bad.stdout); self.assertNotIn("CARRIED ON", bad.stdout)

    def test_a_file_that_is_gone_only_leaves_that_program_out(self):
        out = self.run_sh("if pinned_file x out; then echo installed; fi", self.file({"sha256": "0" * 64}, "file:///nowhere"))
        self.assertIn("could not download x", out.stdout); self.assertIn("CARRIED ON", out.stdout); self.assertNotIn("installed", out.stdout)

    def test_a_missing_checksum_stops_it_too(self):   # SHA256SUMS without the file's line
        self.assertEqual(self.run_sh('touch f; matches f sha256 ""', {}).returncode, 1)

    def test_an_apt_key_nobody_pinned_stops_the_build(self):
        out = self.run_sh('sudo() { "$@"; }\napt_key k "file://' + str(ROOT) + '/LICENSE" key', {"apt_keys": {"k": ["A" * 40]}})
        self.assertEqual(out.returncode, 1); self.assertNotIn("CARRIED ON", out.stdout)


if __name__ == "__main__":
    unittest.main()
