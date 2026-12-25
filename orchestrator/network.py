"""What the swarm may connect to (#347, #348): the orchestrator's side of the VM's egress proxy (egress.py).

The proxy runs from the image as its own user and decides. The orchestrator only tells it the person's choices, asks the
person about refused sites, and shows the log. In a VM image from before #347 there is no control socket: `on` is False,
and everything connects as it did then (Settings says so).
"""
import asyncio, contextlib, os, threading
from typing import Callable, Dict, Iterable, List, Optional
from urllib.parse import urlsplit

import egress
from task_sandbox import REGISTRIES

POLL = 3   # seconds between two looks at what was refused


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
                self.on, self.asked = True, got["asked"]
            except (OSError, ValueError, KeyError):
                self.on, self.asked = False, []
            return self.on

    def once(self, host: str):
        with self._lock: self._ask({"op": "once", "host": host})
        self.sync()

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
