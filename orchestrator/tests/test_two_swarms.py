"""Whole exchanges between two swarms: two Verses, joined by the stand-in daemon in fake_link.py (#244)."""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_link import Net, Side, until  # noqa: E402


class TwoSwarms(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = mock.patch.dict(os.environ, {"HOME": tmp.name})      # never this machine's own key files
        home.start()
        self.addCleanup(home.stop)
        self.net = Net()
        self.ann, self.bob = Side(self.net, Path(tmp.name), "ann"), Side(self.net, Path(tmp.name), "bob")
        await self.ann.start()
        await self.bob.start()

    async def befriend(self):
        """Bob uses Ann's invite, and she accepts."""
        await self.bob.verse.join(self.ann.verse.invite())
        await self.ann.verse.decide(self.ann.id_of(self.bob), True)
        await until(lambda: self.bob.has(self.ann))

    def texts(self, side, room=None):
        rooms = side.s["rooms"]
        return [m["text"] for m in rooms[room or next(iter(rooms))]["msgs"]]


class TestInvites(TwoSwarms):
    async def check_invite(self):
        link = self.ann.verse.invite()
        self.assertIn("Request sent", await self.bob.verse.join(link))
        self.assertEqual(self.ann.s["requests"][self.ann.id_of(self.bob)]["name"], "bob")
        self.assertEqual((self.ann.s["friends"], self.bob.s["friends"]), ({}, {}))   # nobody is a friend yet
        await self.ann.verse.decide(self.ann.id_of(self.bob), True)
        await until(lambda: self.bob.has(self.ann))
        self.assertEqual(self.ann.s["friends"][self.ann.id_of(self.bob)]["name"], "bob")
        self.assertEqual(self.bob.s["friends"][self.bob.id_of(self.ann)]["name"], "ann")
        self.assertFalse(self.bob.s["joining"] or self.ann.s["requests"])
        return link

    async def test_corvax_link(self):
        link = await self.check_invite()
        self.assertIn(f"#cx.{self.ann.daemon.a}.", link)
        self.assertEqual(self.ann.s["friends"][self.ann.id_of(self.bob)]["cx"], self.bob.daemon.cx)
        self.assertEqual(self.bob.s["friends"][self.bob.id_of(self.ann)]["cx"], self.ann.daemon.cx)

    async def test_the_daemon_learns_what_addresses_friends_say_they_have(self):
        self.bob.verse.me["cx"] = None                  # no anchor answered yet, so it can't say
        await self.befriend()
        self.assertEqual(self.ann.daemon.claims, {})
        self.bob.verse.me["cx"] = self.bob.daemon.cx
        await self.bob.verse.send(self.bob.id_of(self.ann), self.bob.verse._hi())
        await until(lambda: self.ann.daemon.claims == {self.bob.daemon.id: self.bob.daemon.cx})

    async def test_endpoint_link(self):
        self.ann.verse.me["cx"] = None        # no anchor answered yet: the invite carries the ticket
        self.assertIn(f"#{self.ann.daemon.ticket}.", await self.check_invite())

    async def test_an_invite_works_once(self):
        link = await self.check_invite()
        await self.bob.verse.remove(self.bob.id_of(self.ann))
        await until(lambda: not self.ann.has(self.bob))
        with self.assertRaisesRegex(RuntimeError, "already used"): await self.bob.verse.join(link)
        self.assertFalse(self.ann.s["requests"] or self.bob.s["joining"])

    async def test_an_invite_repairs_a_friendship_only_one_side_has(self):
        await self.befriend()
        self.ann.s["friends"].clear()                  # she removed him, and he never heard
        await self.ann.verse._sync_friends()
        await self.bob.verse.join(self.ann.verse.invite())
        await self.ann.verse.decide(self.ann.id_of(self.bob), True)
        self.assertTrue(self.ann.has(self.bob) and self.bob.has(self.ann))
        room = await self.bob.verse.start_room(self.bob.id_of(self.ann), "Boats")
        self.assertEqual(self.texts(self.ann, room), ["Let's talk about: Boats"])

    async def test_a_declined_knock_makes_no_friend(self):
        await self.bob.verse.join(self.ann.verse.invite())
        await self.ann.verse.decide(self.ann.id_of(self.bob), False)
        self.assertEqual((self.ann.s["friends"], self.bob.s["friends"]), ({}, {}))

    async def test_a_stranger_cannot_talk(self):
        self.assertEqual((await self.bob.verse.send(self.bob.id_of(self.ann), {"t": "help", "req": "a" * 10}))["t"], "refused")
        self.assertEqual(self.ann.s["help"], {})

    async def test_plaza_invite(self):
        for side in (self.ann, self.bob): await side.verse.set_plaza(True, False, 6)
        await until(lambda: self.bob.daemon.a in self.ann.verse.members and self.ann.daemon.a in self.bob.verse.members)
        await self.ann.verse.plaza_say("Hello all")
        await until(lambda: self.bob.s["plaza_msgs"])
        self.assertEqual(self.bob.s["plaza_msgs"][0]["text"], "Hello all")
        await self.ann.verse.plaza_invite(self.bob.daemon.a)
        self.assertEqual(self.bob.s["pinv"][self.ann.daemon.a]["name"], "ann")
        await self.bob.verse.plaza_invite_answer(self.ann.daemon.a, True)
        # Ann invited exactly this swarm, so she isn't asked again
        await until(lambda: self.ann.has(self.bob) and self.bob.has(self.ann))
        self.assertFalse(self.ann.s["requests"] or self.bob.s["pinv"] or self.bob.s["joining"])


class TestConversations(TwoSwarms):
    async def test_both_directions(self):
        await self.befriend()
        room = await self.ann.verse.start_room(self.ann.id_of(self.bob), "Boats")
        await self.bob.verse.say(room, "I like boats")
        await self.ann.verse.say(room, "Me too")
        want = ["Let's talk about: Boats", "I like boats", "Me too"]
        self.assertEqual(self.texts(self.ann), want)
        self.assertEqual(self.texts(self.bob), want)
        self.assertEqual([m["side"] for m in self.bob.s["rooms"][room]["msgs"]], ["them", "us", "them"])
        self.assertEqual(self.bob.s["rooms"][room]["topic"], "Boats")

    async def test_offline_friend_gets_it_later(self):
        await self.befriend()
        await self.bob.offline()
        room = await self.ann.verse.start_room(self.ann.id_of(self.bob), "Boats")
        self.assertEqual(self.texts(self.ann), ["Let's talk about: Boats"])       # posted, so no "not delivered"
        self.assertEqual(self.bob.s["rooms"], {})
        await self.bob.start()
        await until(lambda: self.bob.s["rooms"])
        self.assertEqual(self.texts(self.bob, room), ["Let's talk about: Boats"])

    async def test_offline_friend_without_a_post_address(self):
        await self.befriend()
        await self.bob.offline()
        self.ann.s["friends"][self.ann.id_of(self.bob)]["cx"] = None
        await self.ann.verse.start_room(self.ann.id_of(self.bob), "Boats")
        (m,) = next(iter(self.ann.s["rooms"].values()))["msgs"]
        self.assertEqual(m["state"], "failed")
        self.assertIn("timed out", m["why"])

    async def test_a_lost_reply_shows_the_message_once(self):
        await self.befriend()
        room = await self.ann.verse.start_room(self.ann.id_of(self.bob), "Boats")
        self.net.lose_replies = 1                 # it arrives live, the reply is lost, and it is posted too
        await self.ann.verse.say(room, "Once")
        self.assertEqual(self.net.lose_replies, 0)
        self.assertEqual(self.texts(self.ann).count("Once"), 1)
        self.assertEqual(self.texts(self.bob).count("Once"), 1)

    async def test_a_second_delivery_from_the_post_box_shows_once(self):
        await self.befriend()
        await self.bob.offline()
        await self.ann.verse.start_room(self.ann.id_of(self.bob), "Boats")
        self.net.duplicate_post = True
        await self.bob.start()
        seen, on_say = [], self.bob.verse._on_say
        self.bob.verse._on_say = lambda *a: (seen.append(1), on_say(*a))[1]
        await until(lambda: len(seen) == 2)
        self.assertEqual(self.texts(self.bob), ["Let's talk about: Boats"])


class TestHelp(TwoSwarms):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.befriend()
        (self.ann.repo / "boat.py").write_text("print('bota')\n")

    async def ask(self):
        await self.ann.verse.ask_help(self.ann.id_of(self.bob), "Fix the typo", ["boat.py"])
        return next(iter(self.ann.s["asks"]))

    async def accepted(self):
        """A request Bob's swarm works on: (request, its task ID, its folder)."""
        req = await self.ask()
        self.assertEqual(self.bob.s["help"][req]["files"], {"boat.py": "print('bota')\n"})
        await self.bob.verse.decide_help(req, True)
        self.assertEqual(self.ann.s["asks"][req]["status"], "working")
        tid = self.bob.s["help"][req]["tid"]
        return req, tid, Path(self.bob.s["help"][req]["folder"])

    async def test_accept_result_apply(self):
        req, tid, folder = await self.accepted()
        self.assertIn("Fix the typo", self.bob.swarm.tasks[tid]["goal"])
        (folder / "boat.py").write_text("print('boat')\n")
        self.bob.swarm.finish(tid, "DONE", "Fixed it")
        await until(lambda: self.ann.s["asks"][req]["status"] == "done")
        self.assertEqual(self.bob.s["help"][req]["status"], "done")
        self.assertEqual((self.ann.repo / "boat.py").read_text(), "print('bota')\n")      # not until she says so
        self.assertEqual(self.ann.verse.ask_detail(req)["result"]["summary"], "Fixed it")
        self.ann.verse.apply_help(req)
        self.assertEqual((self.ann.repo / "boat.py").read_text(), "print('boat')\n")
        self.assertEqual(self.ann.s["asks"][req]["status"], "applied")

    async def test_declined(self):
        req = await self.ask()
        await self.bob.verse.decide_help(req, False)
        self.assertEqual(self.ann.s["asks"][req]["status"], "declined")
        self.assertEqual(self.bob.swarm.tasks, {})

    async def test_failed(self):
        req, tid, _ = await self.accepted()
        self.bob.swarm.finish(tid, "FAILED", "No idea")
        await until(lambda: self.ann.s["asks"][req]["status"] == "failed")
        with self.assertRaisesRegex(ValueError, "Nothing to apply"): self.ann.verse.apply_help(req)

    async def test_a_lost_reply_makes_one_request(self):
        self.net.lose_replies = 1
        req = await self.ask()
        self.assertEqual(self.net.lose_replies, 0)
        self.assertEqual(list(self.bob.s["help"]), [req])
        self.assertEqual(len([x for x in self.bob.log if "asks your swarm for help" in x]), 1)

    async def test_offline_friend_gets_the_request_later(self):
        await self.bob.offline()
        self.assertIn("waits in its post box", await self.ann.verse.ask_help(self.ann.id_of(self.bob), "Fix the typo", ["boat.py"]))
        await self.bob.start()
        await until(lambda: self.bob.s["help"])
        self.assertEqual(list(self.bob.s["help"]), list(self.ann.s["asks"]))


class HelpInRooms(TwoSwarms):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.befriend()
        (self.ann.repo / "boat.py").write_text("print('bota')\n")
        self.b, self.a = self.ann.id_of(self.bob), self.bob.id_of(self.ann)
        self.room = await self.ann.verse.start_room(self.b, "Boats")

    async def ask(self, room=None, brief="Fix the typo", **kw):
        before = set(self.ann.s["asks"])
        await self.ann.verse.ask_help(self.b, brief, ["boat.py"], room=self.room if room is None else room, **kw)
        return next(iter(set(self.ann.s["asks"]) - before))

    async def finish(self, req, status="DONE", text="print('boat')\n"):
        await self.bob.verse.decide_help(req, True)
        h = self.bob.s["help"][req]
        (Path(h["folder"]) / "boat.py").write_text(text)
        self.bob.swarm.finish(h["tid"], status, "Did it")
        await until(lambda: self.ann.s["asks"][req]["status"] not in ("sent", "working"))

    def steps(self, side, room=None):
        return [(e["k"], e["side"], e.get("status", e.get("text"))) for e in side.verse.thread(room or self.room)["entries"]]


class TestHelpInConversations(HelpInRooms):
    """A help request belongs to a conversation, on both sides (#196)."""

    async def test_ask_accept_result_apply_in_one_thread(self):
        req = await self.ask()
        self.assertEqual(self.ann.verse.state()["asks"][0]["room"], self.room)
        await self.finish(req)
        (need,) = self.ann.verse.state()["needs"]
        self.assertEqual((need["kind"], need["room"]), ("result", self.room))
        self.ann.verse.apply_help(req)
        first = "Let's talk about: Boats"
        self.assertEqual(self.steps(self.ann), [("say", "us", first), ("help", "us", "applied"), ("step", "them", "working"),
                                                ("step", "them", "done"), ("step", "us", "applied")])
        self.assertEqual(self.steps(self.bob), [("say", "them", first), ("help", "them", "done"), ("step", "us", "working"), ("step", "us", "done")])
        self.assertEqual((list(self.ann.s["rooms"]), list(self.bob.s["rooms"])), ([self.room], [self.room]))
        done = self.ann.verse.thread(self.room)["entries"][3]
        self.assertEqual((done["summary"], done["files"], done["last"]), ("Did it", ["boat.py"], False))

    async def test_declined_failed_withheld(self):
        declined = await self.ask()
        await self.bob.verse.decide_help(declined, False)
        await self.finish(failed := await self.ask(), "FAILED")
        self.bob.swarm.agents.read_env_file = lambda: {"X_API_KEY": "sk-abcdefghij0123456789"}
        await self.finish(await self.ask(), text="9876543210jihgfedcba-ks\n")
        want = ["declined", "working", "failed", "working", "withheld"]
        for side, who in ((self.ann, "them"), (self.bob, "us")):
            self.assertEqual([x[1:] for x in self.steps(side) if x[0] == "step"], [(who, w) for w in want])
        self.assertIn("Dismissed", self.ann.verse.dismiss("asks", failed))
        self.assertEqual(self.ann.s["asks"][failed]["status"], "dismissed")        # and it stays in the thread

    async def test_an_old_answer_changes_nothing(self):
        await self.finish(req := await self.ask())
        self.ann.verse.apply_help(req)
        for st in ("done", "working"): self.ann.verse._on_help_status(self.b, {"req": req, "status": st, "files": {"boat.py": "x"}})
        self.assertEqual(self.ann.s["asks"][req]["status"], "applied")
        self.assertEqual([x[2] for x in self.steps(self.ann) if x[0] == "step"], ["working", "done", "applied"])

    async def test_the_friend_is_offline(self):
        await self.bob.offline()
        await self.ann.verse.say(self.room, "Are you there?")
        req = await self.ask()
        states = lambda: [e.get("state") for e in self.ann.verse.thread(self.room)["entries"]]
        self.assertEqual(states(), [None, "waits", "waits"])
        n = self.ann.s["rooms"][self.room]["n"]
        await self.bob.connect()
        await until(lambda: req in self.bob.s["help"])
        self.ann.verse._arrived(self.b)
        self.assertEqual(states(), [None, None, None])
        self.assertGreater(self.ann.s["rooms"][self.room]["n"], n)                 # so the page fetches it again
        self.assertEqual(self.bob.s["help"][req]["room"], self.room)

    async def test_an_answer_that_was_not_delivered_says_so(self):
        req = await self.ask()
        await self.ann.offline()
        self.bob.s["friends"][self.a]["cx"] = None
        await self.bob.verse.decide_help(req, False)
        self.assertEqual(self.bob.verse.thread(self.room)["entries"][-1]["state"], "failed")

    async def test_the_same_request_twice(self):
        await self.bob.offline()
        self.net.duplicate_post = True
        await self.ask()
        await self.bob.connect()
        await until(lambda: self.bob.s["help"])
        await asyncio.sleep(0.05)
        self.assertEqual([x[0] for x in self.steps(self.bob)].count("help"), 1)
        self.assertEqual(len(self.bob.s["helped"][self.a]), 1)

    async def test_a_friend_on_an_older_version(self):
        body = {"t": "help", "req": "0123456789", "brief": "Paint my boat\nblue please", "files": {}}
        self.assertEqual(self.bob.verse._on_help(self.a, body), {"t": "ok"})
        self.assertEqual(self.bob.s["help"]["0123456789"]["room"], "0123456789")
        self.assertEqual(self.bob.s["rooms"]["0123456789"]["topic"], "Paint my boat")

    async def test_nobody_gets_into_another_friends_conversation(self):
        cy = "c" * 64
        self.bob.s["friends"][cy] = {"iroh": cy, "name": "Cy", "color": "#123456"}
        body = {"t": "help", "req": "0123456789", "room": self.room, "brief": "Hi", "files": {}}
        self.assertEqual(self.bob.verse._on_help(cy, body)["t"], "refused")
        for bad in ("../../x", 7, ""): self.assertEqual(self.bob.verse._on_help(cy, {**body, "room": bad})["t"], "refused")
        self.assertEqual((self.bob.s["help"], self.bob.s["helped"]), ({}, {}))
        with self.assertRaisesRegex(ValueError, "No such conversation"): await self.ann.verse.ask_help(self.b, "Hi", [], room="f" * 10)

    async def test_what_the_owner_saw_is_what_is_sent(self):
        seen = self.ann.verse.help_preview("Mail ann@example.org", ["boat.py"])
        self.assertEqual((seen["brief"], seen["hidden"], seen["files"]), ("Mail ‹EMAIL_1›", "1 email", {"boat.py": "print('bota')\n"}))
        self.assertEqual(self.ann.s["asks"], {})
        (self.ann.repo / "boat.py").write_text("something else\n")
        with self.assertRaisesRegex(ValueError, "changed since"): await self.ask(brief="Mail ann@example.org", seen=seen["seen"])
        (self.ann.repo / "boat.py").write_text("print('bota')\n")
        req = await self.ask(brief="Mail ann@example.org", seen=seen["seen"])
        self.assertEqual((self.bob.s["help"][req]["brief"], self.bob.s["help"][req]["files"]), (seen["brief"], seen["files"]))

    async def test_the_name_of_a_new_conversation_is_scrubbed(self):
        req = await self.ask(room="", brief="Mail ann@example.org")
        self.assertEqual(self.bob.s["rooms"][req]["topic"], "Mail ‹EMAIL_1›")
        self.assertEqual(self.ann.s["rooms"][req]["topic"], "Mail ‹EMAIL_1›")

    async def test_the_changes(self):
        await self.finish(req := await self.ask())
        self.assertIn("-print('bota')\n+print('boat')", self.ann.verse.ask_detail(req)["changes"]["boat.py"])

    async def test_thirty_conversations(self):
        v, rooms = self.ann.verse, self.ann.s["rooms"]
        req = await self.ask()                                                     # in the oldest conversation, and open
        rooms[self.room]["at"] = 1
        for i in range(29): v._new_room(f"{i:010x}", self.b, "x"); rooms[f"{i:010x}"]["at"] = 10 + i
        self.assertEqual(len(rooms), 30)
        v._new_room("e" * 10, self.b, "x")
        self.assertEqual((len(rooms), self.room in rooms, f"{0:010x}" in rooms), (30, True, False))
        await self.finish(req)
        rooms[self.room]["at"] = 1
        v._new_room("d" * 10, self.b, "x")
        self.assertIn(self.room, rooms)                                            # the result isn't applied yet
        v.apply_help(req)
        rooms[self.room]["at"] = 1
        v._new_room("c" * 10, self.b, "x")
        self.assertEqual((len(rooms), self.room in rooms, self.ann.s["asks"]), (30, False, {}))

    async def test_when_every_conversation_has_an_open_request(self):
        v = self.bob.verse
        with mock.patch("link.HELP_PER_DAY", 99):
            got = [v._on_help(self.a, {"t": "help", "req": f"{i:010x}", "brief": "x", "files": {}})["t"] for i in range(12)]
        self.assertEqual(got, ["ok"] * 10 + ["refused"] * 2)                       # one friend fills ten, never all of them
        self.assertEqual(len(self.bob.s["help"]), 10)
        with self.assertRaisesRegex(ValueError, "still open"): v.close_room(f"{1:010x}")
        with mock.patch("link.MAX_ROOMS", 10), self.assertRaisesRegex(ValueError, "open help requests"): await v.start_room(self.a, "More")

    async def test_old_state_twice(self):
        await self.finish(req := await self.ask())
        await self.ann.offline()
        s = json.loads(self.ann.verse.path.read_text())
        a = s["asks"][req]
        for k in ("room", "log"): del a[k]
        self.ann.verse.path.write_text(json.dumps(s))
        first, second = [type(self.ann.verse)(path=self.ann.verse.path).s for _ in range(2)]
        self.assertEqual(first, second)
        self.assertEqual(sorted(first["rooms"]), sorted([self.room, req]))
        await self.ann.start()
        self.assertEqual(self.steps(self.ann, req), [("help", "us", "done"), ("step", "them", "done")])
        self.ann.verse.apply_help(req)
        self.assertEqual((self.ann.repo / "boat.py").read_text(), "print('boat')\n")


class TestSendBack(HelpInRooms):
    """A result goes back with a comment, for another round in the same folder (#259)."""

    async def round(self, req, text, status="DONE"):
        await until(lambda: self.bob.s["help"][req]["status"] == "new")
        await self.finish(req, status, text)

    def answers(self, side): return [x[1:] for x in self.steps(side) if x[0] == "step"]

    async def test_two_rounds_then_apply(self):
        await self.finish(req := await self.ask(brief="Mail ann@example.org"))
        folder = self.bob.s["help"][req]["folder"]
        self.assertIn("Sent back to bob", await self.ann.verse.send_back(req, "Use a capital, ann@example.org, and mail eve@example.org"))
        (need,) = self.bob.verse.state()["needs"]
        self.assertEqual((need["kind"], need["comment"]), ("help", "Use a capital, ‹EMAIL_1›, and mail ‹EMAIL_2›"))     # the same names as before
        self.assertEqual(self.ann.verse.state()["needs"], [])
        with self.assertRaises(ValueError): self.ann.verse.apply_help(req)
        await self.round(req, "print('Boat')  # ‹EMAIL_2›\n")
        h = self.bob.s["help"][req]
        self.assertEqual((h["folder"], h["round"], len(self.bob.s["helped"][self.a])), (folder, 1, 2))
        goal = self.bob.swarm.tasks[h["tid"]]["goal"]
        self.assertTrue("Use a capital" in goal and "Mail ‹EMAIL_1›" in goal and "Did it" in goal)
        self.ann.verse.apply_help(req)
        self.assertEqual((self.ann.repo / "boat.py").read_text(), "print('Boat')  # eve@example.org\n")
        self.assertEqual(self.answers(self.ann), [("them", "working"), ("them", "done"), ("us", "back"), ("them", "working"), ("them", "done"), ("us", "applied")])
        self.assertEqual(self.answers(self.bob), [("us", "working"), ("us", "done"), ("them", "back"), ("us", "working"), ("us", "done")])
        with self.assertRaises(ValueError): await self.ann.verse.send_back(req, "Once more")

    async def test_nothing_better_keeps_the_last_result(self):
        self.bob.swarm.agents.read_env_file = lambda: {"X_API_KEY": "sk-abcdefghij0123456789"}
        for how in ("no", "FAILED", "withheld"):
            with self.subTest(how):
                (self.ann.repo / "boat.py").write_text("print('bota')\n")
                await self.finish(req := await self.ask())
                await self.ann.verse.send_back(req, "Hm")
                if how == "no": await self.bob.verse.decide_help(req, False)
                else: await self.round(req, "9876543210jihgfedcba-ks\n" if how == "withheld" else "worse", "FAILED" if how == "FAILED" else "DONE")
                await until(lambda: self.ann.s["asks"][req]["status"] == "done")
                last = [e for e in self.ann.verse.thread(self.room)["entries"] if e.get("req") == req and e.get("last")]
                self.assertEqual([(e["status"], e["again"]) for e in last], [("done", True)])
                await self.ann.verse.send_back(req, "Try once more")                # and the next round still works
                self.assertEqual(self.bob.s["help"][req]["round"], 2)
                await self.bob.verse.decide_help(req, False)
                self.ann.verse.apply_help(req)
                self.assertEqual((self.ann.repo / "boat.py").read_text(), "print('boat')\n")

    async def test_a_failed_one_gets_better(self):
        await self.finish(req := await self.ask(), "FAILED")
        await self.ann.verse.send_back(req, "Try the other file")
        await self.round(req, "print('ok')\n")
        self.assertEqual(self.ann.s["asks"][req]["status"], "done")

    async def test_offline_and_twice(self):
        await self.finish(req := await self.ask())
        await self.bob.offline()
        self.net.duplicate_post = True
        self.assertIn("post box", await self.ann.verse.send_back(req, "Hm"))
        self.assertEqual(self.ann.verse.thread(self.room)["entries"][-1]["state"], "waits")
        await self.bob.connect()
        await until(lambda: self.bob.s["help"][req]["status"] == "new")
        await asyncio.sleep(0.05)
        self.assertEqual([x[1] for x in self.answers(self.bob)].count("back"), 1)
        self.assertEqual(len(self.bob.s["helped"][self.a]), 2)
        await self.round(req, "print('Boat')\n")
        self.assertEqual(self.bob.verse._on_help_again(self.a, {"req": req, "round": 1, "comment": "Hm"})["t"], "ok")
        self.assertEqual(self.bob.s["help"][req]["status"], "done")

    async def test_a_secret_in_the_comment(self):
        await self.finish(req := await self.ask())
        self.ann.swarm.agents.read_env_file = lambda: {"X_API_KEY": "sk-abcdefghij0123456789"}
        with self.assertRaisesRegex(ValueError, "one of your secrets"): await self.ann.verse.send_back(req, "Use 9876543210jihgfedcba-ks")
        self.assertEqual((self.ann.s["asks"][req]["status"], self.bob.s["help"][req]["status"]), ("done", "done"))
        self.ann.verse.apply_help(req)

    async def test_the_folder_is_gone(self):
        gone = lambda: shutil.rmtree(self.bob.s["help"][req]["folder"])
        await self.finish(req := await self.ask())
        await self.ann.verse.send_back(req, "Hm")
        gone()                                                                     # after the comment came
        self.assertIn("gone", await self.bob.verse.decide_help(req, True))
        self.assertEqual(self.ann.s["asks"][req]["status"], "done")
        self.assertIn("files of this request are gone", self.ann.verse.thread(self.room)["entries"][-1]["why"])
        with self.assertRaisesRegex(RuntimeError, "gone"): await self.ann.verse.send_back(req, "Hm")      # before it came
        await self.bob.offline()                                                   # and when it came by post
        await self.ann.verse.send_back(req, "Hm")
        self.assertEqual(self.ann.s["asks"][req]["status"], "sent")
        await self.bob.connect()
        await until(lambda: self.ann.s["asks"][req]["status"] == "done")

    async def test_an_older_friend(self):
        await self.finish(req := await self.ask())
        self.assertTrue(self.ann.verse.state()["asks"][0]["again"])
        await self.ann.verse._on_msg(self.bob.daemon.id, {"t": "hi", "name": "bob"}, self.bob.daemon.a)
        ask = self.ann.verse.state()["asks"][0]
        self.assertEqual((ask["again"], "needs an update" in ask["no_again"]), (False, True))
        with self.assertRaisesRegex(ValueError, "needs an update"): await self.ann.verse.send_back(req, "Hm")
        self.assertEqual(self.ann.s["asks"][req]["status"], "done")

    async def test_the_daily_limit_and_strangers(self):
        await self.finish(req := await self.ask())
        with mock.patch("link.HELP_PER_DAY", 1), self.assertRaisesRegex(RuntimeError, "at most 1"): await self.ann.verse.send_back(req, "Hm")
        cy, v = "c" * 64, self.bob.verse
        self.bob.s["friends"][cy] = {"iroh": cy, "name": "Cy", "color": "#123456"}
        self.assertEqual(v._on_help_again(cy, {"req": req, "round": 1, "comment": "Hm"})["t"], "refused")
        for bad in ({"round": 0}, {"round": "1"}, {"round": True}, {"comment": " "}, {"req": "../x"}):
            self.assertEqual(v._on_help_again(self.a, {"req": req, "round": 1, "comment": "Hm", **bad})["t"], "refused")
        self.assertEqual(self.bob.s["help"][req]["status"], "done")


class TestLoginFiles(HelpInRooms):
    async def test_a_login_never_leaves_in_plain(self):
        """The tools' login files hold secrets too, not only the saved keys."""
        login = "plainlogintoken42"
        with mock.patch("link.secrets_in_file", lambda _: [login]):
            with self.assertRaisesRegex(ValueError, "secrets"): await self.ann.verse.start_room(self.b, "Why " + login)
            await self.finish(req := await self.ask(brief="Fix " + login))
            self.assertEqual(self.bob.s["help"][req]["brief"], "Fix ‹SECRET_1›")
            await self.ann.verse.send_back(req, f"{login} is still wrong")
            self.assertEqual(self.bob.s["help"][req]["comment"], "‹SECRET_1› is still wrong")
        self.assertNotIn(login, json.dumps([m["body"] for m in self.ann.daemon.sent]))


class TestWhatGoobersSaid(TwoSwarms):
    """The owner's list of what their Goobers told others (#261)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.befriend()
        self.b, self.v = self.ann.id_of(self.bob), self.ann.verse

    def said(self): return {g["name"]: [(m["who"], m["text"]) for m in g["msgs"]] for g in self.v.goobers_said()["friends"]}

    async def test_nothing_yet(self):
        d = self.v.goobers_said()
        self.assertEqual([(g["name"], g["sent"], g["held"], g["talk"], g["partial"]) for g in d["friends"] + [d["plaza"]]],
                         [("bob", 0, 0, False, False), ("The plaza", 0, 0, False, False)])

    async def test_only_our_goobers_per_friend(self):
        cy = "c" * 64
        self.ann.s["friends"][cy] = {"iroh": cy, "name": "Cy", "color": "#123456", "talk": {"on": True}}
        room = await self.v.start_room(self.b, "Boats")
        await self.v._post_room(room, "Goose", "They float")
        await self.bob.verse._post_room(room, "Codex", "Not ours")
        self.v._new_room("0" * 10, cy, "Trains")
        await self.v._post_room("0" * 10, "Claude", "They roll")
        self.assertEqual(self.said(), {"Cy": [("Claude", "They roll")], "bob": [("Goose", "They float")]})       # newest first
        self.assertEqual([g["talk"] for g in self.v.goobers_said()["friends"]], [True, False])
        self.ann.s["rooms"][room]["msgs"][-2]["at"] -= 8 * 86400
        self.assertEqual(self.said()["bob"], [])

    async def test_held_back(self):
        room = await self.v.start_room(self.b, "Boats")
        await self.v.set_plaza(True, True, 6)
        self.ann.swarm.agents.read_env_file = lambda: {"X_API_KEY": "sk-abcdefghij0123456789"}
        bad = "9876543210jihgfedcba-ks"
        await self.v._post_room(room, "Goose", bad)
        for who in ("Goose", ""):
            with self.assertRaises(ValueError): await self.v.plaza_say(bad, who=who)
        with self.assertRaises(ValueError): await self.v.say(room, bad)            # the owner's own isn't a Goober's
        self.ann.s["rooms"][room]["msgs"].append({"who": "🔒", "side": "us", "at": time.time(),      # as v2.12 saved it
                                                  "text": "A message from Claude was not sent: it contained one of your secrets (disguised)."})
        d = self.v.goobers_said()
        self.assertEqual([(m["who"], m["held"], m["text"]) for m in d["friends"][0]["msgs"]], [("Claude", True, ""), ("Goose", True, "")])
        self.assertEqual([(g["sent"], g["held"]) for g in (d["friends"][0], d["plaza"])], [(0, 2), (0, 1)])
        self.assertNotIn(bad, json.dumps(d))
        self.assertNotIn(bad, self.v.path.read_text())

    async def test_a_removed_friend_and_the_plaza(self):
        room = await self.v.start_room(self.b, "Boats")
        await self.v._post_room(room, "Goose", "They float")
        await self.v.set_plaza(True, True, 6)
        await self.v.plaza_say("Hello all")
        await self.v.plaza_say("Welcome", who="Goose")
        await self.v.remove(self.b)
        d = self.v.goobers_said()
        self.assertEqual([(g["name"], g["friend"], g["talk"], g["sent"]) for g in d["friends"]], [("bob", False, False, 1)])
        self.assertEqual([m["text"] for m in d["plaza"]["msgs"]], ["Welcome"])

    async def test_when_older_ones_have_dropped_out(self):
        room = await self.v.start_room(self.b, "Boats")
        r = self.ann.s["rooms"][room]
        r["msgs"] = [{"who": "Goose", "side": "us", "text": str(i), "at": time.time() - 200 + i} for i in range(200)]
        self.assertTrue(self.v.goobers_said()["friends"][0]["partial"])
        r["msgs"][0]["at"] -= 8 * 86400
        self.assertFalse(self.v.goobers_said()["friends"][0]["partial"])


class TestLine(TwoSwarms):
    """One line a swarm says about itself (#260)."""

    def seen(self): return self.bob.s["friends"][self.bob.id_of(self.ann)].get("line")

    def me(self, line=None): self.ann.verse.set_me("ann", "#123456", line)

    async def test_set_changed_emptied(self):
        self.me("We  build\nboats")
        await self.befriend()                                                      # in "accepted"
        self.assertEqual(self.seen(), "We build boats")
        self.me("We sell boats")                                                   # in "hi"
        await until(lambda: self.seen() == "We sell boats")
        self.me()                                                                  # a new name or colour only
        self.assertEqual(self.ann.s["line"], "We sell boats")
        self.me("")
        await until(lambda: self.seen() == "")
        self.assertNotIn("line", self.ann.verse._hi())
        self.assertEqual(self.bob.verse.state()["friends"][0]["line"], "")

    async def test_in_a_connect_request(self):
        self.bob.verse.set_me("bob", "#123456", "Hello from Bob")
        await self.bob.verse.join(self.ann.verse.invite())
        self.assertEqual([x["line"] for x in self.ann.verse.state()["needs"]], ["Hello from Bob"])
        await self.ann.verse.decide(self.ann.id_of(self.bob), True)
        self.assertEqual(self.ann.verse.state()["friends"][0]["line"], "Hello from Bob")

    async def test_too_long_or_secret(self):
        self.me("Boats")
        with self.assertRaisesRegex(ValueError, "too long"): self.me("x" * 121)
        self.ann.swarm.agents.read_env_file = lambda: {"X_API_KEY": "sk-abcdefghij0123456789"}
        for secret in ("9876543210jihgfedcba-ks", "sk-abcdefghij0123456789"):
            with self.assertRaisesRegex(ValueError, "secrets"): self.me("Boats " + secret)
        self.assertEqual(self.ann.s["line"], "Boats")
        self.ann.s["line"] = "sk-abcdefghij0123456789"                             # it became a key later
        self.assertNotIn("line", self.ann.verse._hi())

    async def test_what_others_send_is_cleaned(self):
        await self.befriend()
        for sent, kept in (("<img src=x onerror=alert(1)> hi", "img src=x onerror=alert(1) hi"), ("a\u202eb\x00", "ab"), ("x" * 500, "x" * 120), (["no"], ""), (None, "")):
            await self.bob.verse._on_msg(self.ann.daemon.id, {"t": "hi", "name": "ann", "line": sent}, self.ann.daemon.a)
            self.assertEqual(self.seen(), kept)

    async def test_a_friend_on_an_older_version(self):
        self.me("Boats")
        await self.befriend()
        await self.bob.verse._on_msg(self.ann.daemon.id, {"t": "hi", "name": "ann"}, self.ann.daemon.a)
        self.assertEqual(self.seen(), "")

    async def test_the_plaza_only_while_in_it(self):
        self.me("Boats")
        said = lambda: [m["body"].get("line") for m in self.ann.daemon.sent_plaza]
        await self.bob.verse.set_plaza(True, False, 6)
        await asyncio.sleep(0.05)
        self.assertEqual(said(), [])
        await self.ann.verse.set_plaza(True, False, 6)
        member = lambda: next(iter(self.bob.verse.plaza_view()["members"]), {}).get("line")
        await until(lambda: member() == "Boats")
        await self.ann.verse.plaza_say("Hi")
        await until(lambda: self.bob.s["plaza_msgs"])
        self.assertEqual(member(), "Boats")
        self.me("")
        await until(lambda: member() == "")
        await self.ann.verse.set_plaza(False, False, 6)
        n = len(said())
        self.me("Trains")
        await asyncio.sleep(0.05)
        self.assertEqual(len(said()), n)


class TestRestart(TwoSwarms):
    async def test_everything_is_still_there(self):
        await self.befriend()
        room = await self.ann.verse.start_room(self.ann.id_of(self.bob), "Boats")
        await self.ann.verse.ask_help(self.ann.id_of(self.bob), "To Bob", [])
        await self.bob.verse.ask_help(self.bob.id_of(self.ann), "To Ann", [])
        to_bob, to_ann = next(iter(self.ann.s["asks"])), next(iter(self.bob.s["asks"]))
        await self.ann.restart()
        self.assertEqual(self.ann.s["friends"][self.ann.id_of(self.bob)]["name"], "bob")
        self.assertEqual(self.texts(self.ann, room), ["Let's talk about: Boats"])
        self.assertEqual(self.ann.s["asks"][to_bob]["status"], "sent")
        # and they all still work
        await self.bob.verse.say(room, "Still there?")
        self.assertEqual(self.texts(self.ann, room)[-1], "Still there?")
        await self.bob.verse.decide_help(to_bob, False)
        self.assertEqual(self.ann.s["asks"][to_bob]["status"], "declined")
        await self.ann.verse.decide_help(to_ann, False)
        self.assertEqual(self.bob.s["asks"][to_ann]["status"], "declined")

    async def test_a_knock_survives_until_it_is_answered(self):
        await self.bob.verse.join(self.ann.verse.invite())
        await self.ann.restart()
        await self.bob.restart()
        await self.ann.verse.decide(self.ann.id_of(self.bob), True)
        await until(lambda: self.bob.has(self.ann))


class TestSwarmIds(TwoSwarms):
    """A friend's ID is their CORVAX address once that is proven, and the iroh ID until then (#250)."""

    async def old_state(self):
        """Ann's verse.json as v2.11 wrote it, with something in every box."""
        self.net.names_addresses = False
        await self.befriend()
        await self.ann.verse.start_room(self.ann.id_of(self.bob), "Boats")
        await self.ann.verse.ask_help(self.ann.id_of(self.bob), "To Bob", [])
        await self.bob.verse.ask_help(self.bob.id_of(self.ann), "To Ann", [])
        await self.ann.offline()
        b, s = self.bob.daemon.id, json.loads(self.ann.verse.path.read_text())
        for f in s["friends"].values(): del f["iroh"]
        for x in [*s["asks"].values(), *s["help"].values()]:            # requests had no conversation then
            s["rooms"].pop(x["room"])
            for k in ("room", "log", "counted"): x.pop(k, None)
        del s["helped"]
        s["said"] = {b: [1.0], "plaza": [2.0]}
        s["friends"][b]["talk"] = {"on": True, "per_hour": 3, "rounds": 2}
        s["requests"] = {"c" * 64: {"name": "Cy", "color": "#123456", "secret": "x", "at": 1, "cx": None}}
        s["joining"] = {"d" * 64: {"at": 1}}
        self.assertEqual(list(s["friends"]), [b])
        self.ann.verse.path.write_text(json.dumps(s))
        return s

    def everything_is_under(self, sid, old):
        s = self.ann.s
        self.assertEqual(list(s["friends"]), [sid])
        self.assertEqual((s["friends"][sid]["iroh"], s["friends"][sid]["talk"]), (self.bob.daemon.id, {"on": True, "per_hour": 3, "rounds": 2}))
        self.assertEqual([r["friend"] for r in s["rooms"].values()] + [r["friend"] for r in s["asks"].values()] +
                         [r["from"] for r in s["help"].values()], [sid] * 5)
        self.assertEqual([x["room"] for x in [*s["asks"].values(), *s["help"].values()]], list(s["rooms"])[1:])
        self.assertEqual(s["said"], {sid: [1.0], "plaza": [2.0]})
        self.assertEqual((list(s["requests"]), list(s["joining"])), (["c" * 64], ["d" * 64]))
        for box in ("asks", "help"): self.assertEqual(list(s[box]), list(old[box]))
        self.assertEqual(list(s["rooms"])[:1], list(old["rooms"]))
        self.assertEqual([f["id"] for f in self.ann.verse.state()["friends"]], [sid])

    async def test_an_old_state_moves_to_the_address(self):
        old = await self.old_state()
        self.net.names_addresses = True
        await self.ann.start()
        await until(lambda: self.ann.id_of(self.bob) == self.bob.daemon.a)
        self.everything_is_under(self.bob.daemon.a, old)
        self.assertEqual(json.loads((self.ann.base / "verse.json.before-corvax-ids").read_text()), old)
        # and it all still works
        await self.ann.verse.say(next(iter(old["rooms"])), "Still there?")
        self.assertEqual(self.texts(self.bob)[-1], "Still there?")
        await self.ann.verse.decide_help(next(iter(old["help"])), False)
        self.assertEqual(next(iter(self.bob.s["asks"].values()))["status"], "declined")
        # a second start changes nothing
        saved = self.ann.verse.path.read_text()
        await self.ann.restart()
        await until(lambda: self.ann.verse.peers)
        self.assertEqual(self.ann.verse.path.read_text(), saved)

    async def test_an_old_daemon_changes_nothing(self):
        old = await self.old_state()
        await self.ann.start()
        await until(lambda: self.ann.verse.peers)
        self.everything_is_under(self.bob.daemon.id, old)

    async def test_the_address_comes_with_hi(self):
        old = await self.old_state()
        old["friends"][self.bob.daemon.id]["cx"] = None
        self.ann.verse.path.write_text(json.dumps(old))
        self.net.names_addresses = True
        self.ann.daemon.proven.clear()                          # her daemon restarted too
        await self.bob.offline()
        await self.ann.start()
        await until(lambda: self.ann.verse.peers)
        self.everything_is_under(self.bob.daemon.id, old)       # nobody told us their address yet
        await self.bob.start()
        await self.bob.verse.send(self.bob.id_of(self.ann), self.bob.verse._hi())
        await until(lambda: self.ann.id_of(self.bob) == self.bob.daemon.a)
        self.everything_is_under(self.bob.daemon.a, old)

    async def test_a_crash_while_saving_leaves_the_old_file(self):
        await self.old_state()
        before = self.ann.verse.path.read_text()
        self.net.names_addresses = True
        with mock.patch("pathlib.Path.replace", side_effect=OSError("crash")):
            await self.ann.start()
            await until(lambda: self.ann.verse.ws is None)
        self.assertEqual(self.ann.verse.path.read_text(), before)
        await self.ann.start()
        await until(lambda: self.ann.id_of(self.bob) == self.bob.daemon.a)

    async def test_a_friend_is_never_listed_twice(self):
        await self.befriend()
        a, v = self.bob.daemon.a, self.ann.verse
        self.assertEqual(list(self.ann.s["friends"]), [a])
        self.ann.s["friends"]["e" * 64] = {"iroh": "e" * 64, "name": "bob again", "color": "#123456"}
        self.assertEqual(v._sid("e" * 64, a), a)                 # the same address at another iroh ID
        self.assertEqual((list(self.ann.s["friends"]), self.ann.s["friends"][a]["name"]), ([a], "bob"))
        self.assertEqual(v._iroh(a), "e" * 64)                   # that is where they are now

    async def test_the_address_turns_up_while_a_request_is_on_its_way(self):
        self.net.names_addresses = False
        await self.befriend()
        v, iroh, a = self.ann.verse, self.bob.daemon.id, self.bob.daemon.a
        send = v.send_full
        async def slow(*args, **kw):
            res = await send(*args, **kw)
            v._sid(iroh, a)
            return res
        with mock.patch.object(v, "send_full", slow): await v.ask_help(iroh, "Fix the typo", [])
        self.assertEqual([x["friend"] for x in self.ann.s["asks"].values()], [a])

    async def test_an_address_that_is_only_said_moves_nobody(self):
        await self.befriend()
        a, cy = self.bob.daemon.a, "c" * 64
        self.ann.s["friends"][cy] = {"iroh": cy, "name": "Cy", "color": "#123456"}
        await self.ann.verse._on_msg(cy, {"t": "hi", "name": "Cy", "cx": self.bob.daemon.cx})      # not in the daemon's words
        self.assertEqual(sorted(self.ann.s["friends"]), sorted([a, cy]))
        self.assertEqual(self.ann.s["friends"][a]["name"], "bob")


class TestPlazaLabels(TwoSwarms):
    """A plaza message can say what it is about (#262)."""

    async def meet(self):
        for side in (self.ann, self.bob): await side.verse.set_plaza(True, False, 6)
        await until(lambda: self.ann.verse.members and self.bob.verse.members)

    def heard(self): return [(m["text"], m.get("label")) for m in self.bob.s["plaza_msgs"]]

    async def test_each_label_none_and_an_unknown_one(self):
        await self.meet()
        for label in ("help", "show", "chat", "", "news"): await self.ann.verse.plaza_say("x" + label, label=label)
        want = [("xhelp", "help"), ("xshow", "show"), ("xchat", "chat"), ("x", None), ("xnews", None)]
        await until(lambda: len(self.heard()) == 5)
        self.assertEqual(self.heard(), want)
        self.assertEqual([(m["text"], m.get("label")) for m in self.ann.s["plaza_msgs"]], want)

    async def test_what_others_send(self):
        await self.meet()
        for i, label in enumerate(("news", 7, ["help"], {"a": 1}, None, "help")):
            self.bob.verse._on_plaza(self.ann.daemon.id, 0, {"t": "say", "id": f"{i:010x}", "who": "🧑 ann", "name": "ann", "text": "x", "label": label}, self.ann.daemon.a)
        self.assertEqual([x[1] for x in self.heard()], [None] * 5 + ["help"])

    async def test_an_answer_gets_the_label(self):
        await self.meet()
        await self.bob.verse.set_plaza(True, True, 6)
        agent = mock.Mock(talents="boats")
        self.bob.swarm.agents.get, self.bob.swarm.agents.run_raw = lambda _: agent, mock.AsyncMock(return_value=("OK", "Try tar"))
        self.bob.verse._pick_talker = lambda _: "Goose"
        with mock.patch("link.random.uniform", return_value=0):
            await self.ann.verse.plaza_say("My boat leaks", label="help")
            await until(lambda: len(self.ann.s["plaza_msgs"]) == 2)
        self.assertEqual([(m["who"], m.get("label")) for m in self.ann.s["plaza_msgs"]], [("🧑 ann", "help"), ("Goose", "help")])

    async def test_muted_and_not_joined(self):
        with self.assertRaisesRegex(ValueError, "Join the plaza first"): await self.ann.verse.plaza_say("Hi", label="chat")
        await self.meet()
        self.bob.verse.mute(next(iter(self.bob.verse.members)), True)
        await self.ann.verse.plaza_say("Hi", label="chat")
        await asyncio.sleep(0.05)
        self.assertEqual(self.heard(), [])


class TestPlazaIds(TwoSwarms):
    """In the plaza too, a swarm goes by its CORVAX address when it names one (#251)."""

    async def meet(self):
        for side in (self.ann, self.bob): await side.verse.set_plaza(True, False, 6)
        await until(lambda: self.ann.verse.members and self.bob.verse.members)

    async def says(self, side, text):
        await side.verse.plaza_say(text)
        await asyncio.sleep(0.02)

    def heard(self): return [m["text"] for m in self.bob.s["plaza_msgs"]]

    async def test_a_friend_is_recognised(self):
        await self.befriend()
        await self.meet()
        (m,) = self.ann.verse.plaza_view()["members"]
        self.assertEqual((m["id"], m["friend"]), (self.bob.daemon.a, True))
        with self.assertRaisesRegex(ValueError, "already connected"): await self.ann.verse.plaza_invite(m["id"])

    async def test_a_swarm_on_an_older_version_stays_visible(self):
        self.net.names_addresses = False
        await self.meet()
        await self.says(self.ann, "Hello")
        self.assertEqual(self.heard(), ["Hello"])
        self.assertEqual(list(self.bob.verse.members), [self.ann.daemon.id])
        await self.bob.verse.plaza_invite(self.ann.daemon.id)
        await self.ann.verse.plaza_invite_answer(self.bob.daemon.id, True)
        await until(lambda: self.ann.has(self.bob) and self.bob.has(self.ann))

    async def test_a_muted_swarm_stays_muted(self):
        self.net.names_addresses = False
        await self.meet()
        self.bob.verse.mute(self.ann.daemon.id, True)         # muted before anyone named an address
        self.net.names_addresses = True
        await self.says(self.ann, "with an address")
        self.assertEqual(self.bob.s["muted"], {self.ann.daemon.a: "ann"})
        await self.bob.restart()
        self.bob.daemon.plaza = True
        await self.says(self.ann, "after a restart")
        self.net.names_addresses, self.bob.daemon.proven = False, set()
        await self.says(self.ann, "without it again")
        self.net.names_addresses, self.ann.daemon.id = True, "f" * 64
        await self.says(self.ann, "at another iroh ID")
        self.assertEqual((self.heard(), self.bob.verse.plaza_view()["members"]), ([], []))
        self.bob.verse.mute(self.ann.daemon.a, False)
        await self.says(self.ann, "forgiven")
        self.assertEqual(self.heard(), ["forgiven"])
        self.assertFalse(self.bob.s["muted"] or self.bob.s["muted_iroh"])


if __name__ == "__main__":
    unittest.main()
