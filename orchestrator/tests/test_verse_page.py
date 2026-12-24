"""The Gooberverse page: what waits for the owner (#195), and the page itself in a browser with two swarms behind it.

The browser part is skipped without node, Playwright and a Chromium for it, unless PHONE_BROWSER=required."""
import asyncio
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from fake_link import until  # noqa: E402
from test_phone_app import BROWSER, NODE  # noqa: E402
from test_two_swarms import TwoSwarms  # noqa: E402
from verse_web import Web  # noqa: E402
import subprocess  # noqa: E402

CAN_BROWSE = os.environ.get("PHONE_BROWSER") == "required" or bool(
    NODE and subprocess.run([NODE, "-e", BROWSER], capture_output=True).returncode == 0)


class Waiting(TwoSwarms):
    """Ann's side is the page. Bob is her friend."""
    boat = "print('boat')\n"

    def needs(self):
        s = self.ann.verse.state()
        return [(x["kind"], x["name"]) for x in s["needs"]]

    async def ann_asks(self, brief="Fix the typo"):
        before = set(self.ann.s["asks"])
        await self.ann.verse.ask_help(self.ann.id_of(self.bob), brief, ["boat.py"])
        return next(iter(set(self.ann.s["asks"]) - before))

    async def bob_answers(self, req, status="DONE", text="print('boat')\n", summary="Fixed it"):
        await self.bob.verse.decide_help(req, True)
        h = self.bob.s["help"][req]
        (Path(h["folder"]) / "boat.py").write_text(text)
        self.bob.swarm.finish(h["tid"], status, summary)
        await until(lambda: self.ann.s["asks"][req]["status"] not in ("sent", "working"))

    async def everything(self):
        """One of each kind, oldest first: a result, a help request, an invite from the plaza, a connect request."""
        await self.befriend()
        (self.ann.repo / "boat.py").write_text("print('bota')\n")
        await self.bob_answers(await self.ann_asks(), text=self.boat)
        await self.bob.verse.ask_help(self.bob.id_of(self.ann), "Look at my parser", [])
        self.ann.verse.invite()
        secret = next(k for k, v in self.ann.s["invites"].items() if not v.get("used"))
        await self.stranger("c" * 64, "Cy", plaza_invite="https://x/join.html#endpoint" + "a" * 20 + ".secret-123456")
        await self.stranger("d" * 64, "Dee", secret=secret, line="Boats " + "and trains " * 12)

    async def stranger(self, iroh, name, **knock):
        return await self.ann.verse._on_msg(iroh, {"t": "knock", "name": name, "color": "#123456", **knock})


class NeedsYou(Waiting):
    async def test_empty(self): self.assertEqual(self.needs(), [])

    async def test_one_of_each_newest_first(self):
        await self.everything()
        self.assertEqual(self.needs(), [("connect", "Dee"), ("plaza", "Cy"), ("help", "bob"), ("result", "bob")])
        result = self.ann.verse.state()["needs"][-1]
        self.assertEqual((result["brief"], result["files"], result["summary"], result["online"]), ("Fix the typo", ["boat.py"], "Fixed it", True))

    async def test_a_friend_who_is_offline(self):
        await self.befriend()
        await self.bob.verse.ask_help(self.bob.id_of(self.ann), "Look at my parser", [])
        self.ann.verse.peers[self.ann.id_of(self.bob)]["online"] = False
        (x,) = self.ann.verse.state()["needs"]
        self.assertEqual((x["kind"], x["online"]), ("help", False))

    async def test_answered_things_leave(self):
        await self.everything()
        v = self.ann.verse
        await v.decide("d" * 64, False)
        await v.plaza_invite_answer("c" * 64, False)
        await v.decide_help(next(iter(self.ann.s["help"])), False)
        self.assertEqual(self.needs(), [("result", "bob")])
        v.apply_help(next(iter(self.ann.s["asks"])))
        self.assertEqual(self.needs(), [])

    async def test_nothing_to_decide_about_a_failed_or_withheld_result(self):
        await self.befriend()
        (self.ann.repo / "boat.py").write_text("print('bota')\n")
        await self.bob_answers(await self.ann_asks(), "FAILED")
        self.bob.swarm.agents.read_env_file = lambda: {"X_API_KEY": "sk-abcdefghij0123456789"}
        await self.bob_answers(await self.ann_asks("Again"), text="9876543210jihgfedcba-ks\n")
        self.assertEqual(sorted(a["status"] for a in self.ann.verse.state()["asks"]), ["failed", "withheld"])
        self.assertEqual(self.needs(), [])

    async def test_a_muted_swarms_invite_does_not_show(self):
        await self.everything()
        v = self.ann.verse
        v.mute("c" * 64, True)
        self.assertNotIn(("plaza", "Cy"), self.needs())
        self.assertEqual(v.state()["plaza"]["invites"], [])       # the phone and Telegram read it here
        v.mute("c" * 64, False)
        self.assertIn(("plaza", "Cy"), self.needs())


