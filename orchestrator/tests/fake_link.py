"""Two or more swarms talking in one process, without Rust or a network (#244).

`Net` stands in for everything between two orchestrators: each `Daemon` speaks the goober-link socket protocol (see the
top of link/src/daemon.rs) to its own `Verse`, and passes messages to the other daemons under the real daemon's rules:
only friends and knocks get through, a swarm's CORVAX address is named once it is proven, a message for a swarm that can't be reached goes into its post box when the
sender gave a post address, and the plaza reaches everyone in it except the sender.
"""
import asyncio
import copy
import hashlib
import json
import subprocess
from pathlib import Path

import link

Z32 = "ybndrfg8ejkmcpqxot1uwisza345h769"


def _hex(name: str, what: str) -> str:
    return hashlib.sha256(f"{what}:{name}".encode()).hexdigest()


class Net:
    def __init__(self):
        self.daemons = {}
        self.lose_replies = 0      # the next n live messages arrive, but their reply doesn't
        self.duplicate_post = False      # deliver every posted message twice
        self.names_addresses = True      # False: daemons from before they named CORVAX addresses

    def daemon(self, name: str) -> "Daemon":
        d = self.daemons[name] = Daemon(self, name)
        return d

    def find(self, key: str, value: str):
        return next((d for d in self.daemons.values() if getattr(d, key) == value), None)


class Daemon:
    """One swarm's goober-link: the connection its Verse.serve() talks to. Its keys outlive a restart of the Verse."""

    def __init__(self, net: Net, name: str):
        self.net = net
        self.id = _hex(name, "iroh")
        self.ticket = "endpoint" + "".join(c if c.isalpha() else "abcdefghij"[int(c)] for c in self.id)
        self.a = "".join(Z32[b % 32] for b in hashlib.sha512(f"cx:{name}".encode()).digest()[:52])
        self.x = _hex(name, "x")
        self.cx = {"a": self.a, "x": self.x}
        self.online = False
        self.friends, self.plaza = set(), False
        self.claims = {}           # what the orchestrator says about friends' CORVAX addresses
        self.proven = set()        # the swarms (iroh IDs) whose address it has checked
        self.box = []              # its post box: (from, body)
        self.sent = []             # every "send" its orchestrator asked for
        self.sent_plaza = []       # and every "plaza_say"
        self._verdicts, self._next = {}, 0
        self._inbox = asyncio.Queue()
        self._tasks = set()

    # what Verse.serve() uses
    async def accept(self): pass

    async def receive_text(self) -> str:
        line = await self._inbox.get()
        if line is None: raise ConnectionError("link closed")
        return line

    async def send_text(self, text: str):
        self._spawn(self._handle(json.loads(text)))

    # the network's side
    def _spawn(self, coro):
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def named(self, msg: dict, iroh: str) -> dict:
        d = self.net.find("id", iroh)
        return {**msg, "a": d.a} if d and iroh in self.proven and self.net.names_addresses else msg

    def tell(self, msg: dict): self._inbox.put_nowait(json.dumps(msg))

    async def up(self):
        """Online: say hello, then hand over what waited in the post box."""
        self._inbox = asyncio.Queue()
        self.online = True
        self.tell({"t": "hello", "id": self.id, "ticket": self.ticket, "cx": self.cx})
        waiting, self.box = self.box, []
        for frm, body in waiting:
            for _ in range(2 if self.net.duplicate_post else 1): self._spawn(self._post_arrives(frm, body))

    def down(self):
        self.online = self.plaza = False
        self.tell_closed()

    def tell_closed(self): self._inbox.put_nowait(None)

    async def _post_arrives(self, frm: str, body: dict):
        await asyncio.sleep(0.01)      # the friends list comes first
        if frm in self.friends or body.get("t") == "knock":
            self.proven.add(frm)
            await self._ask(frm, {**body, "by_post": True})

    async def _ask(self, frm: str, body: dict) -> dict:
        self._next += 1
        ref, fut = self._next, asyncio.get_running_loop().create_future()
        self._verdicts[ref] = fut
        self.tell(self.named({"t": "msg", "from": frm, "body": copy.deepcopy(body), "ref": ref}, frm))
        return await asyncio.wait_for(fut, 5)

    async def _receive(self, frm: str, body: dict) -> dict:
        if frm in self.friends or body.get("t") == "knock": return await self._ask(frm, body)
        return {"t": "refused", "why": "not a friend of this swarm"}

    async def _handle(self, m: dict):
        t = m["t"]
        if t == "friends":
            self.friends, self.claims = set(m["ids"]), m.get("cx", {})
            for d in [d for d in self.net.daemons.values() if d.id in self.friends]:
                if self.claims.get(d.id) == d.cx: self.proven.add(d.id)
                self.tell(self.named({"t": "peer", "id": d.id, "online": d.online, "path": "direct", "rtt_ms": 1}, d.id))
        elif t == "verdict":
            fut = self._verdicts.pop(m["ref"], None)
            if fut and not fut.done(): fut.set_result(m["reply"])
        elif t == "send": await self._send(m)
        elif t == "resolve":
            d = self.net.find("a", m["a"])
            if d: self.proven.add(d.id)
            self.tell({"t": "resolved", "ref": m["ref"], "ok": True, "id": d.id, "x": d.x} if d else
                      {"t": "resolved", "ref": m["ref"], "ok": False, "error": "no record for that address (yet)"})
        elif t == "plaza":
            self.plaza = m["on"]
            for d in self.net.daemons.values():
                if d.plaza: d.tell({"t": "plaza_state", "on": True, "neighbors": sum(x.plaza for x in self.net.daemons.values()) - 1})
        elif t == "plaza_say":
            self.sent_plaza.append(m)
            for d in self.net.daemons.values():
                if not d.plaza or d is self: continue
                if self.net.names_addresses: d.proven.add(self.id)        # it is in the message, signed
                d.tell(d.named({"t": "plaza_msg", "from": self.id, "ts": 0, "body": copy.deepcopy(m["body"])}, self.id))
            self.tell({"t": "plaza_sent", "ref": m["ref"], "ok": True})

    async def _send(self, m: dict):
        self.sent.append(m)
        to = self.net.find("id", m["to"]) or self.net.find("ticket", m["to"])
        done = {"t": "sent", "ref": m["ref"]}
        if to is None: return self.tell({**done, "ok": False, "error": "not an ID or ticket"})
        if to.online:
            reply = await to._receive(self.id, m["body"])
            if not self.net.lose_replies: return self.tell(self.named({**done, "ok": True, "reply": reply, "peer": to.id}, to.id))
            self.net.lose_replies -= 1
        # not reachable, or no reply: the post box, like the real daemon
        box = self.net.find("a", (m.get("post") or {}).get("a", ""))
        if box is None: return self.tell({**done, "ok": False, "error": "no reply" if to.online else "timed out connecting"})
        if box.online: await box._post_arrives(self.id, m["body"])
        else: box.box.append((self.id, copy.deepcopy(m["body"])))
        self.tell(self.named({**done, "ok": True, "reply": {"t": "ok", "posted": True}, "peer": to.id}, to.id))


