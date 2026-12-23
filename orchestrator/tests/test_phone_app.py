"""The installable phone app (static/phone/, #282): its build, its messages (node) and its pages (Chromium).

The node part is skipped without node, and the browser part without Playwright and a Chromium for it,
unless PHONE_BROWSER=required: the website sets that before it publishes the app."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PHONE = ROOT / "static" / "phone"
NODE = shutil.which("node")
BROWSER = "try { const p = require(process.env.PLAYWRIGHT || 'playwright'); process.exit(require('fs').existsSync(p.chromium.executablePath()) ? 0 : 1) } catch (e) { process.exit(1) }"


def builder():
    spec = importlib.util.spec_from_file_location("build_phone_app", ROOT.parent / "scripts" / "build_phone_app.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def node(*args, timeout=240):
    r = subprocess.run([NODE, *map(str, args)], capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout + r.stderr


class PhoneApp(unittest.TestCase):
    def test_build_is_repeatable_and_complete(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d, "a"), Path(d, "b")
            self.assertEqual(builder().build(a), builder().build(b))
            self.assertEqual((a / "sw.js").read_bytes(), (b / "sw.js").read_bytes())
            names = {str(f.relative_to(a)) for f in a.rglob("*") if f.is_file()}
            for icon in json.loads((a / "manifest.webmanifest").read_text())["icons"]: self.assertIn(icon["src"], names)
            for ref in re.findall(r'(?:src|href)="([^"#]+)"', (a / "index.html").read_text()): self.assertIn(ref, names)
            for f in a.glob("*.js"):
                for ref in re.findall(r"from '\./([^']+)'", f.read_text()): self.assertIn(ref, names)
            self.assertNotIn("http.js", names)
            Path(d, "other").mkdir(); Path(d, "other", "keep.txt").write_text("x")
            with self.assertRaises(SystemExit): builder().build(Path(d, "other"))

    def test_strict_content_policy_and_nothing_from_elsewhere(self):
        page = (PHONE / "index.html").read_text()
        policy = re.search(r'Content-Security-Policy" content="([^"]+)"', page).group(1)
        self.assertIn("default-src 'none'", policy); self.assertIn("script-src 'self';", policy); self.assertNotIn("unsafe", policy)
        self.assertNotRegex(page, r'(?:src|href)="(?:https?:)?//')
        for f in PHONE.glob("*.js"): self.assertNotRegex(f.read_text(), r"\son\w+=\"|\sstyle=\"|\beval\(")

    def test_only_the_connections_talk_to_the_network(self):
        for f in ("screens.js", "device.js", "sample.js", "app.js"):
            self.assertNotRegex((PHONE / f).read_text(), r"\bfetch\(|XMLHttpRequest", f)

    @unittest.skipUnless(NODE, "needs node")
    def test_messages_and_bridge(self):
        code, out = node(HERE / "phone" / "unit.mjs")
        self.assertEqual(code, 0, out)

    @unittest.skipUnless(os.environ.get("PHONE_BROWSER") == "required" or NODE and subprocess.run([NODE, "-e", BROWSER], capture_output=True).returncode == 0, "needs Playwright and Chromium")
    def test_in_a_browser(self):
        with tempfile.TemporaryDirectory() as d:
            one, two, mod = Path(d, "one"), Path(d, "two"), builder()
            mod.build(one)
            src = Path(d, "src"); shutil.copytree(PHONE, src); mod.SRC = src
            with open(src / "app.css", "a") as f: f.write("body { --two:1; }\n")
            mod.build(two)
            code, out = node(HERE / "phone" / "browser.mjs", one, two, *filter(None, [os.environ.get("PHONE_PICTURES")]))
            self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
