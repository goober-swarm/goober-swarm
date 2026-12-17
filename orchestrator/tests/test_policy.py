import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path


_ORCHESTRATOR_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ORCHESTRATOR_DIR))


class PolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._import_dir = tempfile.TemporaryDirectory()
        original_cwd = os.getcwd()
        try:
            os.chdir(cls._import_dir.name)
            cls.policy = importlib.import_module("policy")
        finally:
            os.chdir(original_cwd)

    @classmethod
    def tearDownClass(cls):
        sys.modules.pop("policy", None)
        sys.modules.pop("scrub", None)
        sys.path.remove(str(_ORCHESTRATOR_DIR))
        cls._import_dir.cleanup()

    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self._original_cwd = os.getcwd()
        os.chdir(self._temp_dir.name)
        self._log = Path(self._temp_dir.name) / "audit" / "policy.jsonl"
        self._env = os.environ.get("GOOBER_POLICY_LOG")
        os.environ["GOOBER_POLICY_LOG"] = str(self._log)
        self.policy.pending_approvals.clear()

    def tearDown(self):
        if self._env is None: os.environ.pop("GOOBER_POLICY_LOG", None)
        else: os.environ["GOOBER_POLICY_LOG"] = self._env
        os.chdir(self._original_cwd)
        self._temp_dir.cleanup()

    def test_import_and_checks_write_nothing_in_the_current_folder(self):
        """The VM's code folder is read-only: a log file there stopped the orchestrator from starting."""
        self.assertEqual(os.listdir(self._import_dir.name), [])
        self.policy.check("RUN", {"cmd": "true"})
        self.assertEqual(os.listdir(self._temp_dir.name), ["audit"])

    def test_manifests_exist_for_supported_tools(self):
        expected_schemas = {
            "RUN": {"cmd": str},
            "SERVE": {"cmd": str, "port": int},
            "FETCH": {"url": str},
            "WEB": {"query": str},
            "SHOT": {"target": str, "size": str, "steps": str},
            "GIT": {"action": str, "message": str},
        }

        manifests = self.policy.all_manifests()
        self.assertEqual(set(manifests), set(expected_schemas))

        for tool, schema in expected_schemas.items():
            with self.subTest(tool=tool):
                entry = self.policy.manifest(tool)
                self.assertIsNotNone(entry)
                self.assertTrue(entry["description"])
                self.assertEqual(entry["schema"], schema)
                self.assertTrue(entry["notes"])

    def test_check_reports_unknown_tool_and_known_tool_without_approval(self):
        unknown = self.policy.check("NOPE", {"cmd": "echo hi"})
        self.assertEqual(unknown["status"], "unknown")
        self.assertFalse(unknown["approval"]["approved"])

        known = self.policy.check("RUN", {"cmd": "echo hi"})
        self.assertEqual(known["status"], "pending")
        self.assertFalse(known["approval"]["approved"])
        self.assertIsNone(known["approval"]["one_time_key"])

    def test_exact_action_approval_is_consumed_once(self):
        args = {"cmd": "echo hi"}
        granted = self.policy.approve("RUN", args)

        result = self.policy.check("RUN", args)
        self.assertEqual(result["status"], "approved")
        self.assertTrue(result["approval"]["approved"])
        self.assertEqual(result["approval"]["one_time_key"], granted["key"])
        self.assertEqual(result["approval"]["expires_at"], granted["expires_at"])

        replay = self.policy.check("RUN", args)
        self.assertEqual(replay["status"], "pending")
        self.assertFalse(replay["approval"]["approved"])

    def test_approval_rejects_mismatched_action(self):
        self.policy.approve("RUN", {"cmd": "echo hi"})

        result = self.policy.check("RUN", {"cmd": "echo bye"})
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["approval"]["approved"])

    def test_expired_approval_is_not_consumed(self):
        args = {"url": "https://example.com"}
        self.policy.approve("FETCH", args, expires_in=-1)

        result = self.policy.check("FETCH", args)
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["approval"]["approved"])

    def test_audit_log_scrubs_secret_looking_values(self):
        secret = "audit-secret-value123"
        self.policy.check("RUN", {"cmd": f"API_KEY={secret}"})

        log = self._log.read_text(encoding="utf-8")
        self.assertNotIn(secret, log)
        self.assertIn("RUN", log)
        self.assertIn("pending", log)


if __name__ == "__main__":
    unittest.main()
