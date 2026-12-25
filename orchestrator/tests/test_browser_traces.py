"""The browser keeps nothing (#350): shot.js against a real Chromium, where this machine has one (GOOBER_TEST_CHROME)."""
import asyncio, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser, egress as E, websearch

CHROME = os.environ.get("GOOBER_TEST_CHROME") or shutil.which("google-chrome-stable")
PAGE = b"""<title>t</title><body><p>words <img src="/pic.png" alt="a cat"></p><video src="/film.mp4" autoplay></video>
<style>@font-face{font-family:f;src:url(/font.woff2)} p{font-family:f}</style><script>document.cookie='seen=1; path=/; max-age=9999';localStorage.x=1</script>"""


@unittest.skipUnless(CHROME and browser.available(), "needs Chrome, node and puppeteer-core")
class RealBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seen = seen = []

        class Web(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                seen.append((self.path, self.headers.get("Cookie", "")))
                self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
                try:
                    if self.path == "/big":
                        for _ in range(300): self.wfile.write(b"<p>" + os.urandom(8).hex().encode() * 6000 + b"</p>")
                    elif self.path == "/slow": time.sleep(20)
                    else: self.wfile.write(PAGE)
                except OSError: pass
        cls.web = ThreadingHTTPServer(("127.0.0.1", 0), Web); cls.web.daemon_threads = True
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.web.server_port}"
        cls.dir = tempfile.mkdtemp()
        cls.chrome = subprocess.Popen([CHROME, "--headless=new", "--no-sandbox", "--remote-debugging-port=0", f"--user-data-dir={cls.dir}"],
                                      stderr=subprocess.PIPE, text=True)
        line = next(ln for ln in cls.chrome.stderr if "listening on" in ln)
        cls.debug = "http://" + line.split("ws://", 1)[1].split("/", 1)[0]
        cls.env = mock.patch.dict(os.environ, CHROME_DEBUG_URL=cls.debug); cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop(); cls.chrome.terminate(); cls.chrome.wait(20); cls.chrome.stderr.close(); cls.web.shutdown(); cls.web.server_close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def setUp(self): self.seen.clear()

    def pages(self):
        with urllib.request.urlopen(self.debug + "/json/list") as r: return [t for t in json.load(r) if "127.0.0.1" in t["url"]]

    def test_a_fetch_loads_no_pictures_and_remembers_nothing(self):
        for _ in range(2): out = asyncio.run(browser.fetch(self.url + "/a"))
        self.assertIn("words", out["markdown"]); self.assertIn("[image: a cat]", out["markdown"])
        self.assertEqual([s for s in self.seen if "favicon" not in s[0]], [("/a", ""), ("/a", "")])
        self.assertEqual(self.pages(), [])

    def test_a_screenshot_has_the_picture_and_remembers_nothing(self):
        for i in range(2): out = asyncio.run(browser.shoot(self.url + "/a", Path(self.dir) / "s" / str(i)))
        self.assertTrue(Path(out["frames"][0]["path"]).is_file())
        self.assertIn("/pic.png", [p for p, _ in self.seen])
        self.assertEqual([c for p, c in self.seen if p == "/a"], ["", ""])

    def test_a_page_that_never_ends_is_cut_off(self):
        with mock.patch.object(browser, "FETCH_LIMIT", 2_000_000):
            out = asyncio.run(browser.fetch(self.url + "/big"))
        self.assertIn("stopped loading: the page is too big", out["console"])

    def test_a_call_that_takes_too_long_leaves_no_page_open(self):
        with mock.patch.object(browser, "SHOT_TIMEOUT", 4):
            self.assertIn("timed out", asyncio.run(browser.fetch(self.url + "/slow"))["error"])
        self.assertEqual(self.pages(), [])


class Search(unittest.TestCase):
    def test_both_engines_are_told_to_leave_explicit_results_out(self):
        urls, safe = [], [True]
        def get(url): urls.append(url); return 200, "{}"
        ws = websearch.WebSearch(get=get, sleep=lambda s: None, searxng_url="http://127.0.0.1:8888", safe=lambda: safe[0])
        ws.search("x"); safe[0] = False; ws.search("x")
        self.assertEqual([u.split("&", 1)[1] for u in urls if "8888" in u], ["format=json&safesearch=2", "format=json&safesearch=0"])
        self.assertEqual([u.rsplit("=", 1)[1] for u in urls if "duckduckgo" in u], ["1", "-2"])


class Filter(unittest.IsolatedAsyncioTestCase):
    REPLY = (b"\x81\x80\0\1\0\2\0\0\0\0\3bad\7example\0\0\1\0\1" b"\xc0\x0c\0\5\0\1\0\0\0\x3c\0\2\xc0\x10"
             b"\xc0\x0c\0\1\0\1\0\0\0\x3c\0\4\0\0\0\0")

    def test_reading_an_answer(self):
        self.assertEqual(E.dns_answers(b"ab" + self.REPLY, b"ab"), ["0.0.0.0"])
        with self.assertRaises(OSError): E.dns_answers(b"xx" + self.REPLY, b"ab")

    async def test_the_chosen_filter_answers_and_a_blocked_site_is_refused(self):
        asked = []

        async def fake(host, servers): asked.append((host, servers)); return ["0.0.0.0"]

        async def plain(host, port): return ["93.184.216.34"]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(E, "filtered_resolve", fake):
            s = E.Service(Path(d), resolve=plain); self.addCleanup(s.log.fh.close)
            b = s.ports["browser"]
            self.assertIsNone((await b.decide("bad.example", 443))[1])
            s.control({"op": "rules", "filter": "family"})
            self.assertIn("off limits", (await b.decide("bad.example", 443))[1])
            self.assertEqual(asked, [("bad.example", ("1.1.1.3", "1.0.0.3"))])
            self.assertEqual((await b.decide("localhost", 3000))[1], None)

    async def test_a_filter_that_is_silent_finds_nothing(self):
        with self.assertRaises(OSError): await E.filtered_resolve("a.example", ["127.0.0.1"])


if __name__ == "__main__":
    unittest.main()
