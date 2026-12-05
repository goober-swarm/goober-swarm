"""Tests for the pure functions in orchestrator/browser.py. No browser and no network:
socket lookups are patched and files stay in a temporary folder.

Standard library only:  python3 -m unittest discover -s orchestrator/tests -v
"""
import os, socket, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser as B            # noqa: E402


class CheckUrl(unittest.TestCase):
    def test_only_http_and_https(self):
        for url in ("file:///etc/passwd", "ftp://example.com", "javascript:alert(1)", "not a url"):
            self.assertEqual(B.check_url(url, False), "only http(s) URLs or workspace files")

    def test_local_hosts_are_allowed_on_any_port(self):
        for url in ("http://localhost:8000", "http://127.0.0.1:3000", "http://[::1]:5000"):
            self.assertIsNone(B.check_url(url, False))

    def test_localhost_without_a_port_is_allowed(self):
        self.assertIsNone(B.check_url("http://localhost", False))

    def test_orchestrator_ports_are_blocked(self):
        for port in (5700, 5762, 9222, 9223):
            self.assertEqual(B.check_url(f"http://localhost:{port}", False), f"port {port} is off limits")

    def test_remote_needs_allow_remote(self):
        reason = B.check_url("https://example.com", False)
        self.assertIn("use @FETCH", reason)

    def test_remote_public_address_is_allowed(self):
        info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        with mock.patch.object(B.socket, "getaddrinfo", return_value=info):
            self.assertIsNone(B.check_url("https://example.com", True))

    def test_remote_private_addresses_are_refused(self):
        for ip in ("10.0.0.5", "192.168.1.10", "172.16.0.1", "169.254.1.1"):
            info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]
            with mock.patch.object(B.socket, "getaddrinfo", return_value=info):
                self.assertEqual(B.check_url("https://example.com", True), "private addresses are off limits")

    def test_unresolvable_host(self):
        with mock.patch.object(B.socket, "getaddrinfo", side_effect=socket.gaierror):
            self.assertEqual(B.check_url("https://nope.invalid", True), "cannot resolve nope.invalid")


class LocalHost(unittest.TestCase):
    def test_localhost_and_loopback(self):
        for host in ("localhost", "", "127.0.0.1", "::1"):
            self.assertTrue(B._local_host(host))

    def test_remote_names_and_addresses(self):
        for host in ("example.com", "10.0.0.1"):
            self.assertFalse(B._local_host(host))


class ParseShot(unittest.TestCase):
    def test_defaults_to_desktop_and_no_steps(self):
        self.assertEqual(B.parse_shot("page.html"), ("page.html", (1280, 800), [], False))

    def test_preset_and_steps(self):
        target, size, steps, full = B.parse_shot("page.html mobile | click #go; wait 500; shot")
        self.assertEqual(target, "page.html")
        self.assertEqual(size, (390, 844))
        self.assertEqual(steps, [["click", "#go"], ["wait", "500"], ["shot"]])
        self.assertFalse(full)

    def test_custom_size_and_cap(self):
        self.assertEqual(B.parse_shot("a.html 800x600")[1], (800, 600))
        self.assertEqual(B.parse_shot("a.html 3000x4000")[1], (2560, 2560))

    def test_full_flag_and_unknown_words_are_ignored(self):
        target, size, steps, full = B.parse_shot("a.html full nonsense")
        self.assertEqual(target, "a.html")
        self.assertTrue(full)
        self.assertEqual(size, (1280, 800))
        self.assertEqual(steps, [])

    def test_unknown_step_verbs_are_dropped_and_verbs_are_lowercased(self):
        steps = B.parse_shot("a.html | Click #x; nope; PRESS Enter")[2]
        self.assertEqual(steps, [["click", "#x"], ["press", "Enter"]])

    def test_steps_are_capped_at_twenty(self):
        arg = "a.html | " + "; ".join(["wait 10"] * 25)
        self.assertEqual(len(B.parse_shot(arg)[2]), 20)

    def test_newlines_separate_steps(self):
        steps = B.parse_shot("a.html | click #a\nscroll 600")[2]
        self.assertEqual(steps, [["click", "#a"], ["scroll", "600"]])

    def test_empty_argument(self):
        self.assertEqual(B.parse_shot(""), ("", (1280, 800), [], False))


