"""Tests for fail-closed restricted benchmark command execution."""
import os
import sys
import threading
import tempfile
from pathlib import Path
from unittest import mock
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import restricted_exec as R  # noqa: E402
import sandbox_launcher as L  # noqa: E402


class FakeCgroup:
    def __init__(self):
        self.attached = False
        self.cleaned = False
        self.path = Path("/delegated/fake-cgroup")

    def attach_current_process(self):
        self.attached = True

    def cleanup(self):
        self.cleaned = True


class TestSandboxLauncher(unittest.TestCase):
    def test_attaches_and_sets_limits_before_exec(self):
        # os.close is patched for the whole process, and threads of other tests may close files meanwhile
        real_close, closed = os.close, []
        def close(fd):
            if fd == 42: closed.append(fd)
            else: real_close(fd)
        with tempfile.TemporaryDirectory() as td:
            cgroup = Path(td)
            with (mock.patch.object(L.os, 'getpid', return_value=9876),
                  mock.patch.object(L.resource, 'setrlimit') as setrlimit,
                  mock.patch.object(L, 'create_seccomp_filter_fd', return_value=42),
                  mock.patch.object(L.os, 'close', close),
                  mock.patch.object(L.os, 'execv') as execv):
                L.prepare_and_exec(
                    str(cgroup), 7, 8192, 4096,
                    ['/usr/bin/bwrap', '--', '/usr/bin/python3'],
                )
            self.assertEqual((cgroup / 'cgroup.procs').read_text(), '9876')
            limits = {call.args[0]: call.args[1] for call in setrlimit.call_args_list}
            self.assertEqual(limits[L.resource.RLIMIT_CPU], (7, 7))
            self.assertEqual(limits[L.resource.RLIMIT_FSIZE], (8192, 8192))
            self.assertEqual(limits[L.resource.RLIMIT_AS], (4096, 4096))
            self.assertEqual(limits[L.resource.RLIMIT_CORE], (0, 0))
            self.assertEqual(limits[L.resource.RLIMIT_NOFILE], (32, 32))
            execv.assert_called_once_with(
                '/usr/bin/bwrap',
                ['/usr/bin/bwrap', '--seccomp', '42', '--', '/usr/bin/python3'],
            )
            self.assertEqual(closed, [42])

    def test_seccomp_compilation_failure_prevents_exec(self):
        with tempfile.TemporaryDirectory() as td:
            cgroup = Path(td)
            with (mock.patch.object(L.os, 'getpid', return_value=9876),
                  mock.patch.object(L.resource, 'setrlimit'),
                  mock.patch.object(
                      L, 'create_seccomp_filter_fd',
                      side_effect=L.SeccompPolicyError("libseccomp unavailable"),
                  ),
                  mock.patch.object(L.os, 'execv') as execv):
                with self.assertRaises(L.SeccompPolicyError):
                    L.prepare_and_exec(
                        str(cgroup), 7, 8192, 4096,
                        ['/usr/bin/bwrap', '--', '/usr/bin/python3'],
                    )
            execv.assert_not_called()

