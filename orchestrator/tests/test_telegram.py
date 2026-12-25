import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]
from orchestrator import telegram as T


class FakeSwarm:
    def __init__(self):
        self.tasks = {}
        self.pending_runs = {}
        self.settings = {"sandbox": True}
        self.enabled = True
        self.continued = []
        self.net = SimpleNamespace(asked=[])
        self.sites = []

    def decide_site(self, host, decision):
        self.sites.append((host, decision))

    async def submit_task(self, text, _):
        self.tasks["task-1"] = {
            "id": "task-1", "goal": text, "status": "RUNNING",
            "kind": "task", "lead": "agent", "created_at": 0,
        }
        return "task-1"

    async def continue_task(self, tid, text):
        self.continued.append((tid, text))

    def set_enabled(self, enabled):
        self.enabled = enabled


class FakeVerse:
    def state(self):
        return {"friends": [], "requests": [], "help": []}


class FakeAgents:
    def all_states(self):
        return [{"auth_status": "READY"}]


class TelegramTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.swarm = FakeSwarm()
        self.tg = T.Telegram(self.swarm, FakeVerse(), FakeAgents())
        self.tg.conf = {"token": "test-token", "code": "pair-code"}
        self.tg._live = True
        self.calls = []
        self.next_message_id = 100

    def post(self, token, method, params, timeout):
        self.calls.append((token, method, params, timeout))
        if method == "sendMessage":
            self.next_message_id += 1
            result = {"message_id": self.next_message_id}
        else:
            result = True
        return {"ok": True, "result": result}

    @staticmethod
    def update(chat_id, text, reply_to=None):
        message = {"chat": {"id": chat_id}, "text": text}
        if reply_to is not None:
            message["reply_to_message"] = {"message_id": reply_to}
        return {"message": message}

    async def test_start_code_pairs_only_the_intended_chat(self):
        with mock.patch.object(T, "_post", side_effect=self.post), \
             mock.patch.object(T, "_store") as store:
            await self.tg._update(self.update(1, "/start wrong-code"))
            self.assertNotIn("chat", self.tg.conf)
            store.assert_not_called()
            self.assertEqual(self.calls, [])

            await self.tg._update(self.update(42, "/start pair-code"))
            self.assertEqual(self.tg.conf["chat"], 42)
            self.assertEqual(self.tg.conf["who"], "you")
            self.assertNotIn("code", self.tg.conf)
            store.assert_called_once_with(self.tg.conf)
            self.assertEqual([call[1] for call in self.calls], ["sendMessage"])

            await self.tg._update(self.update(7, "/start pair-code"))
            self.assertEqual(self.tg.conf["chat"], 42)
            self.assertEqual(len(self.calls), 1)

    async def test_commands_are_paired_chat_only_and_tasks_can_be_replied_to(self):
        self.tg.conf = {"token": "test-token", "chat": 42}
        with mock.patch.object(T, "_post", side_effect=self.post):
            await self.tg._update(self.update(7, "/off"))
            self.assertTrue(self.swarm.enabled)
            self.assertEqual(self.calls, [])

            for command in ("/help", "/tasks", "/status", "/on", "/off", "/unknown"):
                await self.tg._update(self.update(42, command))
            self.assertFalse(self.swarm.enabled)
            self.assertEqual([call[1] for call in self.calls], ["sendMessage"] * 6)

            await self.tg._update(self.update(42, "Build the feature"))
            task_message_id = self.next_message_id
            self.assertEqual(self.swarm.tasks["task-1"]["goal"], "Build the feature")

            await self.tg._update(self.update(42, "Add a test", task_message_id))
            self.assertEqual(self.swarm.continued, [("task-1", "Add a test")])
            self.assertEqual([call[1] for call in self.calls], ["sendMessage"] * 8)

    async def test_a_stopped_site_is_asked_about_and_always_asks_again(self):
        self.tg.conf = {"token": "test-token", "chat": 42}
        real, looks = asyncio.sleep, []

        async def sleep(_):
            looks.append(1)
            if len(looks) == 2: self.swarm.net.asked = [{"host": "a.com", "who": "task-9~DERP~run", "by": "command", "cmd": "curl a.com", "expires": time.time() + 890,
                                                              "about": {"what": "not a site I know", "suggest": "", "means": "Say yes only if it fits the task."}}]
            if len(looks) == 4: await real(3600)
            await real(0)
        with mock.patch.object(T, "_post", side_effect=self.post), mock.patch.object(T.asyncio, "sleep", sleep):
            watcher = asyncio.create_task(self.tg._watch())
            for _ in range(200):
                if len(looks) >= 4: break
                await real(0.01)
            watcher.cancel()
            [said] = [c[2] for c in self.calls if c[1] == "sendMessage"]
            self.assertIn("DERP tried to reach a.com", said["text"])
            for part in ("Not a site I know", "command: curl a.com", "yes: Every command", "no: It stays refused", "within 15 min counts as a no"): self.assertIn(part, said["text"])
            press = lambda m, i: self.tg._button({"id": "1", "data": m["reply_markup"]["inline_keyboard"][0][i]["callback_data"]})
            await press(said, 1); self.assertEqual(self.swarm.sites, [], "Always asks for a confirmation")
            sure = [c[2] for c in self.calls if c[1] == "sendMessage"][-1]
            self.assertIn("Always allow a.com?", sure["text"]); await press(sure, 0)
            self.assertEqual(self.swarm.sites, [("a.com", "always")])


if __name__ == "__main__":
    unittest.main()
