"""What the VM may connect to (#347) and the log of it (#348): the proxy's rules, the other ports, and the web app's side.
The firewall itself needs root and a kernel: check_network.py tries it in the VM."""
import asyncio, json, os, re, ssl, struct, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import egress as E, network, protocol, tailscale

ROOT = Path(__file__).resolve().parents[2]
PUBLIC = "93.184.216.34"


def hello(name: str) -> bytes:
    """A real ClientHello, as OpenSSL writes it."""
    out = ssl.MemoryBIO()
    s = ssl.create_default_context().wrap_bio(ssl.MemoryBIO(), out, server_hostname=name)
    try: s.do_handshake()
    except ssl.SSLWantReadError: pass
    return out.read()


def question(name: str, qtype: int = 1) -> bytes:
    return b"\x12\x34" + struct.pack(">HHHHH", 0x100, 1, 0, 0, 0) + b"".join(
        bytes([len(x)]) + x.encode() for x in name.split(".")) + b"\0" + struct.pack(">HH", qtype, 1)


class Service(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._t = tempfile.TemporaryDirectory(); self.addCleanup(self._t.cleanup)
        self.dir, self.lookups, self.dialled = Path(self._t.name), [], []

        async def upstream(r, w):
            await r.read(1); w.write(b"hi"); await w.drain(); w.close()
        self.up = await asyncio.start_server(upstream, "127.0.0.1", 0)
        port = self.up.sockets[0].getsockname()[1]
        self.answers = {}

        async def resolve(host, p):
            self.lookups.append(host)
            literal = {"localhost": "127.0.0.1"}.get(host, host)
            return self.answers.get(host) or [literal if literal[0].isdigit() else PUBLIC]

        async def opener(ip, p): self.dialled.append((ip, p)); return await asyncio.open_connection("127.0.0.1", port)
        self.s = E.Service(self.dir / "state", os.getuid(), resolve, opener)
        self.sock = str(self.dir / "c.sock")
        self.ports = await self.s.serve(self.sock, {k: 0 for k in ("browser", "swarm", "command", "plain", "dns")})

    async def asyncTearDown(self):
        for x in (*self.s.servers, self.up): x.close()

    async def send(self, port: str, raw: bytes) -> bytes:
        r, w = await asyncio.open_connection("127.0.0.1", self.ports[port])
        w.write(raw); await w.drain()
        try: return await asyncio.wait_for(r.read(100), 5)
        except ConnectionResetError: return b""
        finally: w.close()

    async def connect(self, port: str, target: str, auth: str = "") -> int:
        return int((await self.send(port, f"CONNECT {target} HTTP/1.1\r\n{auth}\r\n".encode())).split()[1])

    def ask(self, **m): return asyncio.to_thread(E.ask_service, m, self.sock)

    async def test_the_swarm_reaches_listed_sites_only(self):
        self.assertEqual(await self.connect("swarm", "github.com:443"), 200)
        for bad in ("evil.example:443", "github.com:22", "github.com.evil.example:443", f"{PUBLIC}:443", "127.0.0.1:3000"):
            self.assertEqual(await self.connect("swarm", bad), 403, bad)
        self.assertEqual(self.lookups, ["github.com"])      # a refused name isn't even looked up
        await self.ask(op="rules", mode="open")
        self.assertEqual(await self.connect("swarm", "evil.example:443"), 200)
        self.assertEqual(await self.connect("swarm", "evil.example:8443"), 403)

    async def test_private_addresses_are_refused_even_when_listed_or_open(self):
        self.answers = {"github.com": ["10.0.2.2"], "x.example": ["127.0.0.1"]}
        await self.ask(op="rules", mode="open")
        for port, target in (("swarm", "github.com:443"), ("browser", "github.com:443"), ("command", "github.com:443"),
                             ("browser", "x.example:80"), ("swarm", "192.168.1.1:80")):
            self.assertEqual(await self.connect(port, target), 403, (port, target))
        self.assertEqual(self.dialled, [])

    async def test_the_browser_has_its_own_rule(self):
        self.assertEqual(await self.connect("browser", "evil.example:443"), 200)
        self.assertEqual(await self.connect("browser", "evil.example:25"), 403)
        self.assertEqual(await self.connect("browser", "localhost:3000"), 200)      # a dev server
        self.assertEqual(await self.connect("browser", "localhost:5700"), 403)
        await self.ask(op="rules", browse="listed")
        self.assertEqual(await self.connect("browser", "evil.example:443"), 403)
        self.assertEqual(await self.connect("browser", "localhost:3000"), 200)

    async def test_programs_that_ignore_the_proxy(self):
        self.assertEqual(await self.send("plain", hello("github.com")), b"hi")
        self.assertEqual(await self.send("plain", b"GET / HTTP/1.1\r\nHost: github.com\r\n\r\n"), b"hi")
        self.assertEqual(self.dialled, [(PUBLIC, 443), (PUBLIC, 80)])
        for raw in (hello("evil.example"), b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n", b"SSH-2.0-x\r\n\r\n",
                    b"GET / HTTP/1.1\r\nHost: github.com\r\nHost: evil.example\r\n\r\n", b"\x00\x01"):
            self.assertEqual(await self.send("plain", raw), b"", raw[:40])
        self.assertEqual(len(self.dialled), 2)

    async def test_a_client_hello_in_pieces(self):
        raw = hello("github.com"); body = raw[5:]
        parts = [body[:60], body[60:]]
        split = b"".join(raw[:3] + struct.pack(">H", len(p)) + p for p in parts)
        self.assertEqual(await self.send("plain", split), b"hi")
        for cut in range(0, len(body), 7): self.assertIn(E.server_name(body[:cut]), ("", "github.com"))

    async def test_names_are_answered_here(self):
        a = self.s.dns(question("github.com"))
        self.assertEqual((a[3] & 15, a[-4:]), (0, bytes([198, 18, 0, 1])))
        self.assertEqual(self.s.dns(question("github.com", 28))[6:8], b"\0\0")       # no IPv6 address, but the name exists
        self.assertEqual(self.s.dns(question("secret-data.evil.example"))[3] & 15, 3)
        self.assertIsNone(self.s.dns(b"\0" * 5))
        self.assertEqual(self.lookups, [])

    async def test_a_refused_site_is_asked_about_until_it_is_answered(self):
        auth = "Proxy-Authorization: Basic dGFzay0xfkRFUlB+Y2xpOng=\r\n"            # task-1~DERP~cli:x
        await self.connect("swarm", "new.example:443", auth); await self.connect("swarm", "new.example:443")
        await self.connect("swarm", f"{PUBLIC}:443")                                 # an address is no question for a person
        [q] = (await self.ask(op="status"))["asked"]
        self.assertEqual((q["host"], q["who"], q["n"]), ("new.example", "task-1~DERP~cli", 2))
        await self.ask(op="once", host="new.example")
        self.assertEqual(await self.connect("swarm", "new.example:443"), 200)
        self.s.once["new.example"] = time.time() - 1
        self.assertEqual(await self.connect("swarm", "new.example:443"), 403)
        out = await self.ask(op="rules", denied=["new.example"])
        self.assertEqual(out["asked"], [])
        await self.connect("swarm", "new.example:443")
        self.assertEqual((await self.ask(op="status"))["asked"], [])

    async def test_every_connection_is_one_line_without_a_path(self):
        auth = "Proxy-Authorization: Basic dGFzay0xfkRFUlB+Y2xpOng=\r\n"
        await self.send("swarm", f"GET http://github.com/secret?token=abc HTTP/1.1\r\nHost: github.com\r\n{auth}\r\n".encode())
        await self.connect("swarm", "evil.example:443", auth)
        await self.connect("browser", "page.example:443")
        await asyncio.sleep(0.1)
        rows = (await self.ask(op="log", task="task-1"))["log"]
        self.assertEqual([(r["host"], r["ok"], r["who"]) for r in rows],
                         [("evil.example", False, "task-1~DERP~cli"), ("github.com", True, "task-1~DERP~cli")])
        self.assertEqual((rows[1]["ip"], rows[1]["down"]), (PUBLIC, 2)); self.assertGreater(rows[1]["up"], 0)
        text = (self.dir / "state" / "connections.jsonl").read_text()
        self.assertNotIn("secret", text); self.assertNotIn("token", text)

    async def test_the_browser_works_for_whoever_asked(self):
        await self.ask(op="browsing", id="1", who="task-1~DERP~fetch", on=True)
        await self.connect("browser", "page.example:443")
        await self.ask(op="browsing", id="1", on=False)
        await self.connect("browser", "later.example:443")
        await asyncio.sleep(0.1)
        self.assertEqual({r["host"]: r["who"] for r in (await self.ask(op="log"))["log"]},
                         {"page.example": "task-1~DERP~fetch", "later.example": ""})

    async def test_only_one_user_sets_the_rules_and_bad_ones_change_nothing(self):
        for bad in ({"op": "rules", "sites": ["not a site"]}, {"op": "nope"}, {"op": "once", "host": "*"}):
            with self.assertRaises(ValueError): await self.ask(**bad)
        self.assertIn("github.com", self.s.rules["sites"])
        self.s.client_uid = os.getuid() + 1
        with self.assertRaises((OSError, ValueError, KeyError)):
            (await self.ask(op="status"))["mode"]

    async def test_rules_and_log_survive_a_restart(self):
        await self.ask(op="rules", mode="open", sites=["a.example"], denied=["b.example"])
        again = E.Service(self.dir / "state")
        self.assertEqual(again.rules, {"mode": "open", "browse": "open", "filter": "off", "sites": ["a.example"], "denied": ["b.example"]})

    def test_the_log_has_a_limit(self):
        with mock.patch.object(E, "LOG_BYTES", 300), mock.patch.object(E, "LOG_FILES", 3):
            log = E.Log(self.dir / "log")
            for i in range(60): log.write({"t": i, "who": "x", "host": "a.example"})
            self.assertEqual(len(list((self.dir / "log").iterdir())), 3)
            rows = log.read(1000)
        self.assertEqual([r["t"] for r in rows], sorted((r["t"] for r in rows), reverse=True)); self.assertEqual(rows[0]["t"], 59)


class Rules(unittest.TestCase):
    def test_the_built_in_list_is_clean(self):
        self.assertTrue(all(E.clean_site(s) == s for s in E.BASE_SITES))
        self.assertEqual(len(set(E.BASE_SITES)), len(E.BASE_SITES))

    def net(self, answer=None, **settings):
        self.sent = []

        def ask(m):
            self.sent.append(m)
            if isinstance(answer, Exception): raise answer
            return {**n.rules(), "mode": "?", "asked": []}
        s = {**protocol.DEFAULT_SETTINGS, **settings}
        n = network.Network(lambda: s, ask)
        return n

    def test_the_settings_become_the_proxys_rules(self):
        r = self.net(net_sites=["mine.example"], searxng_url="https://search.example/x").rules()
        self.assertEqual((r["mode"], r["browse"]), ("listed", "open"))
        self.assertLessEqual({"mine.example", "search.example", "github.com"}, set(r["sites"]))
        self.assertNotIn("pypi.org", r["sites"])
        self.assertIn("pypi.org", self.net(sandbox=False).rules()["sites"])      # commands run as the VM's user then

    def test_an_old_vm_has_no_proxy_to_talk_to(self):
        n = self.net(FileNotFoundError())
        self.assertFalse(n.sync()); self.assertEqual((n.env("t~G~cli"), n.asked), ({}, []))

    def test_rules_are_sent_and_turns_are_named(self):
        n = self.net()
        self.assertTrue(n.sync()); self.assertEqual([m["op"] for m in self.sent], ["status", "rules"])
        self.assertEqual(n.env("t~G~cli")["HTTPS_PROXY"], "http://t~G~cli:x@127.0.0.1:5767")

    def test_a_refused_command_asks_the_person_too(self):                       # #358
        n = self.net(net_denied=["no.example"], run_sites=["*.ok.example"])
        n.command_blocked(["new.example:443", "new.example:22", "203.0.113.9:443", "a.ok.example:443", "no.example:443", "x y:443"], "task-1~DERP~run")
        [q] = n.asked
        self.assertEqual((q["host"], q["who"], q["by"], q["n"]), ("new.example", "task-1~DERP~run", "command", 1))
        n.sync(); self.assertEqual([a["host"] for a in n.asked], ["new.example"], "the proxy's answer doesn't drop it")
        self.sent.clear(); n.once("new.example")
        self.assertEqual((n.asked, n.command_sites()), ([], ["*.ok.example", "new.example"]))
        self.assertNotIn("once", [m["op"] for m in self.sent], "the VM's other programs weren't refused, so they aren't allowed")
        n._hour["new.example"] = time.time() - 1; self.assertEqual(n.command_sites(), ["*.ok.example"])
        n.command_blocked([f"s{i}.example:443" for i in range(80)], "t~D~run"); self.assertEqual(len(n.asked), network.MAX_ASKED)

    def test_a_swarm_from_before_keeps_every_site_and_is_asked(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(protocol, "STATE_FILE", Path(d) / "s.json") as f:
            load = protocol.SwarmOrchestrator._load_settings
            self.assertEqual((load()["net_mode"], load()["net_ask"]), ("listed", False))
            f.write_text(json.dumps({"sandbox": True, "sandbox_ask": False}))
            self.assertEqual((load()["net_mode"], load()["net_ask"]), ("open", True))

    def test_tailscale_goes_through_the_helper(self):
        p = tailscale._done(("status",), '{"a": 1}\n\n0\n')
        self.assertEqual((p.returncode, json.loads(p.stdout)), (0, {"a": 1}))
        self.assertEqual(tailscale._done(("up",), "no\n\n1\n").returncode, 1)


class Image(unittest.TestCase):
    def setUp(self):
        self.provision = (ROOT / "scripts/provision.sh").read_text()
        self.firewall = (ROOT / "scripts/goober-firewall.sh").read_text()

    def unit(self, name): return self.provision.split(f"{name}.service >/dev/null", 1)[1].split("INNER_EOF", 1)[0]

    def test_nothing_runs_without_the_firewall(self):
        for name in ("goober-egress", "goober-task", "chrome-headless", "ai-orchestrator"):
            self.assertRegex(self.unit(name), r"(?m)^Requires=.*goober-firewall\.service", name)
        self.assertIn("systemctl enable goober-firewall.service", self.provision)
        self.assertIn("tcp dport 5768", self.firewall)

    def test_ports_agree(self):
        for port in (E.DNS_PORT, E.PLAIN_PORT): self.assertIn(f"redirect to :{port}", self.firewall)
        self.assertEqual(E.COMMAND_PORT, 5768)
        self.assertIn(f"HTTPS_PROXY=http://127.0.0.1:{E.SWARM_PORT}", self.unit("ai-orchestrator"))
        shot = (ROOT / "orchestrator/shot.js").read_text()
        for port in (E.PORT, E.DNS_PORT, E.PLAIN_PORT, E.SWARM_PORT, E.COMMAND_PORT):
            self.assertIn(port, E.LOCAL_BLOCKED_PORTS); self.assertIn(str(port), shot)

    def test_aiuser_does_not_control_tailscale(self):
        self.assertNotIn("--operator", (ROOT / "scripts/provision-os.sh").read_text())
        words = set(re.findall(r"(?m)^  (\w+)\) +tailscale ", self.provision))
        self.assertEqual(words, {"status", "up", "down", "logout"})


if __name__ == "__main__":
    unittest.main()
