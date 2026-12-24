"""load_or_create_secret runs on every login check and MCP request. It closed its file descriptor twice (once by
the `with os.fdopen` handle, again in `finally`): a number another thread had just been given was closed under it, and
that thread failed with "Bad file descriptor" (a task's worktree, 2026-12-24 07:44)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import auth_core   # noqa: E402


class SecretFdIsClosedOnce(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "cfg" / "auth.json"
        auth_core.load_or_create_secret(self.path)   # create it

    def tearDown(self):
        self.tmp.cleanup()

    def test_reading_the_secret_never_closes_a_descriptor_twice(self):
        real_close = os.close
        closed = []

        def spy(fd):
            closed.append(fd)
            real_close(fd)
        with mock.patch.object(auth_core.os, "close", side_effect=spy):
            secret = auth_core.load_or_create_secret(self.path)
        self.assertEqual(len(secret), 32)
        self.assertEqual(closed, [])   # the fdopen handle closed it; nothing else may

    def test_a_number_reused_by_another_file_is_left_open(self):
        real_fdopen = os.fdopen
        other = {}

        def fdopen_then_reuse(fd, *a, **k):
            handle = real_fdopen(fd, *a, **k)
            real_close = handle.close

            def close():
                real_close()
                other["fd"] = os.open(os.devnull, os.O_RDONLY)   # another thread opens a file: often the same number
            handle.close = close
            return handle
        with mock.patch.object(auth_core.os, "fdopen", side_effect=fdopen_then_reuse):
            auth_core.load_or_create_secret(self.path)
        try:
            os.fstat(other["fd"])   # still open: not closed by mistake
        finally:
            os.close(other["fd"])

    def test_a_bad_file_still_closes_its_descriptor(self):
        self.path.chmod(0o644)   # rejected before fdopen: finally must close it
        before = len(os.listdir("/proc/self/fd")) if Path("/proc/self/fd").is_dir() else None
        with self.assertRaises(auth_core.AuthConfigurationError):
            auth_core.load_or_create_secret(self.path)
        if before is not None:
            self.assertEqual(len(os.listdir("/proc/self/fd")), before)


if __name__ == "__main__":
    unittest.main()
