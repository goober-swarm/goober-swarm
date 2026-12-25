"""The VM's one way out (#34, #347, #348): everything Goobers do on the network goes through this proxy.

The firewall (scripts/goober-firewall.nft) refuses every other connection from the users that run Goober work, so if this
isn't running, nothing gets out. It listens on loopback, one port per kind of traffic, and each has its own rule:

  5763  the VM's Chrome (goober_fetch, goober_shot): any public site, or only the listed ones; plus local dev servers
  5767  the AI CLIs, git and the orchestrator, which find it through HTTPS_PROXY: the listed sites
  5766  the same traffic from programs that ignore HTTPS_PROXY: the firewall turns their connections here, and the site's
        name is read from the start of the connection (TLS server name, or the HTTP Host header)
  5765  DNS for those programs. It never asks anyone: a listed name gets a made-up address, another "no such name"
  5768  the command sandbox (task_runner.py), which has checked its own list per command

For each connection we resolve the name ONCE, here; refuse it if any answer is not a public unicast address (private,
link-local, CGNAT, multicast, reserved, the QEMU host 10.0.2.2, IPv4-mapped/NAT64/6to4/Teredo wrappers of those); and
connect to the exact address we checked, so DNS rebinding and check-then-use races have nothing to work with. A name that
is not on the list is refused before it is looked up, so not even a DNS question about it leaves the VM.

Every connection, allowed or refused, is one line in a log only this service's user can write: time, site, address, port,
bytes, and the task and Goober that say they made it. Never a page, a path or a full URL. The orchestrator sets the rules
and reads the log over a Unix socket. Run: python3 egress.py [--port 5763]   Standard library only.
"""
import argparse, asyncio, base64, ipaddress, json, os, pwd, re, signal, socket, struct, sys, time
from collections import deque
from pathlib import Path
from typing import Awaitable, Callable, Deque, Dict, Iterable, List, Optional, Tuple

