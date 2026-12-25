"""Paired devices: the phone app's side of the swarm (#287, #288).

A device is known by its CORVAX address, which the goober-link daemon has proven before anything it says gets here
(link/src/devices.rs). It speaks `goober-app/1`, described in docs-src/phone-app.md. This file decides:
  - who may come in: the owner makes a link (it works once, for 10 minutes), the device opens it, and the owner allows
    it after comparing a code. Friends in the Gooberverse are something else, and never become devices this way;
  - what a device sees: `snapshot()`, a list of named fields. A new field in a task or in the Gooberverse stays
    private until somebody adds it there. Settings, keys, logins, Goobers and files are never in it;
  - what a device may do: `ACTIONS`, and nothing else. They call what the web app's own endpoints call.
Whatever a device sends is data from outside, also when it is paired: its size, type and pace are checked here.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional

import asks
import qr

log = logging.getLogger("goober.devices")
STATE = Path.home() / ".config" / "goober" / "devices.json"
APP = "https://goober-swarm.github.io/app/"
VERSION = 1
LINK_SECS = WAIT_SECS = 600       # how long a link works, and how long a device may wait for the owner
MAX_LINKS, MAX_DEVICES = 5, 20
ADDRESS = re.compile(r"[a-z0-9]{52}")
PAGE = 250_000                    # bytes of messages in one answer; the device asks for the rest
PIECE = 262_144                   # bytes of a picture in one answer
KEEP = 60                         # answers kept per device, for one that asks again
BUSY, PER_MIN = 24, 90            # actions of one device at the same time, and changes per minute
SOON = 8                          # seconds until an action that is still going is answered without its result
MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml",
         ".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
         ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac"}


def clean(text, size: int = 40) -> str:
    """One line without control or direction characters, so that a device's name can't imitate anything else."""
    return re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in str(text or ""))).strip()[:size]


def diff(a: dict, b: dict) -> dict:
    """The JSON merge patch (RFC 7396) that turns a into b."""
    out = {k: None for k in a if k not in b}
    for k, v in b.items():
        if k not in a or a[k] != v:
            out[k] = diff(a[k], v) if isinstance(v, dict) and isinstance(a.get(k), dict) else v
    return out


def _some(d: dict, *names) -> dict:
    """These fields of d, without the empty ones: a merge patch can't say "null"."""
    return {n: d[n] for n in names if d.get(n) is not None}


def _full(d: dict) -> dict: return {k: v for k, v in d.items() if v}


def _line_of(d: dict) -> dict: return {"line": d["line"]} if d.get("line") else {}


def _by(rows: List[dict], key: str, n: int) -> Dict[str, dict]:
    return {str(r[key]): r for r in rows[:n]}


class No(Exception):
    """A refusal the device may read."""


