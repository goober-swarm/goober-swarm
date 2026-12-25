"""What the swarm may connect to (#347, #348): the orchestrator's side of the VM's egress proxy (egress.py).

The proxy runs from the image as its own user and decides. The orchestrator only tells it the person's choices, asks the
person about refused sites, and shows the log. In a VM image from before #347 there is no control socket: `on` is False,
and everything connects as it did then (Settings says so).
"""
import asyncio, contextlib, os, threading, time
from typing import Callable, Dict, Iterable, List, Optional
from urllib.parse import urlsplit

import egress
from task_sandbox import REGISTRIES

POLL = 3   # seconds between two looks at what was refused
MAX_ASKED = 50   # sites waiting for an answer from sandboxed commands; the oldest go first


def host_of(url: str) -> List[str]:
    """The site of an http(s) URL the person configured, as a list to add to the allowed ones."""
    try: site = egress.clean_site(urlsplit(url).hostname or "")
    except ValueError: return []
    return [site] if site and "." in site and not site.replace(".", "").isdigit() else []


class Network:
    def __init__(self, settings: Callable[[], dict], ask: Callable[[dict], dict] = egress.ask_service):
        self.settings, self._ask = settings, ask
        self.on = False                 # the proxy answered the last time
        self.asked: List[dict] = []     # refused sites the person hasn't answered yet
        self._proxy: List[dict] = []            # those of `asked` that the proxy refused, and those the command sandbox did (#358)
        self._commands: Dict[str, dict] = {}
        self._hour: Dict[str, float] = {}       # sites every sandboxed command may reach until then
        self._sent: Optional[dict] = None
        self._lock = threading.Lock()   # the poll and an answer run in different threads
        self._n = 0

    def rules(self) -> dict:
        """The person's settings as the proxy wants them."""
        s = self.settings()
        sites = {*egress.BASE_SITES, *s["net_sites"], *host_of(s.get("searxng_url", "")),
                 *host_of(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", ""))}
        if not s["sandbox"]: sites |= {*REGISTRIES, *s["run_sites"]}    # then commands run as the VM's user and use its list
        return {"mode": s["net_mode"], "browse": s["net_browse"], "filter": s["net_filter"], "sites": sorted(sites), "denied": s["net_denied"]}

    def sync(self) -> bool:
        """Send the rules if they (or the proxy) changed, and read what was refused. Blocking, a few ms."""
        with self._lock:
            rules = self.rules()
            try:
                got = self._ask({"op": "status"})
                if rules != self._sent or any(sorted(got[k]) != sorted(v) if isinstance(v, list) else got[k] != v
                                              for k, v in rules.items()):
                    got = self._ask({"op": "rules", **rules})
                    self._sent = rules
                self.on, self._proxy = True, got["asked"]
            except (OSError, ValueError, KeyError):
                self.on, self._proxy = False, []
            self._merge()
            return self.on

    def _merge(self):
        """One row per site, the newest last. What the person allowed or refused meanwhile isn't asked anymore."""
        allowed, denied = self.command_sites(), self.settings()["net_denied"]
        for h in [h for h in self._commands if h in denied or egress.site_allowed(h, 443, allowed)]: self._commands.pop(h)
        self.asked = sorted({**{a["host"]: a for a in self._proxy}, **self._commands}.values(), key=lambda a: a.get("t", 0))

    def once(self, host: str):
        """For an hour, for whatever was refused: the VM's programs, sandboxed commands, or both."""
        with self._lock:
            if self.from_command(host): self._hour[host] = time.time() + egress.ONCE_SECONDS
            if self.from_proxy(host) or not self.from_command(host): self._ask({"op": "once", "host": host})
        self.sync()

    # ---------- sandboxed commands (#358): the sandbox has its own list, so its refusals come from the task runner ----------
    def command_sites(self) -> List[str]:
        """What the person allowed every sandboxed command: their list, and the sites allowed for an hour."""
        return [*self.settings()["run_sites"], *(h for h, end in list(self._hour.items()) if end > time.time())]

    def command_blocked(self, hosts: Iterable[str], who: str):
        """A command was refused these ("site:port"), which weren't named with it: ask the person, as for the VM's other programs."""
        with self._lock:
            for at in hosts:
                h, _, port = at.rpartition(":")
                if port not in ("80", "443"): continue              # no answer opens another port
                if not (h := egress.clean_site(h)) or "*" in h or h.rsplit(".", 1)[-1].isdigit(): continue   # names, not addresses
                a = self._commands.pop(h, None) or {"host": h, "by": "command", "n": 0}
                self._commands[h] = {**a, "who": who, "n": a["n"] + 1, "t": time.time()}
            while len(self._commands) > MAX_ASKED: self._commands.pop(next(iter(self._commands)))
            self._merge()

    def forget(self, hosts: Iterable[str]):
        """These sites are part of a command that asks the person now: one question is enough."""
        with self._lock:
            for h in hosts: self._commands.pop(h, None)
            self._merge()

    def from_command(self, host: str) -> bool: return host in self._commands
    def from_proxy(self, host: str) -> bool: return any(a["host"] == host for a in self._proxy)

    def log(self, task: str = "", limit: int = 500, before: float = 0) -> List[dict]:
        """The newest connections first."""
        return self._ask({"op": "log", "task": task, "limit": limit, "before": before})["log"]

    def env(self, who: str) -> Dict[str, str]:
        """Proxy settings for one Goober's turn, so the log says whose connection it was."""
        if not self.on: return {}
        url = f"http://{who}:x@127.0.0.1:{egress.SWARM_PORT}"
        return {k: url for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")}

    @contextlib.asynccontextmanager
    async def browsing(self, who: str):
        """Around one use of the VM's Chrome: its connections in between are logged as `who`'s."""
        self._n += 1
        me = {"op": "browsing", "id": f"{os.getpid()}-{self._n}", "who": who}
        await self._tell({**me, "on": True})
        try: yield
        finally: await self._tell({**me, "on": False})

    async def _tell(self, m: dict):
        if not self.on: return
        try: await asyncio.to_thread(self._ask, m)
        except (OSError, ValueError): pass

    def refused(self, host: str) -> str:
        """What a Goober is told when its page didn't open because the site isn't allowed, else ''."""
        if not self.on or self.settings()["net_browse"] != "listed": return ""
        if host in self.settings()["net_denied"]: return f"The person said no to {host}. Do without it."
        if any(a["host"] == host for a in self.asked):
            return f"{host} is not on the list of allowed sites. The person has been asked; go on without it for now."
        return ""

    async def loop(self):
        while True:
            await asyncio.to_thread(self.sync)
            await asyncio.sleep(POLL)
