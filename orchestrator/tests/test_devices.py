"""Paired devices (#287, #288): who gets in, what a device sees, and what it may do. The daemon and the phone are played
by the test; swarm, database and Gooberverse are the real ones, in a temporary folder."""
import asyncio
import base64
import json
import re
import sys
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import devices as D       # noqa: E402
import link as L          # noqa: E402
import qr                 # noqa: E402
from harness import Harness  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PHONE, OTHER, FRIEND = "a" * 52, "b" * 52, "f" * 64
SECRET = "sk-very-secret-0123456789"


class Wire:
    """The daemon's end of the socket."""
    peer = (0, 0, 0)

    def __init__(self): self.inbox, self.sent, self.n = asyncio.Queue(), [], 0
    async def accept(self): pass

    async def receive_text(self):
        m = await self.inbox.get()
        if m is None: raise ConnectionError
        return json.dumps(m)

    async def send_text(self, text):
        if len(text.encode()) > 1024 * 1024: raise ValueError
        self.sent.append(json.loads(text))
    def say(self, **m): self.inbox.put_nowait(m)


class Phone:
    def __init__(self, w, address=PHONE):
        self.w, self.a, self.ids = w, address, 0
        w.wire.n += 1; self.c = w.wire.n
        w.wire.say(t="dev_open", c=self.c, a=address)

    def say(self, **m): self.w.wire.say(t="dev", c=self.c, m=m)
    def hello(self, **m): self.say(**{"t": "hello", "v": 1, "name": "Pixel", **m})
    @property
    def got(self): return [m["m"] for m in self.w.wire.sent if m["t"] == "dev" and m["c"] == self.c]

    async def wait(self, f, what="an answer"):
        for _ in range(400):
            for m in self.got:
                if f(m): return m
            await asyncio.sleep(0.01)
        raise AssertionError(f"never got {what}: {json.dumps(self.got)[:2000]}")

    async def t(self, kind): return await self.wait(lambda m: m["t"] == kind, kind)

    async def do(self, a, _id=None, **args):
        self.ids += 1; i = _id or f"i{self.c}-{self.ids}"
        self.say(t="do", id=i, a=a, args=args)
        return await self.wait(lambda m: m.get("id") == i, f"the answer to {a}")

    def state(self):
        """What the app has after all patches (device.js does the same)."""
        have, rev = None, None
        for m in self.got:
            if m["t"] != "state": continue
            if "base" in m:
                assert m["base"] == rev, "a change on top of something the device doesn't have"
                have = merge(have, m["d"])
            else: have = m["d"]
            rev = m["rev"]
        return have, rev


def merge(base, patch):
    if not isinstance(patch, dict): return patch
    out = dict(base) if isinstance(base, dict) else {}
    for k, v in patch.items():
        if v is None: out.pop(k, None)
        else: out[k] = merge(out.get(k), v)
    return out


class World:
    def __init__(self, h, folder):
        self.h, self.swarm, self.shots = h, h.swarm, folder / "shots"
        self.notes = []; self.start()

    def start(self):
        self.verse = L.Verse()
        self.verse.swarm = self.swarm
        self.dev = self.verse.devices = D.Devices(self.swarm, self.verse, self.shots, notify=self.notes.append)
        self.dev.attach(); self.connect()

    def connect(self):
        self.wire = Wire()
        self.serving = asyncio.create_task(self.verse.serve(self.wire))
        self.wire.say(t="hello", id="1" * 64, ticket="t")
        self.wire.say(t="dev_addr", a="z" * 52)

    async def restart(self):
        """The orchestrator restarts: only what was saved is left."""
        self.wire.inbox.put_nowait(None); await self.serving
        for t in list(self.dev._tasks): t.cancel()
        await asyncio.sleep(0); self.start(); await self.up()

    async def up(self):
        for _ in range(200):
            if self.dev.address: return
            await asyncio.sleep(0.005)

    def link(self): return re.search(r"#pair=[a-z0-9]{52}\.([\w-]{16,64})$", self.dev.link()["link"])[1]

    async def pair(self, address=PHONE):
        p = Phone(self, address); p.hello(secret=self.link())
        await p.t("waiting"); self.dev.decide(address, True); await p.t("state")
        return p

    def allowed(self): return [m for m in self.wire.sent if m["t"] == "devices"][-1]


