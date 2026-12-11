"""Sandboxed @RUN/@SERVE (#33): safe transfers, the runner protocol, copy-back with a rollback journal, wiring."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import task_runner as R
import task_sandbox as S
import task_transfer as T

ROOT = Path(__file__).resolve().parents[2]


class TempCase(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.base = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()


class TestTransfer(TempCase):
    def test_check_rel_refuses_unsafe_and_secret_paths(self):
        for bad in ("", "/etc/passwd", "a/../b", "./a", "a//b", "a\\b", "a\x00b", ".env", "x/.git/config", "id_rsa"):
            with self.assertRaises(T.TransferError, msg=bad): T.check_rel(bad)
        self.assertEqual(T.check_rel("src/app.py"), "src/app.py")

    def test_never_writes_through_a_symlinked_folder(self):
        outside = self.base / "outside"; outside.mkdir()
        repo = self.base / "repo"; repo.mkdir()
        (repo / "sub").symlink_to(outside)
        root = T.open_root(repo)
        try:
            with self.assertRaises(T.TransferError): T.write_file(root, "sub/evil.txt", b"x")
            self.assertIsNone(T.read_file(root, "missing.txt"))
        finally:
            os.close(root)
        self.assertEqual(list(outside.iterdir()), [])

    def test_never_reads_a_symlinked_file(self):
        (self.base / "secret").write_text("s")
        (self.base / "link").symlink_to(self.base / "secret")
        root = T.open_root(self.base)
        try:
            with self.assertRaises(T.TransferError): T.read_file(root, "link")
            _tar, entries, skipped = T.pack(root, ["link", "secret"])
        finally:
            os.close(root)
        self.assertEqual(skipped, ["link"])
        self.assertIn("secret", entries)

    def test_pack_unpack_round_trip_keeps_executable_bit(self):
        (self.base / "a").mkdir()
        (self.base / "a" / "run.sh").write_text("echo hi")
        os.chmod(self.base / "a" / "run.sh", 0o755)
        root = T.open_root(self.base)
        try:
            tar, entries, _ = T.pack(root, ["a/run.sh"])
        finally:
            os.close(root)
        self.assertEqual(T.unpack(tar), [("a/run.sh", b"echo hi", True)])
        self.assertEqual(entries["a/run.sh"], T.sha256(b"echo hi"))

    def test_unpack_refuses_links_and_traversal(self):
        import io, tarfile
        for make in (lambda: tarfile.TarInfo("../x"), lambda: tarfile.TarInfo(".env")):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tf: tf.addfile(make(), io.BytesIO(b""))
            with self.assertRaises(T.TransferError): T.unpack(buf.getvalue())
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            info = tarfile.TarInfo("l"); info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tf.addfile(info)
        with self.assertRaises(T.TransferError): T.unpack(buf.getvalue())

    def test_diff_reports_new_folders_once(self):
        root = T.open_root(self.base)
        try:
            (self.base / "keep.txt").write_text("1")
            (self.base / "gone.txt").write_text("1")
            before = T.walk(root)
            (self.base / "gone.txt").unlink()
            (self.base / "keep.txt").write_text("22")
            (self.base / "new" / "deep").mkdir(parents=True)
            (self.base / "new" / "deep" / "f").write_text("x")
            changes = T.diff(before, T.walk(root))
        finally:
            os.close(root)
        self.assertIn({"path": "new", "kind": "newdir"}, changes)
        self.assertIn({"path": "keep.txt", "kind": "mod", "type": "f"}, changes)
        self.assertIn({"path": "gone.txt", "kind": "del", "type": "f"}, changes)
        self.assertFalse(any(c["path"].startswith("new/") for c in changes))


class TestCopyBack(TempCase):
    def setUp(self):
        super().setUp()
        self.ws = self.base / "ws"; self.repo = self.ws / "repo"; self.repo.mkdir(parents=True)
        (self.repo / "a.txt").write_text("old")
        self.baseline = {"a.txt": T.sha256(b"old"), "b.txt": None}

    def test_applies_all_changes(self):
        res = S.apply_changes(self.ws, self.repo, self.baseline, {"a.txt": (b"new", False), "b.txt": (b"b", False)}, [])
        self.assertEqual((self.repo / "a.txt").read_text(), "new")
        self.assertEqual((self.repo / "b.txt").read_text(), "b")
        self.assertEqual(sorted(res["applied"]), [("a.txt", "changed"), ("b.txt", "new")])
        self.assertEqual(list((self.ws / ".goober" / "apply").iterdir()), [])

    def test_conflict_copies_nothing(self):
        (self.repo / "a.txt").write_text("edited meanwhile")
        res = S.apply_changes(self.ws, self.repo, self.baseline, {"a.txt": (b"new", False), "b.txt": (b"b", False)}, [])
        self.assertEqual(res["conflicts"], ["a.txt"])
        self.assertFalse((self.repo / "b.txt").exists())

    def test_unsent_file_is_a_conflict(self):
        (self.repo / "c.txt").write_text("real")
        res = S.apply_changes(self.ws, self.repo, {}, {"c.txt": (b"x", False)}, [])
        self.assertEqual(res["conflicts"], ["c.txt"])

    def test_failure_midway_is_rolled_back(self):
        real = T.write_file
        def flaky(root, rel, data, executable=False):
            if rel == "b.txt": raise T.TransferError("disk full")
            return real(root, rel, data, executable)
        with mock.patch.object(T, "write_file", flaky):
            with self.assertRaises(S.SandboxError):
                S.apply_changes(self.ws, self.repo, self.baseline, {"a.txt": (b"new", False), "b.txt": (b"b", False)}, [])
        self.assertEqual((self.repo / "a.txt").read_text(), "old")

    def test_recover_undoes_an_interrupted_copy_back(self):
        txn = S._journal(self.ws, self.repo, [("a.txt", (b"old", False), (b"new", False)), ("b.txt", None, (b"b", False))])
        (self.repo / "a.txt").write_text("new")      # the crash came after these writes
        (self.repo / "b.txt").write_text("b")
        self.assertEqual(S.recover(self.ws), [str(self.repo)])
        self.assertEqual((self.repo / "a.txt").read_text(), "old")
        self.assertFalse((self.repo / "b.txt").exists())
        self.assertFalse(txn.exists())

    def test_list_files_skips_ignored_secret_and_dependency_files(self):
        run = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a], capture_output=True, check=True)
        run("init", "-q")
        (self.repo / ".gitignore").write_text("build/\n")
        (self.repo / ".env").write_text("KEY=1")
        (self.repo / "build").mkdir(); (self.repo / "build" / "x").write_text("x")
        (self.repo / "node_modules").mkdir(); (self.repo / "node_modules" / "m.js").write_text("x")
        self.assertEqual(sorted(S.list_files(self.repo)), [".gitignore", "a.txt"])
        self.assertEqual(S.ignored(self.repo, ["build/x", "a.txt", "node_modules/m.js"]), {"build/x", "node_modules/m.js"})


class TestRunnerProtocol(TempCase):
    """The runner over a real Unix socket, minus bubblewrap (which a test can't rely on)."""

    def test_sync_fetch_and_refusals(self):
        async def go():
            sock = str(self.base / "r.sock")
            with mock.patch.object(R, "STATE", self.base / "state"), mock.patch.object(R, "CGROUP_ROOT", ""):
                runner = R.Runner(os.getuid())
                server = await asyncio.start_unix_server(runner.handle, sock)
                client = S.Client(sock, runner_uid=os.getuid())
                src = self.base / "src"; src.mkdir(); (src / "f.txt").write_text("hello")
                root = T.open_root(src)
                try: tar, entries, _ = T.pack(root, ["f.txt"])
                finally: os.close(root)
                key = S.space_key("t1", src)
                r, _ = await client.call({"op": "sync", "space": key, "paths": sorted(entries)}, tar)
                self.assertEqual(r["changed"], 1)
                ws = self.base / "state" / "work" / key / "ws"
                self.assertEqual((ws / "f.txt").read_text(), "hello")
                r, data = await client.call({"op": "fetch", "space": key, "files": ["f.txt"], "dirs": []})
                self.assertEqual(T.unpack(data), [("f.txt", b"hello", False)])
                await client.call({"op": "sync", "space": key, "paths": []})   # gone at the source: gone in the copy
                self.assertFalse((ws / "f.txt").exists())
                with self.assertRaises(S.SandboxError) as e:   # no cgroup: fails closed, runs nothing
                    await client.call({"op": "run", "space": key, "command": "touch ran", "timeout": 5})
                self.assertFalse((ws / "ran").exists())
                with self.assertRaises(S.SandboxError):
                    await client.call({"op": "sync", "space": "../../etc", "paths": []})
                with self.assertRaises(S.SandboxError):   # the socket's owner is checked
                    await S.Client(sock, runner_uid=os.getuid() + 1).call({"op": "ping"})
                with self.assertRaises(S.SandboxError):
                    await client.call({"op": "serve", "space": key, "command": "x", "port": 5700})
                server.close()
                return e.exception
        err = asyncio.run(go())
        self.assertIn("cgroup", str(err))

    def test_refuses_other_users(self):
        async def go():
            sock = str(self.base / "r.sock")
            runner = R.Runner(os.getuid() + 1)
            server = await asyncio.start_unix_server(runner.handle, sock)
            with self.assertRaises(S.SandboxError):
                await S.Client(sock, runner_uid=os.getuid()).call({"op": "ping"})
            server.close()
        asyncio.run(go())

    def test_bwrap_argv_isolates(self):
        argv = R.bwrap_argv("/usr/bin/bwrap", Path("/w"), Path("/h"), 7, "make test", net=True, port=8000)
        for flag in ("--unshare-net", "--unshare-user", "--unshare-pid", "--disable-userns", "--clearenv", "--die-with-parent"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[-3:], ["/bin/sh", "-c", "make test"])
        self.assertIn("HTTPS_PROXY", argv)
        self.assertNotIn("--share-net", argv)
        self.assertIn("8000", argv)


class FakeClient:
    """Plays the runner: the command writes out.txt, edits a.txt and makes a folder."""

    def __init__(self, changes, files):
        self.changes, self.files, self.calls = changes, files, []

    async def call(self, header, payload=b"", timeout=60):
        self.calls.append(header["op"])
        if header["op"] == "run": return {"exit": 0, "output": "ok", "changes": self.changes}, b""
        if header["op"] == "fetch":
            import io, tarfile
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tf:
                for rel, data in self.files.items():
                    info = tarfile.TarInfo(rel); info.size = len(data); tf.addfile(info, io.BytesIO(data))
            return {"ok": True}, buf.getvalue()
        return {"ok": True}, b""


class TestRunCommand(TempCase):
    def test_changes_come_back_into_the_repo(self):
        ws = self.base / "ws"; repo = ws / "r"; repo.mkdir(parents=True)
        (repo / "a.txt").write_text("old")
        fake = FakeClient([{"path": "a.txt", "kind": "mod", "type": "f"}, {"path": "out.txt", "kind": "add", "type": "f"},
                           {"path": "gen", "kind": "newdir"}, {"path": "bad", "kind": "add", "type": "l"}],
                          {"a.txt": b"new", "out.txt": b"o", "gen/x.py": b"x"})
        text = asyncio.run(S.run_command(fake, ws, repo, "t1", "make", 30))
        self.assertIn("exit 0 (sandboxed)", text)
        self.assertEqual((repo / "a.txt").read_text(), "new")
        self.assertEqual((repo / "gen" / "x.py").read_text(), "x")
        self.assertIn("bad", text)   # a link made in the sandbox is reported, never copied
        self.assertFalse((repo / "bad").exists())
        self.assertEqual(fake.calls, ["sync", "run", "fetch"])
        asyncio.run(S.end_task(fake, "t1"))
        self.assertNotIn("t1", S.SPACES)

    def test_unasked_file_from_runner_is_refused(self):
        ws = self.base / "ws"; repo = ws / "r"; repo.mkdir(parents=True)
        fake = FakeClient([{"path": "out.txt", "kind": "add", "type": "f"}], {"out.txt": b"o", "sneaky.txt": b"s"})
        text = asyncio.run(S.run_command(fake, ws, repo, "t2", "make", 30))
        self.assertIn("[RUN ERROR] sandbox", text)
        self.assertFalse((repo / "out.txt").exists())

    def test_unreachable_runner_fails_closed(self):
        ws = self.base / "ws"; repo = ws / "r"; repo.mkdir(parents=True)
        client = S.Client(str(self.base / "none.sock"), runner_uid=os.getuid())
        text = asyncio.run(S.run_command(client, ws, repo, "t3", "touch x", 30))
        self.assertIn("[RUN ERROR] sandbox", text)
        self.assertFalse((repo / "x").exists())


class TestWiring(unittest.TestCase):
    def test_setting_defaults_off_and_reaches_the_api_and_ui(self):
        import protocol
        self.assertIs(protocol.DEFAULT_SETTINGS["sandbox"], False)
        main = (ROOT / "orchestrator/main.py").read_text()
        self.assertIn("sandbox: Optional[bool] = None", main)
        self.assertIn("req.sandbox", main)
        self.assertIn("setSetting('sandbox'", (ROOT / "orchestrator/static/index.html").read_text())

    def test_image_installs_the_runner_as_its_own_user(self):
        prov = (ROOT / "scripts/provision.sh").read_text()
        self.assertIn("User=goober-task", prov)
        self.assertIn("d /run/goober-task 0750 goober-task aiuser -", prov)
        self.assertIn("/usr/local/lib/goober/task_runner.py", prov)
        self.assertIn("NoNewPrivileges=yes", prov.split("Description=Goober task runner")[1].split("[Install]")[0])
        tpl = (ROOT / "packer/ai-vm.pkr.hcl").read_text()
        for f in ("task_runner.py", "task_transfer.py", "sandbox_inner.py", "repo_snapshot.py", "seccomp_policy.py",
                  "sandbox_cgroup.py"):
            self.assertIn(f"orchestrator/{f}", tpl)
        self.assertIn("goober-task.service does not run as goober-task", (ROOT / "scripts/finalize-image.sh").read_text())


if __name__ == "__main__":
    unittest.main()