PORT = 5763
DNS_PORT, PLAIN_PORT, SWARM_PORT, COMMAND_PORT = 5765, 5766, 5767, 5768
CONTROL = os.environ.get("GOOBER_EGRESS_SOCKET", "/run/goober-egress/control.sock")
# Loopback ports a page may never reach: the orchestrator UI/API, MCP, Chrome's DevTools, and this proxy.
LOCAL_BLOCKED_PORTS = {5700, 5762, 5763, 5764, 5765, 5766, 5767, 5768, 8888, 9222, 9223}   # 8888: @WEB's SearXNG (#97)
MAX_HEAD = 64 * 1024
MAX_CONNS = 128
HEAD_TIMEOUT = 30
CONNECT_TIMEOUT = 10
IDLE_TIMEOUT = 300
# Global by IANA but wrapping another address, which may be private: refuse outright.
WRAPPERS = [ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")]

# What the AI CLIs, git and the orchestrator need. The person adds more in Settings; a refused site shows up as a question.
BASE_SITES = (
    # GitHub, and the releases the update check reads
    "github.com", "api.github.com", "codeload.github.com", "uploads.github.com", "objects.githubusercontent.com",
    "raw.githubusercontent.com", "release-assets.githubusercontent.com", "goober.supernihil.party",
    # OpenAI (Codex)
    "chatgpt.com", "ab.chatgpt.com", "api.openai.com", "auth.openai.com",
    # OpenCode, Kilo, and the model list they read
    "opencode.ai", "models.dev", "api.kilo.ai", "kilo.ai", "app.kilo.ai", "api.kilocode.ai",
    # model providers behind an API key
    "openrouter.ai", "api.groq.com", "api.z.ai", "api.cloudflare.com", "generativelanguage.googleapis.com",
    "api.cerebras.ai", "api.mistral.ai", "codestral.mistral.ai", "console.mistral.ai", "api.venice.ai",
    # Google (Antigravity)
    "accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com", "cloudcode-pa.googleapis.com",
    "daily-cloudcode-pa.googleapis.com", "antigravity.google", "antigravity-unleash.goog",
    # GitHub Copilot, xAI, Anthropic, Amp, Atlassian, Kiro
    "*.githubcopilot.com", "copilot-proxy.githubusercontent.com", "api.x.ai", "auth.x.ai", "accounts.x.ai", "cli-chat-proxy.grok.com",
    "api.anthropic.com", "claude.ai", "platform.claude.com", "console.anthropic.com", "ampcode.com",
    "api.atlassian.com", "auth.atlassian.com", "as.atlassian.com", "mcp.atlassian.com",
    "cli.kiro.dev", "app.kiro.dev", "prod.us-east-1.auth.desktop.kiro.dev", "q.us-east-1.amazonaws.com",
    "codewhisperer.us-east-1.amazonaws.com", "oidc.us-east-1.amazonaws.com",
    # Telegram, when the person connects it
    "api.telegram.org",
    # the browser-less search fallback
    "html.duckduckgo.com", "lite.duckduckgo.com",
)
FAKE_IP = "198.18.0.1"             # what DNS_PORT answers for a listed name (RFC 2544 test range: never a real site)
LOG_BYTES, LOG_FILES, LOG_DAYS = 20 * 1024 * 1024, 10, 90
ONCE_SECONDS = 3600                # how long "allow once" lasts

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


# A person can choose a resolver that knows bad sites (#350): Cloudflare's for families. It answers 0.0.0.0 for them.
FILTERS = {"malware": ("1.1.1.2", "1.0.0.2"), "family": ("1.1.1.3", "1.0.0.3")}


def dns_answers(reply: bytes, qid: bytes) -> List[str]:
    """The addresses in a DNS reply (A and AAAA records)."""
    if reply[:2] != qid: raise OSError("not our answer")
    if reply[3] & 15 not in (0, 3): raise OSError("the filtering resolver failed")
    count, i, out = struct.unpack(">H", reply[6:8])[0], 12, []
    def skip(i):
        while n := reply[i]:
            if n >= 0xC0: return i + 2
            i += n + 1
        return i + 1
    i = skip(i) + 4
    for _ in range(count):
        i = skip(i)
        kind, _c, _t, n = struct.unpack(">HHIH", reply[i:i + 10])
        i += 10
        if kind == 1 and n == 4: out.append(socket.inet_ntop(socket.AF_INET, reply[i:i + 4]))
        elif kind == 28 and n == 16: out.append(socket.inet_ntop(socket.AF_INET6, reply[i:i + 16]))
        i += n
    return out


async def filtered_resolve(host: str, servers: Iterable[str]) -> List[str]:
    """Look a name up at a filtering resolver. If it can't be asked, the name isn't found: never the unfiltered answer."""
    query = b"".join(bytes([len(x)]) + x.encode("ascii") for x in host.split(".")) + b"\0"
    loop = asyncio.get_running_loop()
    for server in servers:
        out = []
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.setblocking(False)
                s.connect((server, 53))
                for qtype in (1, 28):
                    qid = os.urandom(2)
                    await loop.sock_sendall(s, qid + struct.pack(">HHHHH", 0x100, 1, 0, 0, 0) + query + struct.pack(">HH", qtype, 1))
                    out += dns_answers(await asyncio.wait_for(loop.sock_recv(s, 4096), 3), qid)
            return out
        except (OSError, asyncio.TimeoutError, IndexError, struct.error): continue
    raise OSError("the filtering resolver didn't answer")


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
        self.log: Callable[[dict], None] = lambda rec: None
        self.kind = "browser"
        self.whose: Callable[[], str] = lambda: ""        # who to name for a connection that doesn't say
        self.active: Dict[int, dict] = {}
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

    def _refuse(self, host: str, port: int, why: str, who: str = ""):
        self.refused.append({"ts": time.time(), "host": host[:200], "port": port, "why": why})
        self.log({"t": round(time.time(), 1), "by": self.kind, "who": who, "host": host[:200], "port": port, "ok": False, "why": why})

    def _begin(self, host: str, port: int, ip: str, who: str) -> dict:
        rec = {"t": round(time.time(), 1), "by": self.kind, "who": who, "host": host[:200], "ip": ip, "port": port, "ok": True,
               "up": 0, "down": 0}
        self.active[id(rec)] = rec
        return rec

    def _end(self, rec: dict):
        if self.active.pop(id(rec), None): self.log({**rec, "s": round(time.time() - rec["t"], 1)})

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
        who = who_from(lines[1:]) or self.whose()
        ip, why = await self.decide(host, port)
        if why:
            self._refuse(host, port, why, who)
            return await self._reply(writer, 403, f"blocked by the Goober egress boundary: {host}:{port}: {why}")
        try:
            up_r, up_w = await asyncio.wait_for(self.opener(ip, port), CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError):
            return await self._reply(writer, 502, f"cannot connect to {host}:{port}")
        rec = self._begin(host, port, ip, who)
        try:
            if method == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n"); await writer.drain()
                await asyncio.gather(_pipe(reader, up_w, rec, "up"), _pipe(up_r, writer, rec, "down"))
            else:   # one request per connection: its body (if any), then only the response flows back
                up_w.write(rest); await up_w.drain()
                rec["up"] += len(rest)
                body = await self._send_body(lines, reader, up_w, rec)
                await asyncio.gather(body, _pipe(up_r, writer, rec, "down")) if body else await _pipe(up_r, writer, rec, "down")
        finally:
            up_w.close()
            self._end(rec)

    @staticmethod
    async def _send_body(lines, reader, up_w, rec):
        """Forward exactly Content-Length bytes now; a chunked body is streamed alongside the response (returned)."""
        hdr = {k.strip().lower(): v.strip() for k, _, v in (h.partition(":") for h in lines[1:] if h)}
        if "chunked" in hdr.get("transfer-encoding", "").lower(): return _pipe(reader, up_w, rec, "up")
        n = int(hdr.get("content-length", "0") or 0)
        if n < 0: raise ValueError("bad content-length")
        while n > 0:
            chunk = await asyncio.wait_for(reader.read(min(n, 65536)), IDLE_TIMEOUT)
            if not chunk: break
            up_w.write(chunk); await up_w.drain(); n -= len(chunk); rec["up"] += len(chunk)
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


async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter, rec: Optional[dict] = None, way: str = ""):
    try:
        while data := await asyncio.wait_for(src.read(65536), IDLE_TIMEOUT):
            if rec is not None: rec[way] += len(data)
            dst.write(data); await dst.drain()
    except (OSError, asyncio.TimeoutError):
        pass
    finally:
        try:
            if dst.can_write_eof(): dst.write_eof()
        except OSError:
            pass


