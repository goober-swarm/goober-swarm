"""A SwarmOrchestrator whose Goobers are scripts, on a temporary DB and git repo.

Standard library only. Nothing outside a temporary folder: no home config, no real CLI,
no network. The seam is AgentManager.run_raw (protocol.py's _handle_msg calls it for every
turn); bids are switched to 'quick' so no scripted reply is eaten by a bidding turn.

    async with Harness(scripts={"BLOOP": ["@READ:a.py", "@DONE:ok"]}) as h:
        tid = h.task(lead="BLOOP")
        await h.handle(tid, "BLOOP", "do it")

Messages are never auto-handled: _post only queues a turn (no worker starts), so feedback
waits in the queue until a test calls handle() on it. That makes a scripted exchange deterministic.
"""
import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A            # noqa: E402
import db as DB               # noqa: E402
import git_fs                 # noqa: E402
import protocol as P          # noqa: E402
from scrub import Guard       # noqa: E402


class FakeAgents:
    _oc_reason = {}
    """Just enough AgentManager for protocol.py: real AgentConfig/AgentState, scripted turns."""

    def __init__(self, names, replies=None):
        self.agents = {}
        for name in names:
            cfg = A.AgentConfig(name=name, provider="Fake", cmd=[], auth_cmd=[],
                                talents=f"{name} can test", tier="free")
            self.agents[name] = A.AgentState(config=cfg, talents=cfg.talents, auth_status="READY")
        self.replies = {n: list(v) for n, v in (replies or {}).items()}
        self.on_settle = None
        self.calls = []

    def get(self, name):
        return self.agents.get(name)

    def routable(self, a):
        return True

    def script(self, name, *replies):
        self.replies[name] = list(replies)

    async def run_raw(self, name, prompt, timeout=0, oneshot=False, images=(), cwd=None, **kw):
        self.calls.append((name, prompt))
        if self.on_settle:
            self.on_settle(name, "OK")
        script = self.replies.get(name) or []
        reply = script.pop(0) if script else "@DONE:done"
        return reply if isinstance(reply, tuple) else ("OK", reply)   # a (verdict, text) item scripts a failed turn

    def read_env_file(self):
        return {}

    def model_for(self, a):
        return getattr(getattr(a, "config", None), "model", "") or "fake"

    def reset_context(self, name, why):
        pass

    def persist(self, a):
        pass

    def install(self, a):
        return True

    def has_required_env(self, a):
        return True

    def kill(self, name):
        return False

    async def verify(self, name):
        pass


class Harness:
    def __init__(self, names=("BLOOP", "SPLAT"), scripts=None):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        for args in (["git", "init", "-q"], ["git", "config", "user.email", "t@t"],
                     ["git", "config", "user.name", "t"]):
            subprocess.run(args, cwd=self.repo, check=True, capture_output=True)
        (self.repo / "a.py").write_text("print('hi')\n")
        self.db = DB.SwarmDB(str(root / "swarm.db"))
        self.ws = git_fs.WorkspaceManager(str(root))
        self.ws.active_repo = self.repo
        self.agents = FakeAgents(names, scripts)
        self._state = mock.patch.object(P, "STATE_FILE", root / "state.json")
        self._state.start()
        self.swarm = P.SwarmOrchestrator(self.agents, self.ws, self.db)
        self.swarm.settings["bidding"] = "quick"   # no bid turns to consume scripted replies
        self.swarm.tools_line = ""
        self.swarm._guard = lambda: Guard([])      # never read the host's secret files
        self.swarm.on.set()                         # let assignment/bidding choose helpers...

        async def _post(m):                         # ...but keep turns queued; no worker steals them
            t = self.swarm.tasks.get(m.tid)
            if t and t["status"] == "PAUSED":
                self.swarm.parked.setdefault(m.tid, []).append(m)
                return
            self.swarm.queues.setdefault(m.target, asyncio.Queue()).put_nowait(m)
        self.swarm._post = _post

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    def script(self, name, *replies):
        self.agents.script(name, *replies)

    def task(self, goal="goal", lead="BLOOP", **extra):
        extra.setdefault("mode", "team")   # the default run; tests of choose_mode set it themselves
        return self.swarm._new_task(goal, lead, **extra)["id"]

    async def handle(self, m, *rest):
        """Run one queued turn. Give a Msg, or (tid, target, body, sender, sub, goal)."""
        if not isinstance(m, P.Msg):
            args = (m,) + rest
            tid, target, body = args[0], args[1], args[2]
            sender = args[3] if len(args) > 3 else "USER"
            sub = args[4] if len(args) > 4 else ""
            goal = args[5] if len(args) > 5 else "goal"
            m = P.Msg(tid, sender, target, goal, body, sub)
        await self.swarm._handle(m)
        await asyncio.sleep(0)   # let a scheduled _assign finish

    def queued(self, target):
        """Turns waiting for this Goober (the swarm is off, so workers leave them alone)."""
        q = self.swarm.queues.get(target)
        out = []
        if q:
            while not q.empty():
                out.append(q.get_nowait())
        return out

    def messages(self, kind=None, sender=None, tid=None):
        return [m for m in self.swarm.feed
                if (kind is None or m.kind == kind) and (sender is None or m.sender == sender)
                and (tid is None or m.task_id == tid)]

    async def close(self):
        tasks = list(self.swarm.workers.values()) + list(self.swarm.chat_loops.values())
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass
        self._state.stop()
        self._tmp.cleanup()
