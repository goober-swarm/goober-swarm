"""Browser egress boundary (#34): the one door the VM's shared Chrome uses to reach any network.

Chrome runs with --proxy-server pointing here and --proxy-bypass-list=<-loopback>, so every connection it makes
(navigations, redirects, subresources, WebSockets, fetch/XHR, and whatever the CLIs do through chrome-devtools-mcp)
arrives as an HTTP proxy request. For each one we:

  1. parse the target host and port (CONNECT host:port, or an absolute http:// URL);
  2. resolve the name ONCE, here;
  3. refuse it if any answer is not a public unicast address (private, link-local, CGNAT, multicast, reserved, the
     QEMU host 10.0.2.2, IPv4-mapped/NAT64/6to4/Teredo wrappers of those), except loopback dev servers on allowed ports;
  4. connect to the exact address we checked. Chrome never resolves names itself, so DNS rebinding and
     check-then-use races have nothing to work with.

A caller can also give a list of allowed sites (#349: the command sandbox does). Then a name that is not on it is refused
before it is looked up, so not even a DNS question about it leaves the VM.

Refusals answer 403 and are kept in a short log. If this proxy is not running, Chrome reaches nothing (fail closed).
Run: python3 egress.py [--port 5763]   Standard library only.
"""
import argparse, asyncio, ipaddress, re, socket, sys, time
from collections import deque
from typing import Awaitable, Callable, Deque, Iterable, List, Optional, Tuple

