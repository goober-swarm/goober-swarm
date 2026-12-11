"""auth_cli.py rotate-token replaces the service secret: the old bearer token stops verifying, a new one does, and the
new token is not printed (show-token shows it, only on a terminal)."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import auth_cli
from auth_core import format_bearer_token, load_or_create_secret, verify_bearer_token


class TestRotateToken(unittest.TestCase):
    def test_rotate_replaces_the_secret_and_hides_the_new_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "goober" / "auth.json"
            with mock.patch.dict(os.environ, {"GOOBER_AUTH_FILE": str(path)}):
                old = format_bearer_token(load_or_create_secret(path))
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(auth_cli.main(["rotate-token"]), 0)
                new_secret = load_or_create_secret(path)
                self.assertFalse(verify_bearer_token(new_secret, old))
                self.assertTrue(verify_bearer_token(new_secret, format_bearer_token(new_secret)))
                self.assertNotIn(format_bearer_token(new_secret), out.getvalue())
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_rotate_without_a_secret_creates_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "goober" / "auth.json"
            with mock.patch.dict(os.environ, {"GOOBER_AUTH_FILE": str(path)}), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(auth_cli.main(["rotate-token"]), 0)
            self.assertEqual(len(load_or_create_secret(path)), 32)


if __name__ == "__main__":
    unittest.main()
