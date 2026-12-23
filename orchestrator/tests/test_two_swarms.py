"""Whole exchanges between two swarms: two Verses, joined by the stand-in daemon in fake_link.py (#244)."""
import os
import sys
import tempfile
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
        await self.ann.verse.decide(self.bob.id, True)
        await until(lambda: self.ann.id in self.bob.s["friends"])

    def texts(self, side, room=None):
        rooms = side.s["rooms"]
        return [m["text"] for m in rooms[room or next(iter(rooms))]["msgs"]]


class TestInvites(TwoSwarms):
    async def check_invite(self):
        link = self.ann.verse.invite()
        self.assertIn("Request sent", await self.bob.verse.join(link))
        self.assertEqual(self.ann.s["requests"][self.bob.id]["name"], "bob")
        self.assertEqual((self.ann.s["friends"], self.bob.s["friends"]), ({}, {}))   # nobody is a friend yet
        await self.ann.verse.decide(self.bob.id, True)
        await until(lambda: self.ann.id in self.bob.s["friends"])
        self.assertEqual(self.ann.s["friends"][self.bob.id]["name"], "bob")
        self.assertEqual(self.bob.s["friends"][self.ann.id]["name"], "ann")
        self.assertFalse(self.bob.s["joining"] or self.ann.s["requests"])
        return link

    async def test_corvax_link(self):
        link = await self.check_invite()
        self.assertIn(f"#cx.{self.ann.daemon.a}.", link)
        self.assertEqual(self.ann.s["friends"][self.bob.id]["cx"], self.bob.daemon.cx)
        self.assertEqual(self.bob.s["friends"][self.ann.id]["cx"], self.ann.daemon.cx)

    async def test_the_daemon_learns_what_addresses_friends_say_they_have(self):
        self.bob.verse.me["cx"] = None                  # no anchor answered yet, so it can't say
        await self.befriend()
        self.assertEqual(self.ann.daemon.claims, {})
        self.bob.verse.me["cx"] = self.bob.daemon.cx
        await self.bob.verse.send(self.ann.id, self.bob.verse._hi())
        await until(lambda: self.ann.daemon.claims == {self.bob.id: self.bob.daemon.cx})

    async def test_endpoint_link(self):
        self.ann.verse.me["cx"] = None        # no anchor answered yet: the invite carries the ticket
        self.assertIn(f"#{self.ann.daemon.ticket}.", await self.check_invite())

    async def test_an_invite_works_once(self):
        link = await self.check_invite()
        await self.bob.verse.remove(self.ann.id)
        await until(lambda: self.bob.id not in self.ann.s["friends"])
        with self.assertRaisesRegex(RuntimeError, "already used"): await self.bob.verse.join(link)
        self.assertFalse(self.ann.s["requests"] or self.bob.s["joining"])

    async def test_a_declined_knock_makes_no_friend(self):
        await self.bob.verse.join(self.ann.verse.invite())
        await self.ann.verse.decide(self.bob.id, False)
        self.assertEqual((self.ann.s["friends"], self.bob.s["friends"]), ({}, {}))

    async def test_a_stranger_cannot_talk(self):
        self.assertEqual((await self.bob.verse.send(self.ann.id, {"t": "help", "req": "a" * 10}))["t"], "refused")
        self.assertEqual(self.ann.s["help"], {})

    async def test_plaza_invite(self):
        for side in (self.ann, self.bob): await side.verse.set_plaza(True, False, 6)
        await until(lambda: self.bob.id in self.ann.verse.members and self.ann.id in self.bob.verse.members)
        await self.ann.verse.plaza_say("Hello all")
        await until(lambda: self.bob.s["plaza_msgs"])
        self.assertEqual(self.bob.s["plaza_msgs"][0]["text"], "Hello all")
        await self.ann.verse.plaza_invite(self.bob.id)
        self.assertEqual(self.bob.s["pinv"][self.ann.id]["name"], "ann")
        await self.bob.verse.plaza_invite_answer(self.ann.id, True)
        # Ann invited exactly this swarm, so she isn't asked again
        await until(lambda: self.bob.id in self.ann.s["friends"] and self.ann.id in self.bob.s["friends"])
        self.assertFalse(self.ann.s["requests"] or self.bob.s["pinv"] or self.bob.s["joining"])


class TestConversations(TwoSwarms):
    async def test_both_directions(self):
        await self.befriend()
        room = await self.ann.verse.start_room(self.bob.id, "Boats")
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
        room = await self.ann.verse.start_room(self.bob.id, "Boats")
        self.assertEqual(self.texts(self.ann), ["Let's talk about: Boats"])       # posted, so no "not delivered"
        self.assertEqual(self.bob.s["rooms"], {})
        await self.bob.start()
        await until(lambda: self.bob.s["rooms"])
        self.assertEqual(self.texts(self.bob, room), ["Let's talk about: Boats"])

    async def test_offline_friend_without_a_post_address(self):
        await self.befriend()
        self.ann.s["friends"][self.bob.id]["cx"] = None
        await self.bob.offline()
        await self.ann.verse.start_room(self.bob.id, "Boats")
        self.assertRegex(self.texts(self.ann)[-1], "Not delivered: timed out")

    async def test_a_lost_reply_shows_the_message_once(self):
        await self.befriend()
        room = await self.ann.verse.start_room(self.bob.id, "Boats")
        self.net.lose_replies = 1                 # it arrives live, the reply is lost, and it is posted too
        await self.ann.verse.say(room, "Once")
        self.assertEqual(self.net.lose_replies, 0)
        self.assertEqual(self.texts(self.ann).count("Once"), 1)
        self.assertEqual(self.texts(self.bob).count("Once"), 1)

    async def test_a_second_delivery_from_the_post_box_shows_once(self):
        await self.befriend()
        await self.bob.offline()
        await self.ann.verse.start_room(self.bob.id, "Boats")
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
        await self.ann.verse.ask_help(self.bob.id, "Fix the typo", ["boat.py"])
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
        self.assertIn("waits in its post box", await self.ann.verse.ask_help(self.bob.id, "Fix the typo", ["boat.py"]))
        await self.bob.start()
        await until(lambda: self.bob.s["help"])
        self.assertEqual(list(self.bob.s["help"]), list(self.ann.s["asks"]))


class TestRestart(TwoSwarms):
    async def test_everything_is_still_there(self):
        await self.befriend()
        room = await self.ann.verse.start_room(self.bob.id, "Boats")
        await self.ann.verse.ask_help(self.bob.id, "To Bob", [])
        await self.bob.verse.ask_help(self.ann.id, "To Ann", [])
        to_bob, to_ann = next(iter(self.ann.s["asks"])), next(iter(self.bob.s["asks"]))
        await self.ann.restart()
        self.assertEqual(self.ann.s["friends"][self.bob.id]["name"], "bob")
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
        await self.ann.verse.decide(self.bob.id, True)
        await until(lambda: self.ann.id in self.bob.s["friends"])


if __name__ == "__main__":
    unittest.main()