class Agents:
    agents = {}

    def read_env_file(self): return {}


class Swarm:
    """What a Verse needs of a swarm. Tasks are only noted: a test finishes them with `finish`."""

    def __init__(self, root: Path):
        self.ws_main = link.WorkspaceManager(str(root))
        self.agents, self.tasks, self.settings, self.enabled, self.on_finish = Agents(), {}, {}, True, []

    async def submit_task(self, goal, _ws, **kw) -> str:
        tid = f"task-{len(self.tasks) + 1}"
        self.tasks[tid] = {"id": tid, "goal": goal, "status": "RUNNING", **kw}
        return tid

    def finish(self, tid: str, status: str, result: str):
        self.tasks[tid].update(status=status, result=result)
        for f in self.on_finish: f(self.tasks[tid])


class Side:
    """One whole swarm: its Verse, state file, project folder and daemon."""

    def __init__(self, net: Net, base: Path, name: str):
        self.name, self.base, self.daemon = name, base / name, net.daemon(name)
        self.repo = self.base / "work"
        self.repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.swarm = Swarm(self.repo)
        self.log = []
        self.verse = self._serving = None

    def id_of(self, other: "Side") -> str:
        """The ID under which this swarm has the other one (its iroh ID when it doesn't know it)."""
        return self.verse._known(other.daemon.id) or other.daemon.id

    def has(self, other: "Side") -> bool: return self.id_of(other) in self.s["friends"]

    @property
    def s(self): return self.verse.s

    async def start(self):
        """Start the orchestrator (again): everything it knows comes from its state file."""
        self.swarm.on_finish.clear()
        self.verse = link.Verse(log=self.log.append, path=self.base / "verse.json")
        self.verse.s["name"] = self.name
        self.verse.attach(self.swarm)
        await self.connect()

    async def connect(self):
        await self.daemon.up()
        self._serving = asyncio.create_task(self.verse.serve(self.daemon))
        await until(lambda: self.verse.me["id"])

    async def offline(self):
        self.daemon.down()
        await self._serving

    async def restart(self):
        await self.offline()
        await self.start()


async def until(check, timeout: float = 5):
    """Wait for something the other side does on its own time."""
    end = asyncio.get_running_loop().time() + timeout
    while not check():
        if asyncio.get_running_loop().time() > end: raise AssertionError("it didn't happen in time")
        await asyncio.sleep(0.005)
