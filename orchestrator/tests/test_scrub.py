import base64
import tempfile
import unittest
from pathlib import Path

from orchestrator.scrub import SECRET_FILES, Guard, Scrubber, secrets_in_file


class ScrubberTests(unittest.TestCase):
    def test_scrubs_known_secret_and_restores_it(self):
        scrubber = Scrubber(["known-secret-value"])
        result = scrubber.scrub("Use known-secret-value here.")

        self.assertNotIn("known-secret-value", result)
        self.assertEqual(scrubber.restore(result), "Use known-secret-value here.")
        self.assertEqual(scrubber.summary(), "1 secret")

    def test_scrubs_key_assignment_url_password_email_and_home_user(self):
        text = (
            "sk-ant-abcdefghijklmnop "
            "API_KEY=assignment-value123 "
            "https://alice:pw-value@example.com "
            "mail me@example.org "
            "/home/alice"
        )
        scrubber = Scrubber()
        result = scrubber.scrub(text)

        for secret in (
            "sk-ant-abcdefghijklmnop",
            "assignment-value123",
            "pw-value",
            "me@example.org",
            "/home/alice",
        ):
            self.assertNotIn(secret, result)

        restored = scrubber.restore(result)
        for value in ("sk-ant-abcdefghijklmnop", "assignment-value123",
                      "pw-value", "me@example.org", "alice"):
            self.assertIn(value, restored)
        self.assertEqual(scrubber.summary(), "3 secrets, 1 email, 1 user name")

    def test_reuses_placeholders_for_repeated_values(self):
        scrubber = Scrubber(["repeated-secret"])
        result = scrubber.scrub("repeated-secret repeated-secret")

        self.assertEqual(result, "‹SECRET_1› ‹SECRET_1›")
        self.assertEqual(scrubber.summary(), "1 secret")

    def test_preserves_unknown_placeholders_on_restore(self):
        self.assertEqual(Scrubber().restore("‹SECRET_7›"), "‹SECRET_7›")


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.secret = "abcdefghijklmnoPQRSTUVWXYZ123456"
        self.guard = Guard([self.secret])

    def test_replaces_plain_secret_without_withholding(self):
        result, withheld = self.guard.check(f"Value: {self.secret}")

        self.assertEqual(result, "Value: ‹withheld›")
        self.assertFalse(withheld)

    def test_detects_reversed_base64_and_hex_encodings(self):
        disguised = (
            self.secret[::-1],
            base64.b64encode(self.secret.encode()).decode().rstrip("="),
            self.secret.encode().hex(),
        )
        for value in disguised:
            with self.subTest(value=value):
                result, withheld = self.guard.check(f"Value: {value}")
                self.assertTrue(withheld)
                self.assertIn(value, result)

    def test_detects_spaced_secret(self):
        spaced = " ".join(self.secret)
        _, withheld = self.guard.check(spaced)

        self.assertTrue(withheld)

    def test_detects_a_secret_piece(self):
        piece = self.secret[6:20]
        _, withheld = self.guard.check(f"Piece: {piece}")

        self.assertTrue(withheld)

    def test_replaces_key_shaped_strings(self):
        result, withheld = Guard([]).check("Token sk-ant-abcdefghijklmnop")

        self.assertEqual(result, "Token ‹withheld›")
        self.assertFalse(withheld)

    def test_the_swarms_own_keys_are_secrets(self):
        raw = bytes(range(100, 132))
        with tempfile.TemporaryDirectory() as home:
            for name in ("link.key", "link.corvax"):
                self.assertIn(f".config/goober/{name}", SECRET_FILES)
                path = Path(home) / name
                path.write_bytes(raw)
                guard = Guard(secrets_in_file(path))
                self.assertNotIn(raw.hex(), guard.check(f"it is {raw.hex()}")[0])
                self.assertTrue(guard.check(f"backwards {raw.hex()[::-1]}")[1])


if __name__ == "__main__":
    unittest.main()
