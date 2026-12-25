"""Browser egress boundary (#34): address policy, and the proxy refusing at connection time (fake DNS, loopback only)."""
import asyncio, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import egress as E

PUBLIC, PUBLIC6 = "93.184.216.34", "2606:4700:4700::1111"


class HostPort(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(E.parse_host_port("Example.COM.:8443", 443), ("example.com", 8443))
        self.assertEqual(E.parse_host_port("example.com", 80), ("example.com", 80))
        self.assertEqual(E.parse_host_port("[2001:db8::1]:443", 80), ("2001:db8::1", 443))
        self.assertEqual(E.parse_host_port("[::1]", 80), ("::1", 80))
        for bad in ("", "a.com:0", "a.com:70000", "a.com:x", "a b.com:1", "a.com/x:1", "u@a.com:1", "[::1]x", ":443"):
            self.assertIsNone(E.parse_host_port(bad, 80), bad)


class Judge(unittest.TestCase):
    def test_refused_addresses(self):
        ok = E.default_local_ports_ok
        for ip in ("10.0.2.2", "10.0.0.1", "192.168.1.1", "172.16.0.1", "169.254.169.254", "100.64.0.1", "0.0.0.0",
                   "224.0.0.1", "239.255.255.250", "240.0.0.1", "255.255.255.255", "192.0.2.1", "::", "fe80::1%eth0",
                   "fc00::1", "ff02::1", "::ffff:10.0.0.1", "::ffff:169.254.169.254", "64:ff9b::a00:1",
                   "2002:a00:1::1", "2001:0:a00:1::1", "2001:db8::1", "not-an-ip"):
            self.assertIsNotNone(E.judge(ip, 443, ok), ip)

    def test_allowed_addresses(self):
        for ip in (PUBLIC, PUBLIC6, "::ffff:93.184.216.34"):
            self.assertIsNone(E.judge(ip, 443, E.default_local_ports_ok), ip)

    def test_loopback_only_on_allowed_ports(self):
        ok = E.default_local_ports_ok
        self.assertIsNone(E.judge("127.0.0.1", 8000, ok))
        self.assertIsNone(E.judge("::1", 3000, ok))
        for port in (22, 80, 5700, 5762, 5763, 8888, 9222, 9223):
            self.assertIsNotNone(E.judge("127.0.0.1", port, ok), port)
        self.assertIsNotNone(E.judge("::ffff:127.0.0.1", 9222, ok))


class Wiring(unittest.TestCase):
    """The image must start Chrome behind the proxy; dropping a flag would silently reopen direct access."""
    def test_chrome_service_goes_through_the_proxy(self):
        prov = (Path(__file__).resolve().parents[2] / "scripts" / "provision.sh").read_text()
        unit = prov.split("chrome-headless.service >/dev/null", 1)[1].split("INNER_EOF", 1)[0]
        for flag in (f"--proxy-server=http://127.0.0.1:{E.PORT}", "--proxy-bypass-list=<-loopback>", "--disable-quic",
                     "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "Wants=goober-egress.service"):
            self.assertIn(flag, unit)
        egress_unit = prov.split("goober-egress.service >/dev/null", 1)[1].split("INNER_EOF", 1)[0]
        self.assertIn("/usr/local/lib/goober/egress.py", egress_unit)
        self.assertIn("systemctl enable goober-egress.service", prov)

    def test_blocked_ports_agree(self):
        import browser
        self.assertLessEqual(browser.BLOCKED_PORTS, E.LOCAL_BLOCKED_PORTS)
        self.assertIn(E.PORT, E.LOCAL_BLOCKED_PORTS)


class Proxy(unittest.IsolatedAsyncioTestCase):
    """A real proxy on loopback. Names resolve through a fake DNS; every upstream connection, whatever address the
    proxy chose, lands on one local test server, and the address it chose is recorded."""

    async def asyncSetUp(self):
        self.got, self.dialled, self.lookups = [], [], []
        self.dns = {"public.test": [PUBLIC], "mixed.test": [PUBLIC, "10.0.0.5"], "meta.test": ["169.254.169.254"],
                    "local.test": ["127.0.0.1"], "host.test": ["10.0.2.2"]}

        async def upstream(r, w):
            head = await r.readuntil(b"\r\n\r\n")
            n = next((int(h.split(b":")[1]) for h in head.split(b"\r\n") if h.lower().startswith(b"content-length:")), 0)
            body = await r.readexactly(n) if n else b""
            self.got.append(head + body)
            w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"); await w.drain(); w.close()
        self.up = await asyncio.start_server(upstream, "127.0.0.1", 0)
        up_port = self.up.sockets[0].getsockname()[1]

        async def resolve(host, port):
            self.lookups.append(host)
            if host == "rebind.test":   # public on the first answer, private on every later one
                return [PUBLIC] if self.lookups.count(host) == 1 else ["10.0.0.7"]
            if host not in self.dns: raise OSError("NXDOMAIN")
            return self.dns[host]

        async def opener(ip, port):
            self.dialled.append((ip, port))
            return await asyncio.open_connection("127.0.0.1", up_port)

        self.eg = E.Egress(resolve=resolve, opener=opener)
        self.proxy = await self.eg.serve(port=0)
        self.port = self.proxy.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        for s in (self.proxy, self.up):
            s.close(); await s.wait_closed()

    async def send(self, raw: bytes, then: bytes = b"") -> bytes:
        r, w = await asyncio.open_connection("127.0.0.1", self.port)
        w.write(raw); await w.drain()
        if then:
            line = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
            if not line.startswith(b"HTTP/1.1 200"): w.close(); return line
            w.write(then); await w.drain()
            out = line + await asyncio.wait_for(r.read(), 5)
        else:
            out = await asyncio.wait_for(r.read(), 5)
        w.close()
        return out

    async def test_connect_tunnel_to_public_host(self):
        out = await self.send(b"CONNECT public.test:443 HTTP/1.1\r\nHost: public.test:443\r\n\r\n",
                              then=b"TLS-ISH\r\n\r\n")
        self.assertTrue(out.startswith(b"HTTP/1.1 200 Connection Established"))
        self.assertTrue(out.endswith(b"ok"))
        self.assertEqual(self.dialled, [(PUBLIC, 443)])
        self.assertEqual(self.got, [b"TLS-ISH\r\n\r\n"])

    async def test_private_targets_refused_before_any_connection(self):
        for target in (b"mixed.test:443", b"meta.test:80", b"host.test:443", b"10.0.2.2:80", b"[::ffff:10.0.0.1]:443",
                       b"127.0.0.1:5700", b"local.test:9222", b"nxdomain.test:443"):
            out = await self.send(b"CONNECT " + target + b" HTTP/1.1\r\n\r\n")
            self.assertTrue(out.startswith(b"HTTP/1.1 403"), (target, out))
        self.assertEqual(self.dialled, [])
        self.assertEqual(len(self.eg.refused), 8)
        self.assertIn("non-public", self.eg.refused[0]["why"])

    async def test_dns_rebinding_cannot_swap_the_address(self):
        """The name is resolved once per connection and the checked address is the one dialled; a later private
        answer is refused on its own connection, never used for the one already checked."""
        out = await self.send(b"GET http://rebind.test/ HTTP/1.1\r\nHost: rebind.test\r\n\r\n")
        self.assertTrue(out.endswith(b"ok"))
        self.assertEqual(self.lookups, ["rebind.test"])
        self.assertEqual(self.dialled, [(PUBLIC, 80)])
        out = await self.send(b"GET http://rebind.test/ HTTP/1.1\r\nHost: rebind.test\r\n\r\n")
        self.assertTrue(out.startswith(b"HTTP/1.1 403"))
        self.assertEqual(self.dialled, [(PUBLIC, 80)])

    async def test_plain_http_is_rewritten_and_scoped_to_one_request(self):
        req = (b"POST http://public.test:8080/a/b?q=1 HTTP/1.1\r\nHost: public.test:8080\r\nProxy-Connection: keep-alive\r\n"
               b"Proxy-Authorization: x\r\nConnection: keep-alive\r\nContent-Length: 5\r\n\r\nhello"
               b"GET http://mixed.test/ HTTP/1.1\r\n\r\n")   # a second request on the same connection is never sent
        out = await self.send(req)
        self.assertTrue(out.endswith(b"ok"))
        self.assertEqual(self.dialled, [(PUBLIC, 8080)])
        sent = self.got[0]
        self.assertTrue(sent.startswith(b"POST /a/b?q=1 HTTP/1.1\r\n"))
        self.assertIn(b"Host: public.test:8080", sent)
        self.assertIn(b"Connection: close", sent)
        self.assertNotIn(b"Proxy-", sent)
        self.assertNotIn(b"keep-alive", sent)
        self.assertTrue(sent.endswith(b"\r\n\r\nhello"))
        self.assertNotIn(b"mixed.test", sent)

    async def test_query_without_path(self):
        await self.send(b"GET http://public.test?x=1 HTTP/1.1\r\nHost: public.test\r\n\r\n")
        self.assertTrue(self.got[0].startswith(b"GET /?x=1 HTTP/1.1"))

    async def test_local_dev_server_allowed(self):
        out = await self.send(b"GET http://local.test:8000/ HTTP/1.1\r\nHost: local.test:8000\r\n\r\n")
        self.assertTrue(out.endswith(b"ok"))
        self.assertEqual(self.dialled, [("127.0.0.1", 8000)])

    async def test_malformed_requests(self):
        for raw in (b"GET https://public.test/ HTTP/1.1\r\n\r\n", b"GET /relative HTTP/1.1\r\n\r\n",
                    b"GET http://user:pw@public.test/ HTTP/1.1\r\n\r\n", b"CONNECT a b:443 HTTP/1.1\r\n\r\n",
                    b"BREW coffee\r\n\r\n", b"CONNECT bad host HTTP/2\r\n\r\n"):
            out = await self.send(raw)
            self.assertTrue(out.startswith(b"HTTP/1.1 400"), (raw, out))
        self.assertEqual(self.dialled, [])

    async def test_oversized_head_is_dropped(self):
        out = await self.send(b"GET http://public.test/ HTTP/1.1\r\nX: " + b"a" * (E.MAX_HEAD + 4096) + b"\r\n\r\n")
        self.assertFalse(out.endswith(b"ok"))
        self.assertEqual(self.dialled, [])


if __name__ == "__main__":
    unittest.main()