@asynccontextmanager
async def world(**kw):
    async with Harness(**kw) as h:
        folder = Path(h._tmp.name)
        with mock.patch.object(D, "STATE", folder / "c" / "devices.json"), mock.patch.object(L, "STATE", folder / "c" / "verse.json"):
            w = World(h, folder); await w.up()
            try: yield w
            finally:
                for t in list(w.dev._tasks) + [w.serving]: t.cancel()
                await asyncio.sleep(0.01)


class Pairing(unittest.IsolatedAsyncioTestCase):
    async def test_a_link_a_code_and_the_owners_yes(self):
        async with world() as w:
            self.assertEqual(w.allowed(), {"t": "devices", "ids": [], "pairing": False})
            made = w.dev.link()
            self.assertEqual(made["qr"], qr.encode(made["link"]))
            await asyncio.sleep(0.02); self.assertTrue(w.allowed()["pairing"])
            p = Phone(w); p.hello(secret=made["link"].rsplit(".", 1)[1], name="Pixel\u202e\n 9")
            code = (await p.t("waiting"))["code"]
            view = w.dev.view()
            self.assertEqual([(x["name"], x["code"], x["id"]) for x in view["waiting"]], [("Pixel 9", code, PHONE)])
            self.assertEqual(view["links"], []); self.assertEqual(len(w.notes), 1)
            p.say(t="do", id="x", a="task.start", args={"goal": "early"}); p.say(t="resync")
            await asyncio.sleep(0.05)
            self.assertEqual([m["t"] for m in p.got], ["waiting"]); self.assertEqual(w.swarm.tasks, {})
            w.dev.decide(PHONE, True); await p.t("state")
            self.assertEqual([m["t"] for m in p.got], ["waiting", "welcome", "state"])
            self.assertEqual(w.allowed(), {"t": "devices", "ids": [PHONE], "pairing": False})
            self.assertEqual(D.STATE.stat().st_mode & 0o777, 0o600)

    async def test_links_that_do_not_work(self):
        async with world() as w:
            used = w.link(); p = Phone(w); p.hello(secret=used); await p.t("waiting")
            for secret in (used, "x" * 32, "", None, 7):
                o = Phone(w, OTHER); o.hello(secret=secret)
                await o.wait(lambda m: m["t"] == ("expired" if secret and secret != 7 else "unknown"), str(secret))
            old = w.link(); next(iter(w.dev.s["links"].values()))["expires"] = 1
            o = Phone(w, OTHER); o.hello(secret=old); await o.t("expired")
            made = w.dev.link(); w.dev.cancel_link(made["id"])
            o = Phone(w, OTHER); o.hello(secret=made["link"].rsplit(".", 1)[1]); await o.t("expired")
            self.assertEqual(list(w.dev.s["waiting"]), [PHONE])
            self.assertNotIn(used, D.STATE.read_text())
            for _ in range(9): w.link()
            self.assertEqual(len(w.dev.s["links"]), D.MAX_LINKS)

    async def test_refused_and_too_late(self):
        async with world() as w:
            p = Phone(w); p.hello(secret=w.link()); await p.t("waiting")
            w.dev.decide(PHONE, False); await p.t("denied")
            self.assertEqual(w.dev.view()["devices"], [])
            await asyncio.sleep(0.02); self.assertFalse(w.allowed()["pairing"])
            p = Phone(w); p.hello(secret=w.link()); await p.t("waiting")
            w.dev.s["waiting"][PHONE]["at"] -= D.WAIT_SECS + 1
            w.dev.view(); await p.t("expired")
            with self.assertRaises(ValueError): w.dev.decide(PHONE, True)

    async def test_a_restart_in_the_middle(self):
        async with world() as w:
            p = Phone(w); p.hello(secret=(s := w.link())); code = (await p.t("waiting"))["code"]
            await w.restart()
            self.assertTrue(w.allowed()["pairing"])
            p = Phone(w); p.hello(secret=s); self.assertEqual((await p.t("waiting"))["code"], code)
            w.dev.decide(PHONE, True); await p.t("welcome")
            await w.restart()
            p = Phone(w); p.hello(); await p.t("state")

    async def test_removed_while_connected_and_while_away(self):
        async with world() as w:
            p = await w.pair()
            w.dev.remove(PHONE); await p.t("unknown")
            self.assertEqual(w.allowed()["ids"], [])
            n = len(p.got); p.say(t="do", id="1", a="messages", args={}); p.say(t="resync"); w.h.task("new")
            await asyncio.sleep(1.1); self.assertEqual(len(p.got), n)
            p = Phone(w); p.hello(); await p.t("unknown")

    async def test_a_friend_is_not_a_device_and_the_other_way(self):
        async with world() as w:
            w.verse.s["friends"][FRIEND] = {"name": "Friend", "color": "#112233"}
            for a in (FRIEND, FRIEND[:52]):
                p = Phone(w, a); p.hello(); await asyncio.sleep(0.05)
                self.assertIn([m["t"] for m in p.got], ([], ["unknown"]))
            await w.pair()
            self.assertNotIn(PHONE, w.verse.s["friends"])

    async def test_other_versions_and_the_owners_name(self):
        async with world() as w:
            await w.pair(); w.dev.rename(PHONE, " My phone "); self.assertEqual(w.dev.view()["devices"][0]["name"], "My phone")
            for v, side in ((2, "swarm"), (0, "app"), (None, "app"), ("1", "app")):
                p = Phone(w); p.hello(v=v); self.assertEqual((await p.t("update"))["side"], side)

    async def test_a_vm_from_before_devices_says_so(self):
        async with world() as w:
            w.dev.address = ""
            self.assertEqual(w.dev.view()["why"], "old")
            with self.assertRaisesRegex(RuntimeError, "vm.sh rebuild"): w.dev.link()


