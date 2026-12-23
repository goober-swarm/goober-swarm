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

    def test_remote_non_global_addresses_are_refused(self):
        for ip in ("10.0.0.5", "192.168.1.10", "172.16.0.1", "169.254.1.1",
                   "0.0.0.0", "100.64.0.1", "192.0.2.1", "198.51.100.1",
                   "203.0.113.1", "224.0.0.1", "239.255.255.250", "255.255.255.255", "::", "2001:db8::1"):
            info = [(socket.AF_INET6 if ":" in ip else socket.AF_INET,
                     socket.SOCK_STREAM, 6, "", (ip, 0))]
            with mock.patch.object(B.socket, "getaddrinfo", return_value=info):
                self.assertEqual(B.check_url("https://example.com", True), "non-public addresses are off limits")

    def test_mixed_public_and_non_public_dns_answers_are_refused(self):
        info = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
        ]
        with mock.patch.object(B.socket, "getaddrinfo", return_value=info):
            self.assertEqual(B.check_url("https://example.com", True), "non-public addresses are off limits")

    def test_rejects_malformed_authority_and_credentials(self):
        for url in ("http://", "http://[::1", "http://user@example.com", "https://example.com:bad"):
            self.assertEqual(B.check_url(url, True), "only http(s) URLs or workspace files")

    def test_empty_dns_answer_is_refused(self):
        with mock.patch.object(B.socket, "getaddrinfo", return_value=[]):
            self.assertEqual(B.check_url("https://example.com", True), "cannot resolve example.com")

    def test_remote_private_addresses_are_refused(self):
        for ip in ("10.0.0.5", "192.168.1.10", "172.16.0.1", "169.254.1.1"):
            info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]
            with mock.patch.object(B.socket, "getaddrinfo", return_value=info):
                self.assertEqual(B.check_url("https://example.com", True), "non-public addresses are off limits")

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


class NormalizeSteps(unittest.TestCase):
    def test_unknown_verbs_are_dropped_with_a_note(self):
        steps, notes = B.normalize_steps([["nope", "x"], ["click", "#a"]])
        self.assertEqual(steps, [["click", "#a"]])
        self.assertIn("unknown step 'nope' ignored", notes)

    def test_wait_is_capped_at_the_limit(self):
        steps, notes = B.normalize_steps([["wait", "999999"]])
        self.assertEqual(steps, [["wait", "30000"]])
        self.assertTrue(any("capped at 30000 ms" in n for n in notes))

    def test_custom_limit_is_enforced(self):
        self.assertEqual(B.normalize_steps([["wait", "5000"]], limit=1)[0], [["wait", "1000"]])

    def test_waitfor_keeps_selector_and_defaults_the_timeout(self):
        steps, notes = B.normalize_steps([["waitfor", "#ready"]])
        self.assertEqual(steps, [["waitfor", "#ready", "5000"]])
        self.assertEqual(notes, [])

    def test_waitfor_caps_its_explicit_timeout(self):
        steps, notes = B.normalize_steps([["waitfor", ".busy", "90000"]])
        self.assertEqual(steps, [["waitfor", ".busy", "30000"]])
        self.assertTrue(any("capped" in n for n in notes))

    def test_waittext_keeps_spaces_in_the_text(self):
        self.assertEqual(B.normalize_steps([["waittext", "Saved", "1000"]])[0],
                         [["waittext", "Saved", "1000"]])

    def test_waitfor_without_a_target_is_dropped(self):
        steps, notes = B.normalize_steps([["waitfor"]])
        self.assertEqual(steps, [])
        self.assertTrue(any("needs a selector" in n for n in notes))

    def test_idle_gets_a_bounded_timeout(self):
        self.assertEqual(B.normalize_steps([["idle"]])[0], [["idle", str(B.WAIT_MS)]])
        steps, notes = B.normalize_steps([["idle", "90000"]])
        self.assertEqual(steps, [["idle", "30000"]])
        self.assertTrue(any("idle timeout capped at 30000 ms" in n for n in notes))

    def test_tab_new_switch_and_close(self):
        steps, notes = B.normalize_steps([["tab", "new", "http://localhost:8000/b"],
                                          ["tab", "2"], ["tab", "close"], ["tab", "switch", "1"]])
        self.assertEqual(steps, [["tab", "new", "http://localhost:8000/b"], ["tab", "switch", "2"],
                                 ["tab", "close", "2"], ["tab", "switch", "1"]])
        self.assertEqual(notes, [])

    def test_tab_open_alias_is_normalized_and_checked(self):
        steps, notes = B.normalize_steps([["tab", "open", "https://example.com"]])
        self.assertEqual(steps, [["tab", "new", "https://example.com"]])
        self.assertEqual(notes, [])
        self.assertIn("use @FETCH", B.check_steps(steps, allow_remote=False))

    def test_tab_out_of_range_is_dropped(self):
        steps, notes = B.normalize_steps([["tab", "new"], ["tab", "5"]])
        self.assertEqual(steps, [["tab", "new"]])
        self.assertTrue(any("tab number" in n for n in notes))

    def test_at_most_eight_tabs(self):
        steps, notes = B.normalize_steps([["tab", "new"]] * 12)
        self.assertEqual(len(steps), 7)   # the page itself is tab 1
        self.assertTrue(any("at most 8 tabs" in n for n in notes))

    def test_empty_and_oversized_step_lists(self):
        self.assertEqual(B.normalize_steps(None)[0], [])
        self.assertEqual(len(B.normalize_steps([["wait", "1"]] * 25)[0]), 20)