def tag(task: str = "", goober: str = "", tool: str = "") -> str:
    """Who a connection is for, as one word: "task~GOOBER~tool". It is a claim, for reading the log, not a permission."""
    return "~".join(re.sub(r"[^\w.-]", "", x)[:60] for x in (task, goober, tool)).rstrip("~")


def who_from(headers: List[str]) -> str:
    """The tag in a proxy request: the user name in HTTPS_PROXY=http://TAG:x@127.0.0.1:5767."""
    for h in headers:
        k, _, v = h.partition(":")
        if k.strip().lower() != "proxy-authorization": continue
        try: user = base64.b64decode(v.strip().split(" ", 1)[1]).decode().split(":", 1)[0]
        except (IndexError, ValueError): return ""
        return tag(*user.split("~")[:3])
    return ""


def is_for(rec: dict, task: str) -> bool:
    """Whether a record names this task (the browser's can name several, with commas)."""
    return any(w.split("~")[0] == task for w in str(rec.get("who", "")).split(","))


class Upstream(Egress):
    """The command sandbox's proxy: it checks one command's own list, then hands the connection to COMMAND_PORT, which
    looks the name up, refuses private addresses and writes the log."""

    def __init__(self, sites: Iterable[str], who: str = "", port: int = COMMAND_PORT):
        super().__init__(local_ports_ok=lambda p: False, sites=sites)
        self.who, self.port, self.opener = who, port, self._through

    async def decide(self, host: str, port: int) -> Tuple[Optional[str], Optional[str]]:
        if not site_allowed(host, port, self.sites): return None, "not on the list of allowed sites"
        return host, None

    async def _through(self, host: str, port: int):
        r, w = await asyncio.open_connection("127.0.0.1", self.port, limit=MAX_HEAD)
        auth = base64.b64encode(f"{self.who}:x".encode()).decode()
        at = f"[{host}]" if ":" in host else host
        w.write(f"CONNECT {at}:{port} HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n\r\n".encode()); await w.drain()
        head = await r.readuntil(b"\r\n\r\n")
        if b" 200 " not in head.split(b"\r\n", 1)[0]:
            w.close()
            raise OSError("refused by the VM's proxy")
        return r, w