@unittest.skipUnless(CAN_BROWSE, "needs Playwright and Chromium")
class InABrowser(Waiting):
    async def browse(self, name, **steps):
        web = Web(self.ann, steps)
        address = await web.start()
        run = await asyncio.create_subprocess_exec(NODE, str(HERE / "phone" / "verse.mjs"), address, name, *filter(None, [os.environ.get("PHONE_PICTURES")]),
                                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out, _ = await asyncio.wait_for(run.communicate(), 120)
        web.stop()
        self.assertEqual(run.returncode, 0, out.decode())
        return web

    async def test_needs_you(self):
        await self.browse("needs_you", everything=self.everything)
        self.assertEqual((self.ann.repo / "boat.py").read_text(), "print('boat')\n")

    async def test_conversation(self):
        await self.befriend()
        (self.ann.repo / "boat.py").write_text("print('bota')\n")
        await self.browse("conversation", **self.steps())

    async def test_the_plaza(self):
        await self.bob.verse.set_plaza(True, False, 6)
        self.bob.verse.set_me("bob", "#123456", "We build boats")
        async def bob_talks():
            for text, label in (("My boat leaks", "help"), ("Look at my boat", "show"), ("Nice weather", "")): await self.bob.verse.plaza_say(text, label=label)
        async def bob_invites(): await self.bob.verse.plaza_invite(next(iter(self.bob.verse.members)))
        await self.browse("the_plaza", bob_talks=bob_talks, bob_invites=bob_invites)
        self.assertEqual([(m["text"], m.get("label")) for m in self.bob.s["plaza_msgs"]][3:], [("Try tar", "help")])
        self.assertFalse(self.ann.s["plaza"]["on"])

    async def test_on_the_phone(self):
        async def everything():
            self.boat = "print('boat')\n# " + "long " * 60 + "\n"
            await self.everything()
        await self.browse("on_the_phone", everything=everything, **self.steps())
        self.assertEqual((self.ann.repo / "boat.py").read_text(), self.boat)

    def steps(self):
        """What happens on Bob's side, and to the line between them."""
        def room(): return max(self.bob.s["rooms"], key=lambda k: self.bob.s["rooms"][k]["at"])
        async def bob_says():
            v = self.bob.verse
            await v.say(room(), "I do")
            await v._post_room(room(), "Goose", "They float")
        async def bob_works(): await self.bob.verse.decide_help(next(iter(self.bob.s["help"])), True)
        async def bob_says_no(): await self.bob.verse.decide_help(next(iter(self.bob.s["help"])), False)
        async def bob_finishes():
            (h,) = self.bob.s["help"].values()
            (Path(h["folder"]) / "boat.py").write_text("print('boat')\n")
            self.bob.swarm.finish(h["tid"], "DONE", "Fixed it. " + "a_very_long_name_" * 12)
        async def ann_goose():
            env, self.ann.swarm.agents.read_env_file = self.ann.swarm.agents.read_env_file, lambda: {"X_API_KEY": "sk-abcdefghij0123456789"}
            for text in ("9876543210jihgfedcba-ks", "Boats sink too"): await self.ann.verse._post_room(room(), "Goose", text)
            self.ann.swarm.agents.read_env_file = env
        async def bob_is_old():
            d = self.bob.daemon
            await self.ann.verse._on_msg(d.id, {"t": "hi", "name": "bob"}, d.a)
        async def bob_sends_back():
            h, = (k for k, v in self.bob.s["asks"].items() if v["status"] == "done")
            await self.bob.verse.send_back(h, "Blue, not red")
        async def ann_finishes():
            h = max(self.ann.s["help"].values(), key=lambda h: h["at"])
            self.ann.swarm.finish(h["tid"], "DONE", "Painted it")
        async def bob_leaves():
            await self.bob.offline()
            self.see_bob(False)
        async def bob_returns():
            await self.bob.connect()
            self.see_bob(True)
        async def nobody():
            await bob_leaves()
            self.cx, self.friend()["cx"] = self.friend()["cx"], None
        async def bob_is_back():
            self.friend()["cx"] = self.cx
            await bob_returns()
        async def bob_asks(): await self.bob.verse.ask_help(self.bob.id_of(self.ann), "Paint my boat", [], room=room())
        return dict(bob_says=bob_says, bob_works=bob_works, bob_finishes=bob_finishes, bob_leaves=bob_leaves, bob_returns=bob_returns,
                    nobody=nobody, ann_goose=ann_goose, bob_says_no=bob_says_no, bob_is_old=bob_is_old, bob_sends_back=bob_sends_back, ann_finishes=ann_finishes, bob_is_back=bob_is_back, bob_asks=bob_asks)

    def friend(self): return self.ann.s["friends"][self.ann.id_of(self.bob)]

    def see_bob(self, online):
        """What Ann's daemon says when Bob comes or goes."""
        self.ann.daemon.tell(self.ann.daemon.named({"t": "peer", "id": self.bob.daemon.id, "online": online, "path": "direct", "rtt_ms": 1}, self.bob.daemon.id))


if __name__ == "__main__":
    unittest.main()