class Seeing(unittest.IsolatedAsyncioTestCase):
    async def test_the_whole_state_and_nothing_private(self):
        async with world() as w:
            tid = w.h.task("Make it fast"); t = w.swarm.tasks[tid]
            t.update(worktree=f"/home/x/{SECRET}", files=[SECRET], asking={"agent": "BLOOP", "sub": SECRET}, repo="own/er")
            w.swarm.settings["run_allow"] = [SECRET]; w.swarm.agents.read_env_file = lambda: {"KEY": SECRET}
            w.swarm.pending_runs["r1"] = {"id": "r1", "tid": tid, "agent": "BLOOP", "cmd": "make", "sub": SECRET, "ts": 1, "sites": [SECRET], "expires": 9}
            v = w.verse.s
            v["friends"][FRIEND] = {"name": "Ann", "color": "#112233", "cx": SECRET, "talk": {"on": True, "x": SECRET}}
            v["invites"][SECRET] = {"expires": time.time() + 99, "created": 1}
            v["requests"]["q"] = {"name": "Bo", "color": "#112233", "secret": SECRET, "at": 5, "cx": SECRET}
            v["pinv"]["p"] = {"name": "Cy", "color": "#112233", "link": SECRET, "at": 6}
            v["rooms"]["c"] = {"friend": FRIEND, "topic": "T", "msgs": [{"id": SECRET, "who": "Ann", "side": "them", "text": "hi", "at": 7}], "at": 7}
            v["help"]["h"] = {"from": FRIEND, "brief": "b", "files": {"a.py": SECRET}, "status": "new", "at": 8, "folder": SECRET}
            v["asks"]["a"] = {"friend": FRIEND, "brief": "b", "files": [SECRET], "map": SECRET, "repo": SECRET, "status": "done", "at": 9,
                              "result": {"files": {"b.py": SECRET}, "deleted": [], "summary": "ok"}}
            p = await w.pair(); s, _ = p.state()
            self.assertNotIn(SECRET, json.dumps(p.got))
            self.assertEqual(set(s), {"swarm", "tasks", "runs", "sites", "verse"})
            self.assertEqual(set(s["tasks"][tid]), {"goal", "result", "last", "active", "participants", "status", "lead", "kind", "created_at", "repo", "asking"})
            self.assertEqual({k: v for k, v in s["runs"]["r1"].items() if k not in ("yes", "no")}, {"tid": tid, "agent": "BLOOP", "goal": "Make it fast", "cmd": "make", "at": 1, "expires": 9})
            self.assertIn("It runs once", s["runs"]["r1"]["yes"])
            self.assertEqual(s["verse"]["requests"], {"q": {"name": "Bo", "color": "#112233", "at": 5}})
            self.assertEqual(s["verse"]["invites"], {"p": {"name": "Cy", "color": "#112233", "at": 6}})
            self.assertEqual(s["verse"]["rooms"]["c"]["last"], {"who": "Ann", "side": "them", "text": "hi", "at": 7})
            self.assertEqual(s["verse"]["asks"]["a"]["result_files"], ["b.py"])
            self.assertEqual(s["verse"]["help"]["h"]["files"], ["a.py"])

    async def test_changes_add_up_also_after_a_gap(self):
        async with world() as w:
            p = await w.pair(); _, rev = p.state()
            tid = w.h.task("One"); w.swarm.log_msg("BLOOP", "USER", "REPLY", "hi", tid)
            await p.wait(lambda m: m["t"] == "state" and tid in m["d"].get("tasks", {}), "the change")
            self.assertEqual(p.state()[0], w.dev.snapshot())
            _, rev = p.state(); w.wire.say(t="dev_gone", c=p.c)
            w.swarm.tasks[tid]["status"] = "DONE"; w.dev._look()
            q = Phone(w); q.hello(rev=rev); m = await q.t("state")
            self.assertEqual((m["base"], m["d"]), (rev, {"tasks": {tid: {"status": "DONE"}}}))
            q = Phone(w); q.hello(rev="somethingold.9"); self.assertNotIn("base", await q.t("state"))
            q.say(t="resync"); await asyncio.sleep(0.05); self.assertEqual([m["t"] for m in q.got], ["welcome", "state", "state"])
            self.assertNotIn("base", q.got[-1])

    def test_patches(self):
        a = {"x": 1, "l": [1], "o": {"p": 1, "q": {"r": 2}}, "gone": {"y": 1}}
        b = {"x": 2, "l": [], "o": {"p": 1, "q": {"s": 3}}, "n": {"z": [{}]}}
        self.assertEqual(merge(a, D.diff(a, b)), b); self.assertEqual(D.diff(a, a), {})
        self.assertEqual(D.diff(a, b)["o"], {"q": {"r": None, "s": 3}})