# ---------------------------------------------------------------- the service: rules, log, and the other ports
class Log:
    """Append-only JSON lines in the service's own folder, in files of LOG_BYTES, the newest LOG_FILES for LOG_DAYS."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.file = self.folder / "connections.jsonl"
        self.fh = open(self.file, "ab", buffering=0)

    def write(self, rec: dict):
        try:
            self.fh.write(json.dumps(rec, separators=(",", ":")).encode() + b"\n")
            if self.fh.tell() > LOG_BYTES: self.rotate()
        except OSError as e:
            print(f"egress: cannot write the log: {e}", file=sys.stderr, flush=True)

    def rotate(self):
        self.fh.close()
        self.file.rename(self.folder / f"connections-{time.time_ns()}.jsonl")
        self.fh = open(self.file, "ab", buffering=0)
        self.tidy()

    def tidy(self):
        for i, f in enumerate(self.old()):
            if i >= LOG_FILES - 1 or f.stat().st_mtime < time.time() - LOG_DAYS * 86400: f.unlink()

    def old(self) -> List[Path]:
        return sorted(self.folder.glob("connections-*.jsonl"), reverse=True)

    def read(self, limit: int = 500, task: str = "", before: float = 0) -> List[dict]:
        """The newest records first."""
        out = []
        for f in [self.file, *self.old()]:
            for ln in reversed(f.read_bytes().splitlines()):
                try: rec = json.loads(ln)
                except ValueError: continue
                if before and rec.get("t", 0) >= before: continue
                if task and not is_for(rec, task): continue
                out.append(rec)
                if len(out) >= limit: return out
        return out


class Service:
    """Every listener, one set of rules. Without rules from the orchestrator only BASE_SITES are reachable."""

    def __init__(self, state: Path, client_uid: int = -1, resolve: Resolver = system_resolve, opener: Opener = system_open):
        self.state, self.client_uid = Path(state), client_uid
        self.log = Log(self.state)
        self.log.tidy()
        self.rules = {"mode": "listed", "browse": "open", "filter": "off", "sites": list(BASE_SITES), "denied": []}
        plain_resolve = resolve

        async def resolve(host: str, port: int) -> List[str]:
            servers = FILTERS.get(self.rules["filter"])
            return await (filtered_resolve(host, servers) if servers and _is_name(host) else plain_resolve(host, port))
        try: self.rules.update(self.clean(json.loads((self.state / "rules.json").read_text())))
        except (OSError, ValueError): pass
        self.once: Dict[str, float] = {}
        self.asked: Dict[str, dict] = {}       # refused sites the person can be asked about
        self.browsing: Dict[str, str] = {}     # pages the browser is opening now: id -> tag
        self.ports: Dict[str, Egress] = {}
        for kind in ("browser", "swarm", "command"):
            e = Egress(resolve, opener, default_local_ports_ok if kind == "browser" else lambda p: False)
            e.kind = kind
            e.log = self.record
            if kind == "browser": e.whose = lambda: ",".join(sorted(set(self.browsing.values())))[:200]
            e.decide = lambda host, port, e=e: self.decide(e, host, port)
            self.ports[kind] = e

    @staticmethod
    def clean(r: dict) -> dict:
        out = {}
        if r.get("mode") in ("listed", "open"): out["mode"] = r["mode"]
        if r.get("browse") in ("listed", "open"): out["browse"] = r["browse"]
        if r.get("filter") in ("off", *FILTERS): out["filter"] = r["filter"]
        for k in ("sites", "denied"):
            if isinstance(r.get(k), list):
                sites = [clean_site(x) for x in r[k][:2000]]
                if None in sites: raise ValueError(f"bad {k}")
                out[k] = sites
        return out

    def listed(self, host: str, port: int = 443) -> bool:
        if self.once.get(host, 0) > time.time() and port in SITE_PORTS: return True
        return site_allowed(host, port, self.rules["sites"])

    def may(self, kind: str, host: str, port: int) -> Optional[str]:
        """None if this kind of traffic may go to this public site, else why not."""
        if kind == "command": return None      # its own list was checked in the sandbox
        if port not in SITE_PORTS: return f"port {port} is off limits (only 80 and 443)"
        if self.rules["browse" if kind == "browser" else "mode"] == "open" or self.listed(host, port): return None
        return "not on the list of allowed sites"

    async def decide(self, e: Egress, host: str, port: int) -> Tuple[Optional[str], Optional[str]]:
        local = e.kind == "browser" and (host == "localhost" or host.startswith("127.") or host == "::1")
        if not local and (why := self.may(e.kind, host, port)): return None, why
        ip, why = await Egress.decide(e, host, port)
        if ip and not local and ipaddress.ip_address(ip.split("%", 1)[0]).is_loopback:
            return None, "non-public addresses are off limits"      # a public name that points at this machine
        return ip, why

    def record(self, rec: dict):
        self.log.write(rec)
        if not rec["ok"] and rec["why"].startswith("not on the list"): self.ask(rec["host"], rec["by"], rec["who"])

    def ask(self, host: str, by: str, who: str):
        if not clean_site(host) or host.rsplit(".", 1)[1].isdigit() or host in self.rules["denied"]: return   # names, not addresses
        a = self.asked.pop(host, None) or {"host": host, "by": by, "who": who, "n": 0}
        a["n"], a["t"] = a["n"] + 1, time.time()
        self.asked[host] = a                   # newest last
        while len(self.asked) > 50: self.asked.pop(next(iter(self.asked)))

    # ---------- programs that ignore HTTPS_PROXY ----------
    async def plain(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        """A connection the firewall turned here: find the site's name in its first bytes, then treat it like any other."""
        e = self.ports["swarm"]
        async with e.sem:
            try:
                first, host, port = await asyncio.wait_for(_first_bytes(reader), HEAD_TIMEOUT)
                ip, why = await e.decide(host, port) if host else (None, "the connection doesn't say which site it is for")
                if why: return e._refuse(host or "?", port, why)
                up_r, up_w = await asyncio.wait_for(e.opener(ip, port), CONNECT_TIMEOUT)
                rec = e._begin(host, port, ip, "")
                try:
                    up_w.write(first); await up_w.drain()
                    rec["up"] += len(first)
                    await asyncio.gather(_pipe(reader, up_w, rec, "up"), _pipe(up_r, writer, rec, "down"))
                finally:
                    up_w.close()
                    e._end(rec)
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError):
                pass
            finally:
                writer.close()

    def dns(self, q: bytes) -> Optional[bytes]:
        """The answer to one DNS question, made here: FAKE_IP for a site that may be reached, else "no such name"."""
        try:
            name, end = _dns_name(q)
            qtype, _cls = struct.unpack(">HH", q[end:end + 4])
        except (IndexError, ValueError, struct.error):
            return None
        ok = self.may("swarm", name, 443) is None
        if not ok and qtype == 1: self.ports["swarm"]._refuse(name or "?", 53, "not on the list of allowed sites")
        answer = b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 30, 4) + socket.inet_aton(FAKE_IP) if ok and qtype == 1 else b""
        flags = 0x8180 | (0 if ok else 3)
        return q[:2] + struct.pack(">HHHHH", flags, 1, bool(answer), 0, 0) + q[12:end + 4] + answer

    # ---------- the orchestrator's side ----------
    def control(self, m: dict) -> dict:
        op = m.get("op")
        if op == "rules":
            self.rules.update(self.clean(m))
            for h in [h for h in self.asked if self.listed(h) or h in self.rules["denied"]]: self.asked.pop(h)
            tmp = self.state / "rules.tmp"
            tmp.write_text(json.dumps(self.rules)); tmp.replace(self.state / "rules.json")
        elif op == "once":
            if not (h := clean_site(m.get("host"))) or "*" in h: raise ValueError("bad host")
            self.once[h] = time.time() + ONCE_SECONDS
            self.asked.pop(h, None)
        elif op == "browsing":
            if m.get("on"): self.browsing[str(m.get("id"))[:80]] = tag(*str(m.get("who", "")).split("~")[:3])
            else: self.browsing.pop(str(m.get("id"))[:80], None)
            while len(self.browsing) > 100: self.browsing.pop(next(iter(self.browsing)))
        elif op == "log":
            now = [r for e in self.ports.values() for r in e.active.values()] if not m.get("before") else []
            task = str(m.get("task") or "")
            now = [{**r, "open": True} for r in now if not task or is_for(r, task)]
            return {"log": now + self.log.read(max(1, min(int(m.get("limit") or 500), 5000)), task, float(m.get("before") or 0))}
        elif op != "status":
            raise ValueError("unknown op")
        return {**self.rules, "asked": list(self.asked.values())}

    async def on_control(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            _p, uid, _g = struct.unpack("3i", writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != self.client_uid: return
            line = await asyncio.wait_for(reader.readline(), 10)
            try: out = self.control(json.loads(line))
            except (ValueError, TypeError, AttributeError) as e: out = {"error": str(e)[:200]}
            writer.write(json.dumps(out).encode() + b"\n"); await writer.drain()
        except (OSError, asyncio.TimeoutError, asyncio.LimitOverrunError, ValueError):
            pass
        finally:
            writer.close()

    def close(self):
        for e in self.ports.values():
            for rec in list(e.active.values()): e._end(rec)

    async def serve(self, control: str, ports: Optional[Dict[str, int]] = None) -> Dict[str, int]:
        """Start every listener. Returns the ports in use (0 in `ports` picks a free one)."""
        want = {"browser": PORT, "swarm": SWARM_PORT, "command": COMMAND_PORT, "plain": PLAIN_PORT, "dns": DNS_PORT, **(ports or {})}
        self.servers, used = [], {}
        for name, port in want.items():
            if name == "dns": continue
            handler = self.plain if name == "plain" else self.ports[name].handle
            srv = await asyncio.start_server(handler, "127.0.0.1", port, limit=MAX_HEAD + 1024)
            self.servers.append(srv); used[name] = srv.sockets[0].getsockname()[1]
        service = self

        class Dns(asyncio.DatagramProtocol):
            def connection_made(self, tr): self.tr = tr
            def datagram_received(self, data, addr):
                if answer := service.dns(data): self.tr.sendto(answer, addr)
        tr, _ = await asyncio.get_running_loop().create_datagram_endpoint(Dns, local_addr=("127.0.0.1", want["dns"]))
        used["dns"] = tr.get_extra_info("sockname")[1]
        Path(control).unlink(missing_ok=True)
        self.servers.append(await asyncio.start_unix_server(self.on_control, control, limit=1 << 20))
        os.chmod(control, 0o666)               # its folder (group aiuser) and SO_PEERCRED decide who gets in
        return used


def _dns_name(q: bytes) -> Tuple[str, int]:
    labels, i = [], 12
    while n := q[i]:
        if n > 63: raise ValueError("compressed question")
        labels.append(q[i + 1:i + 1 + n].decode("ascii").lower()); i += n + 1
    return ".".join(labels), i + 1


def server_name(hello: bytes) -> str:
    """The site in a TLS ClientHello handshake message, or ''."""
    try:
        i = 4 + 2 + 32
        i += 1 + hello[i]                                       # session id
        i += 2 + struct.unpack(">H", hello[i:i + 2])[0]         # cipher suites
        i += 1 + hello[i]                                       # compression
        end = i + 2 + struct.unpack(">H", hello[i:i + 2])[0]
        i += 2
        while i + 4 <= end:
            kind, n = struct.unpack(">HH", hello[i:i + 4])
            if kind == 0:
                m = struct.unpack(">H", hello[i + 7:i + 9])[0]
                name = hello[i + 9:i + 9 + m]
                return name.decode("ascii").lower().rstrip(".") if hello[i + 6] == 0 and len(name) == m else ""
            i += 4 + n
    except (IndexError, struct.error, UnicodeDecodeError):
        pass
    return ""


async def _first_bytes(reader: asyncio.StreamReader) -> Tuple[bytes, str, int]:
    """(what was read, the site it names or '', 443 or 80)."""
    got = await reader.readexactly(1)
    if got == b"\x16":                                          # TLS: whole records until the ClientHello is complete
        raw, hello = b"", b""
        while True:
            head = (got if not raw else b"") + await reader.readexactly(5 if raw else 4)
            body = await reader.readexactly(struct.unpack(">H", head[3:5])[0])
            raw += head + body; hello += body
            if head[0] != 0x16 or len(raw) > MAX_HEAD: return raw, "", 443
            if len(hello) >= 4 and len(hello) >= 4 + int.from_bytes(hello[1:4], "big"): return raw, _site(server_name(hello)), 443
    if not got.isalpha(): return got, "", 443
    raw = got + await reader.readuntil(b"\r\n\r\n")
    hosts = [ln.partition(":")[2].strip() for ln in raw.decode("latin-1").split("\r\n")[1:] if ln.lower().startswith("host:")]
    hp = parse_host_port(hosts[0], 80) if len(hosts) == 1 else None
    return raw, _site(hp[0]) if hp else "", 80


def _is_name(host: str) -> bool:
    try: return not ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError: return host != "localhost"


def _site(name: str) -> str:
    return name if (hp := parse_host_port(name, 443)) and hp[0] == name else ""


def ask_service(m: dict, path: str = "", timeout: float = 5) -> dict:
    """One question to the running service (the orchestrator's side). OSError if it isn't there."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(path or CONTROL)
        s.sendall(json.dumps(m).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n") and (d := s.recv(1 << 16)): buf += d
    out = json.loads(buf or b"{}")
    if "error" in out: raise ValueError(out["error"])
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Goober Swarm egress proxy")
    ap.add_argument("--state", default=os.environ.get("GOOBER_EGRESS_STATE", "/var/lib/goober-egress"))
    ap.add_argument("--control", default=CONTROL)
    ap.add_argument("--client", default="aiuser", help="the only user who may set the rules and read the log")
    ap.add_argument("--port", type=int, default=PORT, help="the browser's port")
    a = ap.parse_args(argv)

    async def run():
        service = Service(Path(a.state), pwd.getpwnam(a.client).pw_uid)
        used = await service.serve(a.control, {"browser": a.port})
        print(f"egress: listening on 127.0.0.1, {used}", file=sys.stderr, flush=True)
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT): asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await stop.wait()
        service.close()
    asyncio.run(run())


if __name__ == "__main__":
    main()