class Steps(unittest.TestCase):
    def test_tab_urls_are_collected(self):
        steps = [["tab", "new", "http://localhost:8000/a"], ["click", "#x"],
                 ["tab", "new", "http://localhost:9000/b"]]
        self.assertEqual(B.step_urls(steps), ["http://localhost:8000/a", "http://localhost:9000/b"])

    def test_nothing_to_check_is_fine(self):
        self.assertIsNone(B.check_steps([["click", "#go"]], allow_remote=False))

    def test_local_tab_urls_pass(self):
        self.assertIsNone(B.check_steps([["tab", "new", "http://localhost:8000/x"]], allow_remote=False))

    def test_remote_tab_url_needs_allow_remote(self):
        self.assertIn("use @FETCH", B.check_steps([["tab", "new", "https://example.com/"]], allow_remote=False))

    def test_file_and_javascript_urls_are_refused(self):
        for url in ("file:///etc/passwd", "javascript:alert(1)"):
            self.assertIn("only http(s)", B.check_steps([["tab", "new", url]], allow_remote=False))

    def test_blocked_orchestrator_port_is_refused(self):
        self.assertIn("5700 is off limits",
                      B.check_steps([["tab", "new", "http://localhost:5700/"]], allow_remote=False))


class DigestV2(unittest.TestCase):
    def res(self, **digest):
        return {"frames": [{"label": "loaded"}], "digest": dict(digest)}

    def test_final_url_focus_accessibility_waits_and_tabs(self):
        out = B.digest_text("page.html", (800, 600), self.res(
            title="T", page="800x600", url="http://localhost:8000/next",
            focused={"role": "textbox", "name": "Email", "id": "email"},
            a11y=[{"role": "button", "name": "Sign in", "id": "go", "disabled": True},
                  {"role": "checkbox", "name": "Remember", "checked": True}],
            waits=[{"kind": "selector", "target": "#ready", "ok": True, "ms": 320},
                   {"kind": "text", "target": "Saved", "ok": False}],
            tabs=[{"url": "http://localhost:8000/", "title": "One", "active": False},
                  {"url": "http://localhost:8000/b", "title": "Two", "active": True}]))
        self.assertIn("final url: http://localhost:8000/next", out)
        self.assertIn('focused: textbox "Email" #email', out)
        self.assertIn("ACCESSIBILITY", out)
        self.assertIn('  button "Sign in" #go [disabled]', out)
        self.assertIn('  checkbox "Remember" [checked]', out)
        self.assertIn("WAITS:", out)
        self.assertIn("- selector #ready ok in 320 ms", out)
        self.assertIn("- text Saved FAILED", out)
        self.assertIn("TABS (* = active):", out)
        self.assertIn(" *2. Two http://localhost:8000/b", out)

    def test_url_equal_to_target_is_not_repeated(self):
        self.assertNotIn("final url", B.digest_text("page.html", (1, 2), self.res(url="page.html")))

    def test_accessibility_list_is_capped(self):
        out = B.digest_text("p", (1, 2), self.res(a11y=[{"role": "button", "name": str(i)} for i in range(70)]))
        self.assertIn("… 10 more", out)

    def test_old_results_still_render(self):
        out = B.digest_text("p", (1, 2), {"digest": {"title": "T", "page": "1x1"}})
        for section in ("ACCESSIBILITY", "WAITS:", "TABS"):
            self.assertNotIn(section, out)

    def test_notes_are_shown(self):
        out = B.digest_text("p", (1, 2), self.res(), ["wait 90000 ms capped at 30000 ms"])
        self.assertIn("NOTES:", out)
        self.assertIn("capped at 30000 ms", out)

    def test_digest_of_defaults_missing_fields(self):
        d = B.digest_of({})
        self.assertEqual((d["title"], d["page"], d["a11y"], d["tabs"], d["waits"], d["focused"]),
                         ("", "?", [], [], [], None))


class ShootSpec(unittest.TestCase):
    def test_spec_carries_limits_and_normalized_steps(self):
        import asyncio
        seen = {}

        async def fake(spec):
            seen.update(spec)
            return {"frames": [], "digest": {}}

        with tempfile.TemporaryDirectory() as d, mock.patch.object(B, "_node", fake):
            asyncio.run(B.shoot("file:///p.html", Path(d) / "s",
                                steps=[["wait", "999999"], ["tab", "new"]]))
        self.assertEqual(seen["wait_limit"], B.WAIT_LIMIT)
        self.assertEqual(seen["tabs"], B.MAX_TABS)
        self.assertEqual(seen["steps"], [["wait", "30000"], ["tab", "new"]])
        self.assertEqual(seen["width"], 1280)


if __name__ == "__main__":
    unittest.main()