class Devices:
    def __init__(self, swarm, verse, shots: Path, notify=None):
        self.swarm, self.verse, self.shots = swarm, verse, Path(shots)
        self.notify = notify or (lambda *a: None)
        try: self.s = json.loads(STATE.read_text())
        except (OSError, ValueError): self.s = {}
        for k in ("devices", "links", "waiting", "done"): self.s.setdefault(k, {})
        self.address = ""                          # ours, once the daemon said so
        self.conns: Dict[int, dict] = {}           # connection -> {"a": address, "rev": what it has, None before welcome}
        self.last: Dict[str, float] = {}           # task -> when its newest message came
        self.going: Dict[tuple, asyncio.Task] = {}  # (address, action id) -> running
        self.pace: Dict[str, List[float]] = {}
        self.noted: Dict[str, str] = {}            # task -> the device whose name was last put there
        self.boot, self.n = secrets.token_hex(4), 0
        self.old: "OrderedDict[str, dict]" = OrderedDict()
        self.out: Optional[asyncio.Queue] = None
        self.poke = asyncio.Event()
        self._told = None
        self._tasks: set = set()

    def attach(self):
        self.swarm.on_msg.append(lambda m: self.last.__setitem__(m.task_id, m.ts))
        self._spawn(self._loop())

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._tasks.add(t); t.add_done_callback(self._tasks.discard)
        return t

    def _save(self):
        STATE.parent.mkdir(parents=True, exist_ok=True)
        new = STATE.with_suffix(".new")
        new.touch(mode=0o600); new.chmod(0o600)
        new.write_text(json.dumps(self.s, ensure_ascii=False))
        new.replace(STATE)

    # ---------- the daemon ----------
    def link_up(self, ws):
        """The daemon connected. What it gets is queued, so it arrives in the order it was said."""
        self.link_down()
        self.out = asyncio.Queue()
        self._spawn(self._pump(ws, self.out))

    def link_down(self):
        if self.out: self.out.put_nowait(None)
        self.out, self.address, self.conns, self._told = None, "", {}, None

    async def _pump(self, ws, out: asyncio.Queue):
        while (m := await out.get()) is not None:
            try: await ws.send_text(json.dumps(m, ensure_ascii=False))
            except ValueError as e:                # too long for one line: say nothing, and let the device start over
                log.warning("devices: a message was not sent: %s", e)
                if m.get("c"): out.put_nowait({"t": "dev_close", "c": m["c"]})
            except (OSError, ConnectionError): return

    def _put(self, m: dict):
        if self.out: self.out.put_nowait(m)

    def _say(self, c: int, m: dict): self._put({"t": "dev", "c": c, "m": m})

    def _to(self, address: str) -> List[int]: return [c for c, x in self.conns.items() if x["a"] == address]

    def _sync(self):
        """Tell the daemon who may connect."""
        now = time.time()
        for box, end in (("links", lambda x: x["expires"]), ("waiting", lambda x: x["at"] + WAIT_SECS)):
            for k in [k for k, x in self.s[box].items() if end(x) < now]:
                self.s[box].pop(k); self._save()
                if box == "waiting":
                    for c in self._to(k): self._say(c, {"t": "expired"})
        want = {"t": "devices", "ids": sorted(self.s["devices"]), "pairing": bool(self.s["links"] or self.s["waiting"])}
        if self.address and want != self._told: self._told = want; self._put(want)

    def on_link(self, m: dict):
        """A message from the daemon about devices. Nothing in it may break the link for the Gooberverse."""
        try:
            t, c = m.get("t"), int(m.get("c") or 0)
            if t == "dev_addr":
                self.address, self.conns, self._told = str(m.get("a") or ""), {}, None
                self._sync()
            elif t == "dev_open" and ADDRESS.fullmatch(str(m.get("a"))): self.conns[c] = {"a": m["a"], "rev": None}
            elif t == "dev_gone":
                x = self.conns.pop(c, None)
                if x and x["a"] in self.s["devices"]: self.s["devices"][x["a"]]["seen"] = time.time(); self._save()
            elif t == "dev" and c in self.conns and isinstance(m.get("m"), dict): self._got(c, self.conns[c], m["m"])
        except Exception:
            log.exception("devices: a message from the link failed")

    # ---------- a device's messages (untrusted) ----------
    def _got(self, c: int, x: dict, m: dict):
        t = m.get("t")
        if t == "hello": return self._hello(c, x, m)
        if x["rev"] is None or x["a"] not in self.s["devices"]: return
        if t == "resync": x["rev"] = ""; self._state(c, x)
        elif t == "do" and isinstance(m.get("id"), str) and 0 < len(m["id"]) <= 64: self._do(c, x["a"], m)

    def _hello(self, c: int, x: dict, m: dict):
        a, v = x["a"], m.get("v")
        if v != VERSION:
            return self._say(c, {"t": "update", "side": "swarm" if isinstance(v, int) and v > VERSION else "app", "v": VERSION})
        if a in self.s["devices"]:
            rev = m.get("rev")
            return self._welcome(c, x, rev if isinstance(rev, str) else "")
        self._sync()                               # drop what is too old
        wait, secret = self.s["waiting"].get(a), m.get("secret")
        if not wait:
            if not isinstance(secret, str) or not secret: return self._say(c, {"t": "unknown"})
            h = hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()
            link = next((k for k, x in self.s["links"].items() if hmac.compare_digest(x["hash"], h)), None)
            if not link: return self._say(c, {"t": "expired"})
            self.s["links"].pop(link)
            codes = {w["code"] for w in self.s["waiting"].values()}
            code = next(k for k in iter(lambda: f"{secrets.randbelow(10000):04d}", "") if k not in codes)
            wait = self.s["waiting"][a] = {"name": clean(m.get("name")) or "A device", "code": code, "at": time.time()}
            self._save(); self._sync()
            self.notify(f"📱 {wait['name']} wants to pair with this swarm. Compare the code in Settings → Paired devices.")
        self._say(c, {"t": "waiting", "code": wait["code"]})

    def _welcome(self, c: int, x: dict, rev: str = ""):
        self.s["devices"][x["a"]]["seen"] = time.time(); self._save()
        self._say(c, {"t": "welcome", "v": VERSION, "swarm": {"name": self.verse.s["name"]}})
        x["rev"] = rev
        self._state(c, x)

    # ---------- what a device sees ----------
    def _last(self, tid: str) -> float:
        if tid not in self.last:
            m = self.swarm.db.load_task_messages(tid, limit=1)
            self.last[tid] = m[-1]["ts"] if m else 0
        return self.last[tid]

    def _task(self, tid: str, t: dict) -> dict:
        ask = t.get("asking")
        return {"goal": str(t.get("goal") or "")[:500], "result": str(t.get("result") or "")[:300], "last": self._last(tid),
                "active": list(t.get("active") or [])[:20], "participants": list(t.get("participants") or [])[:20],
                **_some(t, "status", "lead", "kind", "phase", "created_at"),
                **({"repo": t["repo"]} if isinstance(t.get("repo"), str) and re.fullmatch(r"[\w.-]+/[\w.-]+", t["repo"]) else {}),
                **({"asking": {"agent": ask.get("agent", ""), **_some(ask, "at", "expires"), "text": str(ask.get("text") or "")[:2000]}} if ask else {})}

    def snapshot(self) -> dict:
        """The whole state of docs-src/phone-app.md. Everything in it is named here, one by one."""
        sw, v = self.swarm, self.verse.state()
        now = time.time()
        return {
            "swarm": {"name": v["name"], "enabled": bool(sw.enabled)},
            "tasks": {tid: self._task(tid, t) for tid, t in list(sw.tasks.items())[-30:]},
            "runs": {rid: _full(asks.run(r, sw.tasks, bool(sw.settings.get("sandbox")))) for rid, r in sw.pending_runs.items()},
            "sites": {a["host"]: _full({k: v for k, v in asks.site(a, sw.tasks).items() if k != "host"}) for a in sw.net.asked[-20:]},
            "verse": {
                "running": bool(v["running"]),
                "friends": {f["id"]: {**_some(f, "name", "color"), **_line_of(f), "online": bool(f.get("online")),
                                      **({} if f.get("online") else _some(f, "seen"))} for f in v["friends"]},
                "requests": {r["id"]: {**_some(r, "name", "color", "at"), **_line_of(r)} for r in v["requests"]},
                "invites": {r["id"]: {**_some(r, "name", "color", "at"), **_line_of(r)} for r in v["plaza"]["invites"]},
                "help": {h["req"]: {**_some(h, "room", "from", "from_name", "from_color", "status", "at"),
                                    "brief": str(h["brief"])[:4000], "files": list(h["files"])[:50],
                                    **({"comment": str(h["comment"])[:4000]} if h.get("comment") else {})} for h in v["help"][:20]},
                "asks": {a["req"]: {**_some(a, "room", "friend", "friend_name", "friend_color", "status", "at"), "brief": str(a["brief"])[:4000],
                                    "summary": str(a.get("summary") or "")[:2000], "result_files": list(a["result_files"])[:50],
                                    **_some(a, "again", "no_again", "results")}
                         for a in v["asks"][:20]},
                "rooms": {r["id"]: {**_some(r, "friend", "friend_name", "topic", "n"), "at": r["at"] or now, "count": r["count"],
                                    "writing": bool(r["writing"]),
                                    **({"last": self._line({**r["last"], "text": r["last"]["text"][:200]})} if r["last"] else {})}
                          for r in v["rooms"][:40]},
            }}

    def _whose(self, a: dict) -> dict:
        """Which Goober and task a refused site was for, as far as the proxy knows."""
        tid, name, _ = f"{a.get('who') or ''}~~".split(",")[0].split("~")[:3]
        return {**({"agent": name} if name else {}), **({"tid": tid} if tid in self.swarm.tasks else {})}

    @staticmethod
    def _line(m: dict) -> dict: return _some(m, "who", "side", "text", "at")

    def _look(self) -> str:
        """The present state's number, after looking whether it changed."""
        new = self.snapshot()
        rev = f"{self.boot}.{self.n}"
        if self.old.get(rev) != new:
            self.n += 1; rev = f"{self.boot}.{self.n}"
            self.old[rev] = new
            while len(self.old) > 40: self.old.popitem(last=False)
        return rev

    def _state(self, c: int, x: dict, rev: str = ""):
        rev = rev or self._look()
        base = self.old.get(x["rev"])
        if base is None: self._say(c, {"t": "state", "rev": rev, "d": self.old[rev]})
        else: self._say(c, {"t": "state", "rev": rev, "base": x["rev"], "d": diff(base, self.old[rev])})
        x["rev"] = rev

    async def _loop(self):
        while True:
            try:
                self._sync()
                live = {c: x for c, x in self.conns.items() if x["rev"] is not None}
                if live:
                    rev = self._look()
                    for c, x in live.items():
                        if x["rev"] != rev: self._state(c, x, rev)
            except Exception:
                log.exception("devices: looking for changes failed")
            self.poke.clear()
            try: await asyncio.wait_for(self.poke.wait(), 1)
            except asyncio.TimeoutError: pass

    # ---------- what a device may do ----------
    def _do(self, c: int, a: str, m: dict):
        i, name, args = m["id"], m.get("a"), m.get("args")
        f = ACTIONS.get(name) if isinstance(name, str) else None
        no = lambda why: self._say(c, {"t": "no", "id": i, "why": why})
        if not f: return no("A paired device can't do that.")
        if not isinstance(args, dict): return no("That message was incomplete.")
        if (a, i) in self.going: return self._spawn(self._answer(a, i, self.going[a, i]))
        done = self.s["done"].setdefault(a, [])
        for d in done:
            if d[0] == i:                          # asked again: the first answer, and it doesn't run twice
                return self._say(c, d[1] or {"t": "no", "id": i, "why": "The swarm restarted while it did this. Look whether it happened before you try again."})
        if sum(k[0] == a for k in self.going) >= BUSY: return no("Too much at once. Try again in a moment.")
        if name not in READS:
            now = time.time()
            pace = self.pace[a] = [t for t in self.pace.get(a, []) if now - t < 60]
            if len(pace) >= PER_MIN: return no("Too many changes. Try again in a minute.")
            pace.append(now)
            done.append([i, None]); del done[:-KEEP]; self._save()      # begun: whatever happens now, it doesn't run twice
        task = self.going[a, i] = self._spawn(self._run(a, i, name, f, args))
        task.add_done_callback(lambda _: self.going.pop((a, i), None))
        self._spawn(self._answer(a, i, task))

    async def _answer(self, a: str, i: str, task: asyncio.Task):
        answer = await asyncio.shield(task)
        if a in self.s["devices"]:
            for c in self._to(a):
                if self.conns[c]["rev"] is not None: self._say(c, answer)
        self.poke.set()

    async def _run(self, a: str, i: str, name: str, f, args: dict) -> dict:
        try:
            work = self._spawn(f(self, a, args))
            work.add_done_callback(lambda t: t.cancelled() or t.exception())     # read, also when nobody waits anymore
            ready, _ = await asyncio.wait({work}, timeout=SOON)
            answer = {"t": "ok", "id": i, "d": (await work if ready else None) or {}}
        except (No, ValueError, RuntimeError) as e: answer = {"t": "no", "id": i, "why": clean(e, 300)}
        except Exception:
            log.exception("devices: %s failed", name)
            answer = {"t": "no", "id": i, "why": "That didn't work. The swarm's log says why."}
        if name not in READS:
            for d in self.s["done"].get(a, []):
                if d[0] == i: d[1] = answer
            self._save()
        return answer

    def _note(self, a: str, tid: str, what: str = ""):
        """Put the device's name in the task, so that the owner sees where something came from."""
        name = self.s["devices"].get(a, {}).get("name", "A device")
        if what or self.noted.get(tid) != a:
            self.swarm.log_msg("ORCHESTRATOR", "USER", "SYSTEM", f"📱 {name} {what or 'writes here'}", tid)
        self.noted[tid] = a

    async def _messages(self, a, args):
        tid = self._tid(args)
        rows = self.swarm.db.load_task_messages(tid, _since(args), limit=1500)
        for r in rows: r.pop("task_id", None); r["body"] = r["body"][:20000]
        return _page(rows, "ts")

    async def _room(self, a, args):
        r = _the(self.verse.s["rooms"], args, "id", "conversation")
        return _page([self._line(m) for m in r["msgs"] if m["at"] > _since(args)], "at")

    async def _thread(self, a, args):
        """The end of a conversation: what was said, and each step of the help in it. `more`: there is more before it."""
        _the(self.verse.s["rooms"], args, "id", "conversation")
        t = self.verse.thread(args["id"])
        rows = [_some(e, "k", "side", "at", "who", "text", "req", "brief", "files", "status", "state", "why", "summary", "deleted", "mine", "last", "tid")
                for e in t["entries"]]
        most, size, n = int(_number(args, "most")) or 60, 0, 0
        for r in reversed(rows[-most:]):
            size += len(json.dumps(r, ensure_ascii=False).encode())
            if size > PAGE and n: break
            n += 1
        return {"n": t["n"], "entries": rows[-n:] if n else [], **({"more": True} if n < len(rows) else {})}

    async def _result(self, a, args):
        d = _the(self.verse.s["asks"], args, "req", "result").get("result") or {}
        if args.get("changes") is True:
            changes, left = self.verse.ask_detail(args["req"])["changes"], PAGE - 30_000
            for f, text in changes.items():            # it has to fit in one answer
                cut = text[:left]
                while (size := len(json.dumps(cut, ensure_ascii=False).encode())) > left and cut: cut = cut[:len(cut) * 4 // 5]
                changes[f] = cut if cut == text else cut + "\n… The rest is in the web app."
                left = max(0, left - size)
            return {"changes": changes, "deleted": d.get("deleted", []), "summary": d.get("summary", "")}
        return {"files": d.get("files", {}), "deleted": d.get("deleted", []), "summary": d.get("summary", "")}

    async def _image(self, a, args):
        root = self.shots.resolve()
        src = _text(args, "src", 500)
        path = (root / src.removeprefix("/shots/")).resolve()
        kind = MEDIA.get(path.suffix.lower())
        if not src.startswith("/shots/") or not path.is_relative_to(root) or not kind or not path.is_file(): raise No("No such picture.")
        start = int(_number(args, "from"))
        with path.open("rb") as f:
            f.seek(start); data = f.read(PIECE)
        return {"type": kind, "size": path.stat().st_size, "b64": base64.b64encode(data).decode()}

    async def _start(self, a, args):
        tid = await self.swarm.submit_task(_text(args, "goal", 50000), None)
        self._note(a, tid, "started this task")
        return {"task_id": tid}

    async def _write(self, a, args):
        tid, text = self._tid(args), _text(args, "text", 50000)
        self._note(a, tid)
        await self.swarm.continue_task(tid, text)

    def _tid(self, args) -> str: _the(self.swarm.tasks, args, "tid", "task"); return args["tid"]

    async def _toggle(self, a, args, now: str, what: str):
        tid = self._tid(args)
        if self.swarm.tasks[tid]["status"] != now: return      # it is so already, or the task ended
        self._note(a, tid, what)
        await self.swarm.toggle_task(tid)

    async def _cancel(self, a, args):
        tid = self._tid(args)
        if self.swarm.tasks[tid]["status"] in ("RUNNING", "PAUSED"): self._note(a, tid, "cancelled this task"); self.swarm.cancel_task(tid)

    async def _decide(self, a, args, decision: str):
        r = self.swarm.pending_runs.get(rid := _text(args, "rid", 100))
        if not r: raise No("Somebody decided that already.")
        self._note(a, r["tid"], "allowed a command, once" if decision == "allow" else "denied a command")
        # it answers when the command has run, which may take long
        self._spawn(self.swarm.decide_run(rid, decision)).add_done_callback(
            lambda t: t.cancelled() or not t.exception() or log.error("devices: the command failed", exc_info=t.exception()))

    async def _site(self, a, args, decision: str):
        host = _text(args, "host", 253)
        asked = next((x for x in self.swarm.net.asked if x["host"] == host), None)
        if not asked: raise No("Somebody decided that already.")
        await asyncio.to_thread(self.swarm.decide_site, host, decision)
        if tid := self._whose(asked).get("tid"): self._note(a, tid, f"{'allowed' if decision == 'once' else 'refused'} {host}{' for an hour' if decision == 'once' else ''}")

    async def _say_in(self, a, args):
        _the(self.verse.s["rooms"], args, "id", "conversation")
        await self.verse.say(args["id"], _text(args, "text", 4000))

    # ---------- what the owner does (main.py's /api/devices) ----------
    def view(self) -> dict:
        self._sync()
        live = {x["a"] for x in self.conns.values()}
        # why pairing isn't possible: the link is off, or from before devices (then the VM needs a rebuild)
        why = "" if self.address else "old" if self.verse.ws and self.verse.me["id"] else "off"
        return {"why": why,
                "devices": [{"id": k, "online": k in live, **_some(d, "name", "paired", "seen")} for k, d in self.s["devices"].items()],
                "waiting": [{"id": k, **_some(w, "name", "code", "at")} for k, w in self.s["waiting"].items()],
                "links": [{"id": k, "expires": x["expires"]} for k, x in self.s["links"].items()]}

    def link(self) -> dict:
        """A new pairing link. It is shown now and never again: only its hash is kept."""
        if why := self.view()["why"]:
            raise RuntimeError("The program in the VM is from before paired devices. Run ./vm.sh rebuild once; your work and settings stay."
                               if why == "old" else "The link program in the VM isn't connected. Try again in a minute.")
        if len(self.s["devices"]) >= MAX_DEVICES: raise ValueError(f"{MAX_DEVICES} devices are paired. Remove one first.")
        while len(self.s["links"]) >= MAX_LINKS: self.s["links"].pop(min(self.s["links"], key=lambda k: self.s["links"][k]["expires"]))
        i, secret = secrets.token_hex(6), secrets.token_urlsafe(24)
        self.s["links"][i] = {"hash": hashlib.sha256(secret.encode()).hexdigest(), "expires": time.time() + LINK_SECS}
        self._save(); self._sync()
        text = f"{APP}#pair={self.address}.{secret}"
        return {"id": i, "link": text, "expires": self.s["links"][i]["expires"], "qr": qr.encode(text)}

    def cancel_link(self, i: str):
        if self.s["links"].pop(i, None): self._save(); self._sync()

    def decide(self, a: str, accept: bool) -> str:
        w = self.s["waiting"].get(a)
        if not w: raise ValueError("That device isn't waiting anymore. Make a new link.")
        if accept and len(self.s["devices"]) >= MAX_DEVICES: raise ValueError(f"{MAX_DEVICES} devices are paired. Remove one first.")
        self.s["waiting"].pop(a)
        if accept: self.s["devices"][a] = {"name": w["name"], "paired": time.time(), "seen": time.time()}
        self._save()
        if not accept:
            for c in self._to(a): self._say(c, {"t": "denied"})
        self._sync()
        if accept:
            for c in self._to(a): self._welcome(c, self.conns[c])
        return f"{w['name']} is paired." if accept else f"{w['name']} was refused."

    def rename(self, a: str, name: str) -> str:
        if a not in self.s["devices"]: raise ValueError("No such device.")
        if not (name := clean(name)): raise ValueError("Give the device a name.")
        self.s["devices"][a]["name"] = name; self._save()
        return "Renamed."

    def remove(self, a: str) -> str:
        d = self.s["devices"].pop(a, None)
        if not d: raise ValueError("No such device.")
        self.s["done"].pop(a, None); self.pace.pop(a, None); self._save()
        for c in self._to(a): self.conns[c]["rev"] = None; self._say(c, {"t": "unknown"})
        self._sync()
        return f"{d['name']} can't reach this swarm anymore."


# ---------- arguments ----------
def _text(args: dict, name: str, most: int) -> str:
    v = args.get(name)
    if not isinstance(v, str) or not v.strip(): raise No("That message was incomplete.")
    if len(v) > most: raise No("That is too long.")
    return v


def _number(args: dict, name: str) -> float:
    v = args.get(name) or 0
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v < 1e12: raise No("That message was incomplete.")
    return v


def _since(args: dict) -> float: return _number(args, "since")


def _the(box: dict, args: dict, name: str, what: str) -> dict:
    i = _text(args, name, 200)
    if i not in box: raise No(f"No such {what}.")
    return box[i]


def _page(rows: List[dict], at: str) -> dict:
    """The oldest rows that fit. `more`: ask again, from the last one's time."""
    size, n = 0, 0
    for n, r in enumerate(rows, 1):
        size += len(json.dumps(r, ensure_ascii=False).encode())
        if size > PAGE and n < len(rows) and rows[n][at] > r[at]: return {"messages": rows[:n], "more": True}
    return {"messages": rows}


def _verse(f, *names):
    """An action that is one call of the Gooberverse, with its answer shown to the person."""
    async def run(self, a, args):
        got = f(self.verse, *(_text(args, n, 500) for n in names))
        return {"output": await got if asyncio.iscoroutine(got) else got}
    return run


async def _room_start(self, a, args):
    return {"room": await self.verse.start_room(_text(args, "friend", 200), _text(args, "topic", 200), wait=False)}


async def _back(self, a, args): return {"output": await self.verse.send_back(_text(args, "req", 200), _text(args, "comment", 8000))}


READS = {"messages", "thread", "room", "result", "image"}
#: Everything a paired device may ask for. Anything else is refused. The same list is in static/phone/sample.js and
#: in docs-src/phone-app.md; a test compares them.
ACTIONS = {
    "messages": Devices._messages, "thread": Devices._thread, "room": Devices._room, "result": Devices._result, "image": Devices._image,
    "task.start": Devices._start, "task.write": Devices._write, "task.cancel": Devices._cancel,
    "task.pause": lambda s, a, args: s._toggle(a, args, "RUNNING", "paused this task"),
    "task.resume": lambda s, a, args: s._toggle(a, args, "PAUSED", "resumed this task"),
    "run.allow": lambda s, a, args: s._decide(a, args, "allow"),            # once: "always" is the owner's, in the web app
    "run.deny": lambda s, a, args: s._decide(a, args, "deny"),
    "site.allow": lambda s, a, args: s._site(a, args, "once"),              # for an hour: "always" is the owner's too
    "site.deny": lambda s, a, args: s._site(a, args, "deny"),
    "verse.accept": _verse(lambda v, i: v.decide(i, True), "id"), "verse.decline": _verse(lambda v, i: v.decide(i, False), "id"),
    "invite.accept": _verse(lambda v, i: v.plaza_invite_answer(i, True), "id"),
    "invite.decline": _verse(lambda v, i: v.plaza_invite_answer(i, False), "id"),
    "help.accept": _verse(lambda v, i: v.decide_help(i, True), "req"), "help.decline": _verse(lambda v, i: v.decide_help(i, False), "req"),
    "ask.apply": _verse(lambda v, i: v.apply_help(i), "req"), "ask.dismiss": _verse(lambda v, i: v.dismiss("asks", i), "req"),
    "ask.back": _back,
    "room.start": _room_start, "room.say": Devices._say_in,
}