class TestRestrictedExecutor(unittest.TestCase):
    def test_requires_existing_rootfs_and_bounded_limits(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                R.RestrictedExecutor(Path(td) / "missing")
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            with self.assertRaises(ValueError):
                R.RestrictedExecutor(root, timeout_seconds=61)
            with self.assertRaises(ValueError):
                R.RestrictedExecutor(root, output_limit=R.MAX_OUTPUT_BYTES + 1)
            with self.assertRaises(ValueError):
                R.RestrictedExecutor(root, memory_limit_bytes=R.MAX_MEMORY_LIMIT_BYTES + 1)
            with self.assertRaises(ValueError):
                R.RestrictedExecutor(root, memory_limit_bytes=True)

    def test_rejects_relative_executable_and_invalid_workspace(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            (root / "bin").mkdir()
            (root / "bin" / "python").touch()
            work = Path(td) / "work"
            work.mkdir()
            runner = R.RestrictedExecutor(root)
            with self.assertRaises(ValueError):
                runner.run(["python", "-c", "pass"], work)
            with self.assertRaises(ValueError):
                runner.run(["/bin/python", "-c", "pass"], Path(td) / "missing")

    def test_rejects_rootfs_without_real_mountpoints(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").symlink_to(Path(td))
            (root / "dev").mkdir()
            with self.assertRaises(ValueError):
                R.RestrictedExecutor(root)

    def test_rejects_nonempty_workspace(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            (root / "bin").mkdir()
            (root / "bin" / "python").touch()
            work = Path(td) / "work"
            work.mkdir()
            (work / "private.txt").write_text("do not expose")
            with mock.patch.object(R.shutil, "which", return_value="/usr/bin/bwrap"):
                with self.assertRaises(ValueError):
                    R.RestrictedExecutor(root).run(["/bin/python"], work)

    def test_missing_delegated_cgroup_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            (root / "bin").mkdir()
            (root / "bin" / "python").touch()
            work = Path(td) / "work"
            work.mkdir()
            with mock.patch.dict(R.os.environ, {}, clear=True), mock.patch.object(
                R.shutil, "which", return_value="/usr/bin/bwrap"
            ):
                with self.assertRaisesRegex(R.SandboxUnavailable, "delegated cgroup-v2"):
                    R.RestrictedExecutor(root).run(["/bin/python"], work)

    def test_missing_bubblewrap_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            (root / "bin").mkdir()
            (root / "bin" / "python").touch()
            work = Path(td) / "work"
            work.mkdir()
            with mock.patch.object(R.shutil, "which", return_value=None):
                with self.assertRaises(R.SandboxUnavailable):
                    R.RestrictedExecutor(root).run(["/bin/python"], work)

    def test_invocation_disables_network_and_host_environment(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            (root / "bin").mkdir()
            (root / "bin" / "python").touch()
            work = Path(td) / "work"
            work.mkdir()
            def fake_popen(command, **kwargs):
                self.assertEqual(Path(command[1]).name, "sandbox_launcher.py")
                self.assertEqual(command[2], "/delegated/fake-cgroup")
                separator = command.index("--")
                bubblewrap_command = command[separator + 1:]
                for namespace_flag in (
                    "--unshare-user", "--unshare-ipc", "--unshare-pid",
                    "--unshare-net", "--unshare-uts", "--unshare-cgroup-try",
                ):
                    self.assertIn(namespace_flag, bubblewrap_command)
                self.assertNotIn("--unshare-user-try", bubblewrap_command)
                self.assertIn("--disable-userns", bubblewrap_command)
                self.assertIn("--assert-userns-disabled", bubblewrap_command)
                cap_drop = bubblewrap_command.index("--cap-drop")
                self.assertEqual(bubblewrap_command[cap_drop + 1], "ALL")
                self.assertIn("--clearenv", bubblewrap_command)
                self.assertIn("--ro-bind", bubblewrap_command)
                self.assertNotIn("--bind", bubblewrap_command)
                self.assertNotIn(str(work), bubblewrap_command)
                self.assertNotIn("--share-net", bubblewrap_command)
                workspace_tmpfs = bubblewrap_command.index("--tmpfs")
                self.assertEqual(bubblewrap_command[workspace_tmpfs - 2], "--size")
                self.assertEqual(bubblewrap_command[workspace_tmpfs - 1], str(R.MAX_WORKSPACE_TMPFS_BYTES))
                self.assertEqual(bubblewrap_command[workspace_tmpfs + 1], "/workspace")
                tmpfs_index = bubblewrap_command.index("--tmpfs", workspace_tmpfs + 1)
                self.assertEqual(bubblewrap_command[tmpfs_index - 2], "--size")
                self.assertEqual(bubblewrap_command[tmpfs_index - 1], str(R.MAX_TMPFS_BYTES))
                self.assertEqual(bubblewrap_command[tmpfs_index + 1], "/tmp")
                self.assertEqual(kwargs["env"], {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
                self.assertTrue(kwargs["start_new_session"])
                self.assertNotIn("preexec_fn", kwargs)
                cgroup.attach_current_process()
                process = mock.Mock(pid=1234, returncode=0)
                process.communicate.return_value = (None, None)
                return process
            cgroup = FakeCgroup()
            with mock.patch.dict(R.os.environ, {"GOOBER_SANDBOX_CGROUP_ROOT": "/delegated"}), mock.patch.object(R.SandboxCgroup, "create", return_value=cgroup) as create_cgroup, mock.patch.object(R.shutil, "which", return_value="/usr/bin/bwrap"), mock.patch.object(R.subprocess, "Popen", side_effect=fake_popen):
                result = R.RestrictedExecutor(root).run(["/bin/python", "-c", "pass"], work)
            create_cgroup.assert_called_once_with("/delegated", memory_limit_bytes=R.DEFAULT_MEMORY_LIMIT_BYTES)
            self.assertTrue(cgroup.attached)
            self.assertTrue(cgroup.cleaned)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["returncode"], 0)

    def test_timeout_kills_process_group_and_reaps_child(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            (root / "bin").mkdir()
            (root / "bin" / "python").touch()
            work = Path(td) / "work"
            work.mkdir()
            process = mock.Mock(pid=4321, returncode=-9)
            process.communicate.side_effect = [
                __import__("subprocess").TimeoutExpired(["bwrap"], 1),
                (None, None),
            ]
            cgroup = FakeCgroup()
            with mock.patch.dict(R.os.environ, {"GOOBER_SANDBOX_CGROUP_ROOT": "/delegated"}), mock.patch.object(R.SandboxCgroup, "create", return_value=cgroup), mock.patch.object(R.shutil, "which", return_value="/usr/bin/bwrap"), mock.patch.object(R.subprocess, "Popen", return_value=process), mock.patch.object(R.os, "killpg") as killpg:
                result = R.RestrictedExecutor(root, timeout_seconds=2).run(
                    ["/bin/python", "-c", "pass"], work
                )
            self.assertTrue(cgroup.cleaned)
            killpg.assert_called_once_with(4321, R.signal.SIGKILL)
            self.assertEqual(process.communicate.call_count, 2)
            self.assertEqual(result, {
                "status": "timeout", "returncode": None, "stdout": "", "stderr": ""
            })

    def test_concurrent_run_is_rejected_while_process_slot_is_occupied(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            (root / "bin").mkdir()
            (root / "bin" / "python").touch()
            work1 = Path(td) / "work1"
            work2 = Path(td) / "work2"
            work1.mkdir()
            work2.mkdir()
            entered = threading.Event()
            release = threading.Event()

            class BlockingProcess:
                pid = 9876
                returncode = 0

                def communicate(self, timeout=None):
                    entered.set()
                    if not release.wait(2):
                        raise AssertionError("test did not release sandbox process")
                    return (None, None)

            runner = R.RestrictedExecutor(root)
            outcomes = []

            def first_run():
                outcomes.append(runner.run(["/bin/python", "-c", "pass"], work1))

            cgroup = FakeCgroup()
            with (mock.patch.dict(R.os.environ, {"GOOBER_SANDBOX_CGROUP_ROOT": "/delegated"}),
                  mock.patch.object(R.SandboxCgroup, "create", return_value=cgroup),
                  mock.patch.object(R.shutil, "which", return_value="/usr/bin/bwrap"),
                  mock.patch.object(R.subprocess, "Popen", return_value=BlockingProcess())):
                thread = threading.Thread(target=first_run)
                thread.start()
                self.assertTrue(entered.wait(2), "first sandbox did not start")
                with self.assertRaisesRegex(R.SandboxUnavailable, "concurrency limit"):
                    runner.run(["/bin/python", "-c", "pass"], work2)
                release.set()
                thread.join(2)
                self.assertFalse(thread.is_alive(), "first sandbox did not finish")
            self.assertEqual(len(outcomes), 1)
            self.assertEqual(outcomes[0]["status"], "completed")

    def test_from_manifest_fails_closed_when_image_is_not_ready(self):
        with mock.patch("sandbox_image.validate_sandbox_manifest",
                        return_value={"ready": False, "errors": ["artifact_digest_mismatch"]}):
            with self.assertRaises(R.SandboxUnavailable):
                R.RestrictedExecutor.from_manifest("/rootfs", "/manifest.json", "/image.tar")

    def test_from_manifest_constructs_after_validation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            with mock.patch("sandbox_image.validate_sandbox_manifest",
                            return_value={"ready": True, "errors": [], "runtime_executables": ["/usr/bin/python3"]}) as validate:
                runner = R.RestrictedExecutor.from_manifest(root, "/manifest.json", "/image.tar")
            validate.assert_called_once()
            self.assertEqual(runner.rootfs, root.resolve())

    def test_manifest_factory_rejects_unlisted_runtime(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "proc").mkdir()
            (root / "dev").mkdir()
            (root / "bin").mkdir()
            (root / "bin" / "sh").touch()
            work = Path(td) / "work"
            work.mkdir()
            with mock.patch("sandbox_image.validate_sandbox_manifest",
                            return_value={"ready": True, "errors": [],
                                          "runtime_executables": ["/usr/bin/python3"]}):
                runner = R.RestrictedExecutor.from_manifest(root, "/manifest.json", "/image.tar")
            with self.assertRaises(ValueError):
                runner.run(["/bin/sh"], work)


if __name__ == "__main__":
    unittest.main()