PORT = 5763
# Loopback ports a page may never reach: the orchestrator UI/API, MCP, Chrome's DevTools, and this proxy.
LOCAL_BLOCKED_PORTS = {5700, 5762, 5763, 5764, 8888, 9222, 9223}   # 8888: @WEB's SearXNG (#97)
MAX_HEAD = 64 * 1024
MAX_CONNS = 128
HEAD_TIMEOUT = 30
CONNECT_TIMEOUT = 10
IDLE_TIMEOUT = 300
# Global by IANA but wrapping another address, which may be private: refuse outright.
WRAPPERS = [ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")]

Resolver = Callable[[str, int], Awaitable[List[str]]]
Opener = Callable[[str, int], Awaitable[Tuple[asyncio.StreamReader, asyncio.StreamWriter]]]


def parse_host_port(target: str, default_port: int) -> Optional[Tuple[str, int]]:
    """'example.com:443', '[2001:db8::1]:443', 'example.com' -> (host, port); None if malformed."""
    target = target.strip()
    if target.startswith("["):
        host, _, rest = target[1:].partition("]")
        if rest and not rest.startswith(":"): return None
        port_s = rest[1:] if rest else ""
    else:
        host, sep, port_s = target.rpartition(":") if target.count(":") == 1 else (target, "", "")
        if not sep: host, port_s = target, ""
    host = host.strip().rstrip(".").lower()
    if not host or len(host) > 253 or any(c in host for c in " /\\@?#%\t\r\n"): return None
    try:
        port = int(port_s) if port_s else default_port
    except ValueError:
        return None
    return (host, port) if 0 < port < 65536 else None


def judge(ip_s: str, port: int, local_ports_ok: Callable[[int], bool]) -> Optional[str]:
    """None if this address may be reached, else why not."""
    try:
        ip = ipaddress.ip_address(ip_s.split("%", 1)[0])
    except ValueError:
        return "bad address"
    if ip.version == 6 and ip.ipv4_mapped: ip = ip.ipv4_mapped
    if ip.is_loopback:
        return None if local_ports_ok(port) else f"local port {port} is off limits"
    if ip.version == 6 and any(ip in n for n in WRAPPERS): return "wrapped (NAT64/6to4/Teredo) addresses are off limits"
    if not ip.is_global or ip.is_multicast or ip.is_unspecified or ip.is_reserved or ip.is_link_local:
        return "non-public addresses are off limits"
    return None


SITE_RE = re.compile(r"(\*\.)?(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}")
SITE_PORTS = (80, 443)


def clean_site(site) -> Optional[str]:
    """A site as the allowed lists hold it: "example.com" (that name only), "*.example.com" (the names under it), or
    "*" (any public address). None if it is none of these."""
    s = site.strip().lower().rstrip(".") if isinstance(site, str) else ""
    if s == "*": return s
    if len(s) > 253 or not SITE_RE.fullmatch(s): return None
    return None if s.startswith("*.") and s.count(".") < 2 else s   # "*.com" is not a site


def site_allowed(host: str, port: int, sites: Iterable[str]) -> bool:
    """Is this host on the list? Named sites are reachable on ports 80 and 443 only."""
    sites = set(sites)
    if "*" in sites: return True
    if port not in SITE_PORTS: return False
    parts = host.split(".")
    return host in sites or any("*." + ".".join(parts[i:]) in sites for i in range(1, len(parts)))


def default_local_ports_ok(port: int) -> bool:
    return port >= 1024 and port not in LOCAL_BLOCKED_PORTS


async def system_resolve(host: str, port: int) -> List[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    out = []
    for i in infos:
        if i[4][0] not in out: out.append(i[4][0])
    return out


async def system_open(ip: str, port: int):
    return await asyncio.open_connection(ip, port)


class Egress:
    def __init__(self, resolve: Resolver = system_resolve, opener: Opener = system_open,
                 local_ports_ok: Callable[[int], bool] = default_local_ports_ok,
                 sites: Optional[Iterable[str]] = None):
        """sites: the only sites that may be reached (clean_site's form); None: every public address."""
        self.sites = None if sites is None else frozenset(sites)
        self.resolve, self.opener, self.local_ports_ok = resolve, opener, local_ports_ok
        self.refused: Deque[dict] = deque(maxlen=200)
        self.sem = asyncio.Semaphore(MAX_CONNS)

    async def decide(self, host: str, port: int) -> Tuple[Optional[str], Optional[str]]:
        """(address to connect to, None) or (None, reason). Every answer must pass, or none is used."""
        if self.sites is not None and not site_allowed(host, port, self.sites):
            return None, "not on the list of allowed sites"
        try:
            ips = await asyncio.wait_for(self.resolve(host, port), CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError, UnicodeError):
            return None, f"cannot resolve {host}"
        if not ips: return None, f"cannot resolve {host}"
        for ip in ips:
            if why := judge(ip, port, self.local_ports_ok): return None, why
        return ips[0], None

    def _refuse(self, host: str, port: int, why: str):
        self.refused.append({"ts": time.time(), "host": host[:200], "port": port, "why": why})

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        async with self.sem:
            try:
                await self._handle(reader, writer)
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError):
                pass
            finally:
                writer.close()

    async def _handle(self, reader, writer):
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_TIMEOUT)
        if len(head) > MAX_HEAD: return await self._reply(writer, 431, "request head too large")
        lines = head.decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3 or not parts[2].startswith("HTTP/1."): return await self._reply(writer, 400, "bad request")
        method, target, version = parts
        if method == "CONNECT":
            hp = parse_host_port(target, 443)
            rest = b""
        else:
            if not target.lower().startswith("http://"): return await self._reply(writer, 400, "only http:// and CONNECT")
            after = target[7:]
            authority, slash, path = after.partition("/")
            authority, q, query = authority.partition("?")
            path = "/" + path if slash else "/"
            if q: path = "/?" + query if not slash else path
            if "@" in authority: return await self._reply(writer, 400, "credentials in URLs are refused")
            hp = parse_host_port(authority, 80)
            keep = [h for h in lines[1:] if h and not h.lower().startswith(("proxy-", "connection:", "keep-alive:"))]
            rest = (f"{method} {path} {version}\r\n" + "\r\n".join(keep + ["Connection: close"]) + "\r\n\r\n").encode("latin-1")
        if not hp: return await self._reply(writer, 400, "bad host")
        host, port = hp
        ip, why = await self.decide(host, port)
        if why:
            self._refuse(host, port, why)
            return await self._reply(writer, 403, f"blocked by the Goober egress boundary: {host}:{port}: {why}")
        try:
            up_r, up_w = await asyncio.wait_for(self.opener(ip, port), CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError):
            return await self._reply(writer, 502, f"cannot connect to {host}:{port}")
        try:
            if method == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n"); await writer.drain()
                await asyncio.gather(_pipe(reader, up_w), _pipe(up_r, writer))
            else:   # one request per connection: its body (if any), then only the response flows back
                up_w.write(rest); await up_w.drain()
                body = await self._send_body(lines, reader, up_w)
                await asyncio.gather(body, _pipe(up_r, writer)) if body else await _pipe(up_r, writer)
        finally:
            up_w.close()

    @staticmethod
    async def _send_body(lines, reader, up_w):
        """Forward exactly Content-Length bytes now; a chunked body is streamed alongside the response (returned)."""
        hdr = {k.strip().lower(): v.strip() for k, _, v in (h.partition(":") for h in lines[1:] if h)}
        if "chunked" in hdr.get("transfer-encoding", "").lower(): return _pipe(reader, up_w)
        n = int(hdr.get("content-length", "0") or 0)
        if n < 0: raise ValueError("bad content-length")
        while n > 0:
            chunk = await asyncio.wait_for(reader.read(min(n, 65536)), IDLE_TIMEOUT)
            if not chunk: break
            up_w.write(chunk); await up_w.drain(); n -= len(chunk)
        return None

    @staticmethod
    async def _reply(writer, code: int, text: str):
        reason = {400: "Bad Request", 403: "Forbidden", 431: "Request Header Fields Too Large", 502: "Bad Gateway"}[code]
        body = (text + "\n").encode()
        writer.write(f"HTTP/1.1 {code} {reason}\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
                     f"Connection: close\r\n\r\n".encode() + body)
        await writer.drain()

    async def serve(self, port: int = PORT, host: str = "127.0.0.1"):
        return await asyncio.start_server(self.handle, host, port, limit=MAX_HEAD + 1024)


async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter):
    try:
        while data := await asyncio.wait_for(src.read(65536), IDLE_TIMEOUT):
            dst.write(data); await dst.drain()
    except (OSError, asyncio.TimeoutError):
        pass
    finally:
        try:
            if dst.can_write_eof(): dst.write_eof()
        except OSError:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="Goober Swarm browser egress proxy")
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args(argv)

    async def run():
        server = await Egress().serve(a.port)
        print(f"egress: listening on 127.0.0.1:{a.port}", file=sys.stderr, flush=True)
        async with server: await server.serve_forever()
    asyncio.run(run())


if __name__ == "__main__":
    main()