class Doing(unittest.IsolatedAsyncioTestCase):
    def test_the_same_list_everywhere(self):
        js = (ROOT / "orchestrator/static/phone/sample.js").read_text().split("export const ACTIONS = {")[1].split("\n};")[0]
        self.assertEqual({a or b for a, b in re.findall(r"^  (?:'([\w.]+)'|(\w+)):", js, re.M)}, set(D.ACTIONS))
        doc = (ROOT / "docs-src/phone-app.md").read_text().split("Actions that read:")[1]
        for a in D.ACTIONS: self.assertIn(f"`{a}", doc)

    async def test_tasks(self):
        async with world() as w:
            w.swarm._elect_lead = w.swarm._give_worktree = mock.AsyncMock(); p = await w.pair()
            tid = (await p.do("task.start", goal="Fix it"))["d"]["task_id"]; t = w.swarm.tasks[tid]
            self.assertEqual(t["goal"], "Fix it")
            t["lead"] = "BLOOP"
            self.assertEqual((await p.do("task.pause", tid=tid))["t"], "ok"); self.assertEqual(t["status"], "PAUSED")
            await p.do("task.pause", tid=tid); self.assertEqual(t["status"], "PAUSED", "twice is still paused")
            await p.do("task.resume", tid=tid); self.assertEqual(t["status"], "RUNNING")
            await p.do("task.write", tid=tid, text="And æøå")
            msgs = (await p.do("messages", tid=tid, since=0))["d"]["messages"]
            self.assertEqual(set(msgs[0]), {"ts", "sender", "target", "kind", "body"})
            self.assertIn("And æøå", [m["body"] for m in msgs]); self.assertIn("📱 Pixel paused this task", [m["body"] for m in msgs])
            self.assertEqual((await p.do("messages", tid=tid, since=msgs[-1]["ts"]))["d"]["messages"], [])
            await p.do("task.cancel", tid=tid); self.assertEqual(t["status"], "CANCELLED")

    async def test_a_command_once_and_never_always(self):
        async with world() as w:
            p = await w.pair(); tid = w.h.task(); w.swarm._run = mock.AsyncMock(return_value="ran")
            allow = list(w.swarm.settings["run_allow"])
            for rid in ("r1", "r2"): w.swarm.pending_runs[rid] = {"id": rid, "tid": tid, "agent": "BLOOP", "cmd": "ls", "sub": "", "ts": 1}
            self.assertEqual((await p.do("run.allow", rid="r1", decision="always", pattern="*"))["t"], "ok")
            await p.do("run.deny", rid="r2"); await asyncio.sleep(0.05)
            w.swarm._run.assert_awaited_once(); self.assertEqual(w.swarm.settings["run_allow"], allow)
            self.assertIn("already", (await p.do("run.allow", rid="r1"))["why"])

    async def test_a_stopped_site_for_an_hour_and_never_always(self):
        async with world() as w:
            p = await w.pair(); tid = w.h.task(); before = dict(w.swarm.settings)
            w.swarm.net._ask = mock.Mock(side_effect=OSError)
            w.swarm.net.command_blocked(["a.com:443"], f"{tid}~BLOOP~run"); w.swarm.net.command_blocked(["b.com:443"], "gone~~")
            s = w.dev.snapshot()["sites"]
            self.assertEqual({k: s["a.com"].get(k) for k in ("agent", "tid", "by", "what")}, {"agent": "BLOOP", "tid": tid, "by": "command", "what": "Not a site I know"})
            self.assertGreater(s["a.com"]["expires"], time.time()); self.assertFalse({"agent", "tid", "goal"} & set(s["b.com"]))
            self.assertEqual((await p.do("site.allow", host="a.com", decision="always"))["t"], "ok")
            self.assertIn("a.com", w.swarm.net.command_sites()); self.assertEqual(w.swarm.settings["run_sites"], before["run_sites"])
            self.assertIn("already", (await p.do("site.allow", host="evil.com"))["why"])
            await p.do("site.deny", host="b.com"); self.assertIn("b.com", w.swarm.settings["net_denied"]); self.assertEqual(w.dev.snapshot()["sites"], {})

    async def test_the_same_id_runs_once_also_after_a_restart(self):
        async with world() as w:
            p = await w.pair(); one = await p.do("task.start", _id="same", goal="Once")
            q = Phone(w); q.hello(); await q.t("welcome")
            self.assertEqual(await q.do("task.start", _id="same", goal="Once"), one)
            await w.restart(); p = Phone(w); p.hello(); await p.t("welcome")
            self.assertEqual(await p.do("task.start", _id="same", goal="Once"), one)
            self.assertEqual(len(w.swarm.tasks), 1)
            w.dev.s["done"][PHONE].append(["cut", None])       # the swarm stopped while it did this
            self.assertIn("restarted", (await p.do("task.start", _id="cut", goal="Once"))["why"])
            self.assertEqual(len(w.swarm.tasks), 1)

    async def test_two_at_once_with_the_same_id(self):
        async with world() as w:
            p = await w.pair(); go = asyncio.Event(); real = w.swarm.submit_task

            async def slow(*a): await go.wait(); return await real(*a)
            w.swarm.submit_task = slow
            p.say(t="do", id="s", a="task.start", args={"goal": "x"}); p.say(t="do", id="s", a="task.start", args={"goal": "x"})
            await asyncio.sleep(0.05); self.assertFalse([m for m in p.got if m.get("id") == "s"], "both wait"); go.set()
            await p.wait(lambda m: sum(x.get("id") == "s" for x in p.got) == 2, "two answers")
            self.assertEqual([m["t"] for m in p.got if m.get("id") == "s"], ["ok", "ok"]); self.assertEqual(len(w.swarm.tasks), 1)

    async def test_everything_else_is_refused(self):
        async with world() as w:
            p = await w.pair(); tid = w.h.task(); before = json.dumps([w.verse.s, w.swarm.settings])
            for a in ("task.delete", "settings", "run.always", "friend.remove", "__class__", "", None, ["messages"], {"a": 1}):
                m = await p.do(a); self.assertEqual((a, m["t"]), (a, "no"))
            for a, args in [("task.start", {}), ("task.start", {"goal": "  "}), ("task.start", {"goal": 5}), ("task.start", {"goal": "x" * 60000}),
                            ("messages", {"tid": "nope"}), ("messages", {"tid": tid, "since": "x"}), ("messages", {"tid": tid, "since": -1}), ("task.write", {"tid": tid}),
                            ("room.say", {"id": "no", "text": "x"}), ("room.start", {"friend": "no", "topic": "x"}), ("verse.accept", {"id": "no"}),
                            ("ask.apply", {"req": "no"}), ("result", {"req": "no"}), ("help.accept", {"req": "no"}), ("invite.accept", {"id": "no"})]:
                m = await p.do(a, **args); self.assertEqual((a, m["t"]), (a, "no")); self.assertTrue(m["why"])
            p.say(t="do", id="z", a="task.start", args=[1]); self.assertEqual((await p.wait(lambda m: m.get("id") == "z"))["t"], "no")
            for bad in ({"t": "do"}, {"t": "do", "id": 5, "a": "messages"}, {"t": "devices", "ids": []}, {}): p.say(**bad)
            self.assertEqual((await p.do("messages", tid=tid))["t"], "ok", "the link still works")
            self.assertEqual(json.dumps([w.verse.s, w.swarm.settings]), before); self.assertEqual(len(w.swarm.tasks), 1)

    async def test_a_flood_of_changes_is_stopped(self):
        async with world() as w:
            p = await w.pair(); tid = w.h.task()
            with mock.patch.object(D, "PER_MIN", 3):
                got = [(await p.do("task.pause", tid=tid))["t"] for _ in range(5)]
            self.assertEqual(got, ["ok"] * 3 + ["no"] * 2)
            self.assertEqual((await p.do("messages", tid=tid))["t"], "ok")

    async def test_pictures_only_from_the_shots(self):
        async with world() as w:
            p = await w.pair(); (w.shots / "t").mkdir(parents=True)
            (w.shots / "t/1.png").write_bytes(b"x" * (D.PIECE + 5)); (w.shots / "t/k.txt").write_text(SECRET)
            (w.shots.parent / "out.png").write_text(SECRET); (w.shots / "t/l.png").symlink_to(w.shots.parent / "out.png")
            a, b = [(await p.do("image", src="/shots/t/1.png", **{"from": n, "size": 10 ** 9}))["d"] for n in (0, D.PIECE)]
            self.assertEqual((a["type"], a["size"], len(a["b64"]), b["b64"]), ("image/png", D.PIECE + 5, 349528, "eHh4eHg="))
            (w.shots / "t/v.mp4").write_bytes(b"film"); (w.shots / "t/d.svg").write_text("<svg/>")
            (w.shots / "t/s.mp3").write_bytes(b"tune")
            for src, kind, data in (("/shots/t/v.mp4", "video/mp4", b"film"), ("/shots/t/s.mp3", "audio/mpeg", b"tune"), ("/shots/t/d.svg", "image/svg+xml", b"<svg/>")):
                d = (await p.do("image", src=src))["d"]
                self.assertEqual((d["type"], base64.b64decode(d["b64"])), (kind, data))
            for src in ("/shots/../out.png", "/shots/t/k.txt", "/shots/t/l.png", "/shots//etc/passwd", "/etc/hosts", "/shots/", "/shots/t/2.png", "/shots/\0.png"):
                self.assertEqual((src, (await p.do("image", src=src))["t"]), (src, "no"))

    async def test_a_long_history_comes_in_parts(self):
        async with world() as w:
            p = await w.pair(); tid = w.h.task()
            for n in range(60): w.swarm.log_msg("BLOOP", "USER", "REPLY", f"{n} " + "ø" * 9000, tid)
            since, got, parts = 0, [], 0
            while True:
                d = (await p.do("messages", tid=tid, since=since))["d"]; got += d["messages"]; parts += 1
                if not d.get("more"): break
                since = got[-1]["ts"]
            self.assertEqual([m["body"].split()[0] for m in got], [str(n) for n in range(60)]); self.assertGreater(parts, 3)

    async def test_conversations(self):
        async with world() as w:
            w.verse.s["friends"][FRIEND] = {"name": "Ann", "color": "#112233"}
            w.verse.send = mock.AsyncMock(return_value={"t": "ok"}); w.verse._maybe_reply = mock.AsyncMock(); w.verse._guard = lambda: P_Guard()
            p = await w.pair(); room = (await p.do("room.start", friend=FRIEND, topic="Tests"))["d"]["room"]
            await asyncio.sleep(0.05); self.assertEqual((await p.do("room.say", id=room, text="Hello"))["t"], "ok")
            msgs = (await p.do("room", id=room, since=0))["d"]["messages"]
            self.assertEqual([m["text"] for m in msgs], ["Let's talk about: Tests", "Hello"]); self.assertNotIn("id", msgs[0])

    async def test_a_conversation_with_help_in_it(self):
        async with world() as w:
            w.verse.s["friends"][FRIEND] = {"name": "Ann", "color": "#112233"}
            w.verse.send = mock.AsyncMock(return_value={"t": "ok", "posted": True}); w.verse._maybe_reply = mock.AsyncMock(); w.verse._guard = lambda: P_Guard()
            p = await w.pair(); room = (await p.do("room.start", friend=FRIEND, topic="Tests"))["d"]["room"]; await asyncio.sleep(0.05)
            w.verse._on_help(FRIEND, {"req": "a" * 10, "room": room, "brief": "Look", "files": {"a.py": SECRET}})
            await p.do("help.decline", req="a" * 10)
            d = (await p.do("thread", id=room))["d"]
            self.assertEqual([(e["k"], e["side"], e.get("status"), e.get("state")) for e in d["entries"]],
                             [("say", "us", None, "waits"), ("help", "them", "declined", None), ("step", "us", "declined", "waits")])
            self.assertNotIn(SECRET, json.dumps(d)); self.assertNotIn("more", d)
            self.assertEqual(d["n"], w.dev.snapshot()["verse"]["rooms"][room]["n"])
            w.verse.s["rooms"][room]["msgs"] = [{"who": "🧑 Ann", "side": "them", "text": f"{i} " + "ø" * 3900, "at": i} for i in range(1, 101)]
            d = (await p.do("thread", id=room, most=100))["d"]
            self.assertTrue(d["more"]); self.assertLess(len(json.dumps(d, ensure_ascii=False).encode()), D.PAGE + 9000)
            self.assertEqual(d["entries"][-1]["status"], "declined")                 # the newest, never the oldest
            self.assertEqual(len((await p.do("thread", id=room, most=5))["d"]["entries"]), 5)

    async def test_the_changes_fit_in_one_answer(self):
        async with world() as w:
            w.verse.s["friends"][FRIEND] = {"name": "Ann", "color": "#112233"}
            w.verse.s["asks"]["a"] = {"friend": FRIEND, "brief": "b", "files": [], "status": "done", "at": 9, "log": [],
                                      "result": {"files": {"a.py": "x = 1\n", "b.py": "ø\"\n" * 100_000, "c.py": "y\n"}, "deleted": [], "summary": "ok"}}
            p = await w.pair(); d = (await p.do("result", req="a", changes=True))["d"]
            self.assertIn("+x = 1", d["changes"]["a.py"]); self.assertIn("The rest is in the web app", d["changes"]["b.py"]); self.assertEqual(len(d["changes"]), 3)
            self.assertLess(len(json.dumps(d, ensure_ascii=False).encode()), 262_144)
            self.assertIn("a.py", (await p.do("result", req="a"))["d"]["files"])      # an app from before asks for the files

    async def test_a_slow_action_is_answered_in_time(self):
        async with world() as w:
            w.verse.s["requests"]["q"] = {"name": "Bo", "color": "#112233", "secret": "x", "at": 1}
            async def slow(*a): await asyncio.sleep(5)
            w.verse._quiet_send = slow; p = await w.pair()
            with mock.patch.object(D, "SOON", 0.05): self.assertEqual((await p.do("verse.accept", id="q"))["t"], "ok")
            self.assertIn("q", w.verse.s["friends"])


class P_Guard:
    def check(self, text): return text, False
    def has(self, text): return False


class QR(unittest.TestCase):
    def test_known_codes(self):
        """These were compared with another encoder and read back by a decoder when they were made."""
        import hashlib
        h = lambda t: hashlib.sha256("".join(qr.encode(t)).encode()).hexdigest()[:16]
        self.assertEqual([len(qr.encode("x" * n)) for n in (10, 60, 126, 134)], [21, 33, 41, 41])
        self.assertEqual([h("x" * n) for n in (10, 60, 126)], GOLDEN)
        with self.assertRaises(ValueError): qr.encode("x" * 135)


GOLDEN = ['7f6b6d5c35eacbe2', '46ce7fb396051eff', 'b715204581d47c39']

if __name__ == "__main__":
    unittest.main()
