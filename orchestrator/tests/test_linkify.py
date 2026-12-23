"""#265: make PR/issue/web links clickable in task summaries and messages.

The pure linkify block in static/index.html is delimited by `// LINKIFY:BEGIN` / `// LINKIFY:END`
and exposed as `globalThis.SwarmLinkify`. Tests extract that block and exercise it with node,
plus static checks that index.html and the phone screens (phone/screens.js) use it for task text and messages.
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "static" / "index.html"
MOBILE = ROOT / "static" / "phone" / "screens.js"
NODE = shutil.which("node")

RUNNER = r"""
const fs = require('fs');
const vm = require('vm');
const block = fs.readFileSync(process.argv[2], 'utf8');
const inp = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const out = { calls: {} };
try {
  vm.runInThisContext(block, { filename: 'linkify-block.js' });
} catch (e) {
  out.loadError = String(e && e.stack || e);
}
const api = globalThis.SwarmLinkify;
function call(name, fn) {
  try { out.calls[name] = { value: fn() }; }
  catch (e) { out.calls[name] = { error: String(e && e.stack || e) }; }
}
function need() { if (!api) throw new Error('globalThis.SwarmLinkify is not defined'); return api; }
call('url_dot', () => need().linkifyPlain(inp.url_dot, inp.repo));
call('url_paren', () => need().linkifyPlain(inp.url_paren, inp.repo));
call('js_scheme', () => need().linkifyPlain(inp.js_scheme, inp.repo));
call('data_scheme', () => need().linkifyPlain(inp.data_scheme, inp.repo));
call('script_escaped', () => need().linkifyPlain(inp.script, inp.repo));
call('issue_ref', () => need().linkifyPlain(inp.issue_ref, inp.repo));
call('pr_ref', () => need().linkifyPlain(inp.pr_ref, inp.repo));
call('issue_word_ref', () => need().linkifyPlain(inp.issue_word_ref, inp.repo));
call('no_code', () => need().linkify(inp.code_block, inp.repo));
call('self_repo_default', () => need().linkifyPlain('#42', ''));
call('mixed', () => need().linkifyPlain(inp.mixed, inp.repo));
fs.writeFileSync(process.argv[4], JSON.stringify(out));
"""

INPUTS = {
    "repo": "goober-swarm/goober-swarm",
    "url_dot": "See https://github.com/goober-swarm/goober-swarm/pull/265.",
    "url_paren": "(see https://github.com/x/y/issues/1)",
    "js_scheme": "javascript:alert(1)",
    "data_scheme": "data:text/html,<h1>x</h1>",
    "script": "<script>alert(1)</script>",
    "issue_ref": "Fixed in #256 thanks",
    "pr_ref": "Merged PR #256",
    "issue_word_ref": "see issue #237",
    "code_block": "<pre><code>see #256 and https://example.com</code></pre>",
    "mixed": "PR #265 at https://github.com/goober-swarm/goober-swarm/pull/265).",
}


class LinkifyContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text()
        cls.mobile = MOBILE.read_text()
        cls.script = cls.html.split("<script>", 1)[1] if "<script>" in cls.html else cls.html
        cls.block = None
        cls.js = None
        cls.js_error = "linkify pure block (// LINKIFY:BEGIN ... // LINKIFY:END) missing"
        if "// LINKIFY:BEGIN" in cls.script and "// LINKIFY:END" in cls.script:
            cls.block = cls.script.split("// LINKIFY:BEGIN", 1)[1].split("// LINKIFY:END", 1)[0]
            cls.js_error = "node is not available"
            if NODE:
                with tempfile.TemporaryDirectory() as d:
                    d = Path(d)
                    (d / "block.js").write_text(cls.block)
                    (d / "input.json").write_text(json.dumps(INPUTS))
                    (d / "runner.js").write_text(RUNNER)
                    proc = subprocess.run(
                        [NODE, str(d / "runner.js"), str(d / "block.js"), str(d / "input.json"), str(d / "out.json")],
                        capture_output=True, text=True, timeout=30,
                    )
                    if proc.returncode != 0:
                        cls.js_error = f"node failed: {proc.stderr[:1000]}"
                    else:
                        cls.js = json.loads((d / "out.json").read_text())
                        cls.js_error = cls.js.get("loadError")

    def js_results(self):
        if self.js is None or self.js_error:
            self.fail(self.js_error or "linkify JS block did not evaluate")
        return self.js

    def result(self, name):
        res = self.js_results()
        if "error" in res["calls"][name]:
            self.fail(f"{name} threw: {res['calls'][name]['error']}")
        return res["calls"][name]["value"]

    def test_pure_block_is_exposed_as_swarm_linkify(self):
        self.assertIsNotNone(self.block)
        self.assertIn("SwarmLinkify", self.block)
        self.js_results()

    def test_url_trailing_dot_not_in_link(self):
        v = self.result("url_dot")
        self.assertIn('href="https://github.com/goober-swarm/goober-swarm/pull/265"', v)
        self.assertIn('target="_blank"', v)
        self.assertIn('rel="noopener noreferrer"', v)
        self.assertTrue(v.endswith("</a>."), v)

    def test_url_trailing_paren_not_in_link(self):
        v = self.result("url_paren")
        self.assertIn('href="https://github.com/x/y/issues/1"', v)
        self.assertTrue(v.endswith("</a>)"), v)

    def test_javascript_scheme_left_as_text(self):
        v = self.result("js_scheme")
        self.assertNotIn("<a ", v)
        self.assertIn("javascript:alert(1)", v)

    def test_data_scheme_left_as_text(self):
        v = self.result("data_scheme")
        self.assertNotIn("<a ", v)

    def test_script_escaped(self):
        v = self.result("script_escaped")
        self.assertNotIn("<script>", v)
        self.assertIn("&lt;script&gt;", v)

    def test_issue_ref_links_to_task_repo(self):
        v = self.result("issue_ref")
        self.assertIn('href="https://github.com/goober-swarm/goober-swarm/issues/256"', v)
        self.assertIn(">#256</a>", v)

    def test_pr_ref_links(self):
        v = self.result("pr_ref")
        self.assertIn('href="https://github.com/goober-swarm/goober-swarm/issues/256"', v)
        self.assertIn(">PR #256</a>", v)

    def test_issue_word_ref_links(self):
        v = self.result("issue_word_ref")
        self.assertIn('href="https://github.com/goober-swarm/goober-swarm/issues/237"', v)
        self.assertIn(">issue #237</a>", v)

    def test_nothing_linked_inside_code(self):
        v = self.result("no_code")
        self.assertNotIn('<a ', v)
        self.assertIn('#256', v)
        self.assertIn('https://example.com', v)

    def test_default_repo_fallback(self):
        v = self.result("self_repo_default")
        self.assertIn('href="https://github.com/goober-swarm/goober-swarm/issues/42"', v)

    def test_mixed_url_and_issue(self):
        v = self.result("mixed")
        self.assertIn('href="https://github.com/goober-swarm/goober-swarm/issues/265"', v)
        self.assertIn('href="https://github.com/goober-swarm/goober-swarm/pull/265"', v)
        self.assertTrue(v.rstrip().endswith("</a>).") or v.endswith("</a>)."), v)

    def test_index_uses_linkify_for_task_text(self):
        self.assertIn("SwarmLinkify.linkifyPlain", self.html)
        self.assertIn("taskRepo(", self.html)
        # md() must pass repo / use linkify
        self.assertIn("SwarmLinkify.linkify", self.html)

    def test_mobile_uses_linkify(self):
        self.assertIn("// LINKIFY:BEGIN", self.mobile)
        self.assertIn("SwarmLinkify.linkify", self.mobile)
        self.assertIn("taskRepo(", self.mobile)


if __name__ == "__main__":
    unittest.main()
