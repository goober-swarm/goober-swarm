import unittest
from unittest import mock

from orchestrator import telegram as T


class FakeSwarm:
    def __init__(self):
        self.tasks = {}
        self.pending_runs = {}
        self.enabled = True
        self.continued = []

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


if __name__ == "__main__":
    unittest.main()