class DigestText(unittest.TestCase):
    def test_error(self):
        self.assertEqual(B.digest_text("p.html", (10, 20), {"error": "boom"}), "[SHOT ERROR] p.html: boom")

    def test_full_digest(self):
        res = {
            "frames": [{"label": "initial"}, {"label": "after click"}],
            "digest": {
                "title": "T", "page": "800x600",
                "issues": ["overflow"], "console": ["err"],
                "failed_requests": ["404"], "outline": ["h1 @0,0"],
                "text": "hello",
            },
        }
        out = B.digest_text("p.html", (800, 600), res)
        self.assertIn("SHOT p.html at 800x600 (2 frame(s): initial, after click)", out)
        self.assertIn("title: 'T' · page size 800x600", out)
        self.assertIn("ISSUES:", out)
        self.assertIn("  - overflow", out)
        self.assertIn("CONSOLE:", out)
        self.assertIn("FAILED REQUESTS:", out)
        self.assertIn("LAYOUT", out)
        self.assertIn("VISIBLE TEXT:", out)
        self.assertIn("hello", out)

    def test_empty_digest_reports_no_issues(self):
        out = B.digest_text("p.html", (1, 2), {})
        self.assertIn("(0 frame(s): )", out)
        self.assertIn("title: '' · page size ?", out)
        self.assertIn("issues: none found", out)


class FetchText(unittest.TestCase):
    def test_error(self):
        self.assertEqual(B.fetch_text("http://x", {"error": "nope"}), "[FETCH ERROR] http://x: nope")

    def test_wraps_markdown_as_data(self):
        out = B.fetch_text("http://x", {"url": "http://final", "title": "Hi", "markdown": "# Body"})
        self.assertIn("FETCH http://final — Hi", out)
        self.assertIn("third party", out)
        self.assertIn("<<<WEB\n# Body\nWEB>>>", out)

    def test_truncates_long_markdown(self):
        out = B.fetch_text("http://x", {"markdown": "a" * 50}, limit=10)
        self.assertIn("a" * 10 + "\n…[truncated]", out)
        self.assertNotIn("a" * 11, out)


class NewShotPrefix(unittest.TestCase):
    def test_sanitizes_id_and_adds_timestamp(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(B.time, "time", return_value=1.2345):
            p = B.new_shot_prefix(Path(d), "team/a b", tag="x")
            self.assertEqual(p, Path(d) / ".goober" / "shots" / "team_a_b" / "x1234")

    def test_empty_id_becomes_direct(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(B.time, "time", return_value=0):
            self.assertEqual(B.new_shot_prefix(Path(d), "").parent.name, "direct")


class NodeEnv(unittest.TestCase):
    def test_secret_like_variables_are_dropped(self):
        extra = {"MY_API_KEY": "x", "SOME_TOKEN": "y", "DB_PASSWORD": "z", "PLAIN": "ok"}
        with mock.patch.dict(os.environ, extra, clear=False):
            env = B.node_env()
            self.assertNotIn("MY_API_KEY", env)
            self.assertNotIn("SOME_TOKEN", env)
            self.assertNotIn("DB_PASSWORD", env)
            self.assertEqual(env.get("PLAIN"), "ok")


class Available(unittest.TestCase):
    def test_needs_node(self):
        with mock.patch.object(B.shutil, "which", return_value=None):
            self.assertFalse(B.available())

    def test_needs_puppeteer_core(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(B.shutil, "which", return_value="/usr/bin/node"), \
             mock.patch.object(B, "node_env", return_value={"NODE_PATH": d}):
            self.assertFalse(B.available())
            Path(d, "puppeteer-core").mkdir()
            self.assertTrue(B.available())


if __name__ == "__main__":
    unittest.main()
