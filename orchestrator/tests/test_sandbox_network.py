"""The command sandbox by default, and which sites it may reach (#349): the lists, the questions to the person, the
commit gates, and (where bubblewrap works) real sandboxed commands."""
import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import egress as E
import goober_tools
import git_fs
import protocol as P
import selfdev as SD
import task_runner as R
import task_sandbox as S
from db import SwarmDB
from harness import FakeAgents

LIBSECCOMP = shutil.which("bwrap") and subprocess.run(
    [sys.executable, "-c", "import seccomp_policy as s; s.create_seccomp_filter_fd()"],
    cwd=Path(__file__).resolve().parents[1], capture_output=True).returncode == 0
BWRAP = LIBSECCOMP and subprocess.run(
    ["bwrap", "--unshare-user", "--unshare-pid", "--unshare-net", "--disable-userns", "--ro-bind", "/", "/", "--proc", "/proc",
     "--dev", "/dev", "true"], capture_output=True).returncode == 0


class Sites(unittest.TestCase):
    def test_clean_site(self):
        self.assertEqual(E.clean_site(" Example.COM. "), "example.com")
        self.assertEqual(E.clean_site("*.example.com"), "*.example.com")
        self.assertEqual(E.clean_site("*"), "*")
        for bad in ("", "localhost", "*.com", "a b.com", "https://example.com", "example.com/x", "example.com:22", "-a.com", None, 3):
            self.assertIsNone(E.clean_site(bad), bad)

    def test_site_allowed(self):
        sites = ["example.com", "*.cdn.net"]
        for host, port, ok in (("example.com", 443, True), ("example.com", 80, True), ("example.com", 22, False),
                               ("www.example.com", 443, False), ("notexample.com", 443, False), ("a.cdn.net", 443, True),
                               ("a.b.cdn.net", 443, True), ("cdn.net", 443, False), ("evilcdn.net", 443, False)):
            self.assertEqual(E.site_allowed(host, port, sites), ok, (host, port))
        self.assertTrue(E.site_allowed("anything.org", 6667, ["*"]))
        self.assertFalse(E.site_allowed("example.com", 443, []))

    def test_a_refused_name_is_never_looked_up(self):
        asked = []

        async def resolve(host, port):
            asked.append(host)
            return ["93.184.216.34"]
        proxy = E.Egress(resolve=resolve, sites=["example.com"])
        self.assertEqual(asyncio.run(proxy.decide("secret-data.evil.org", 443)), (None, "not on the list of allowed sites"))
        self.assertEqual(asked, [])
        self.assertEqual(asyncio.run(proxy.decide("example.com", 443)), ("93.184.216.34", None))

    def test_an_allowed_name_with_a_private_address_is_still_refused(self):
        async def resolve(host, port): return ["10.0.2.2"]
        for sites in (["example.com"], ["*"]):
            ip, why = asyncio.run(E.Egress(resolve=resolve, local_ports_ok=lambda p: False, sites=sites).decide("example.com", 443))
            self.assertIsNone(ip); self.assertIn("non-public", why)

    def test_split_and_with_sites(self):
        self.assertEqual(S.split_sites("[sites a.com, *.b.org] make x"), (["a.com", "*.b.org"], "make x"))
        self.assertEqual(S.split_sites("make [sites a.com]"), ([], "make [sites a.com]"))
        self.assertEqual(S.split_sites(S.with_sites(["a.com"], "ls")), (["a.com"], "ls"))
        with self.assertRaises(ValueError): S.split_sites("[sites http://a.com] make")

    def test_package_managers_get_the_registries_and_nothing_else_does(self):
        for cmd in ("pip install x", "python3 x.py && npm ci", "cd a; cargo test --locked", "sh -lc 'go test ./...'", "/usr/bin/pip3 install y",
                    "npm test --silent"):
            self.assertIn("pypi.org", S.sites_for(cmd), cmd)
        for cmd in ("python3 -m pytest -q", "make", "curl https://example.com", "cat pip.txt", "echo going"):
            self.assertEqual(S.sites_for(cmd), [], cmd)
        self.assertEqual(S.sites_for("make", ["a.com"], ["b.com"]), ["b.com", "a.com"])
        for r in S.REGISTRIES: self.assertEqual(E.clean_site(r), r)

    def test_unknown_sites(self):
        self.assertEqual(S.unknown_sites(["pypi.org", "a.com", "x.b.org", "*.b.org", "*"], ["*.b.org"]), ["a.com", "*"])
        self.assertEqual(S.unknown_sites(["*.pypi.org"], []), ["*.pypi.org"])
        self.assertEqual(S.unknown_sites(["a.com", "*"], ["*"]), [])

    def test_runner_takes_only_valid_sites_and_defaults_to_none(self):
        self.assertEqual(R.Runner.sites({"net": True}), [])
        self.assertEqual(R.Runner.sites({"sites": ["a.com"]}), ["a.com"])
        for bad in ("a.com", ["http://a.com"], [None], ["a.com"] * (R.MAX_SITES + 1)):
            with self.assertRaises(ValueError): R.Runner.sites({"sites": bad})

    def test_an_older_runner_gets_no_network(self):
        self.assertIs(S._net(["pypi.org"])["net"], False)
        self.assertIn("rebuild", S._blocked({}, ["pypi.org"]))
        self.assertEqual(S._blocked({"blocked": []}, ["pypi.org"]), "")
        self.assertIn("a.com:443", S._blocked({"blocked": ["a.com:443"]}, []))

    def test_the_tools_carry_sites(self):
        self.assertEqual(goober_tools.to_command("run", {"command": "make", "sites": "a.com b.com"}), ("cmd", "RUN", "[sites a.com b.com] make"))
        self.assertEqual(goober_tools.to_command("run", {"command": "make"}), ("cmd", "RUN", "make"))
        self.assertEqual(goober_tools.to_command("serve", {"command": "x", "port": "8000", "sites": "a.com"}),
                         ("cmd", "SERVE", "[sites a.com] x|8000"))


    def test_the_mcp_server_offers_every_parameter_of_every_tool(self):
        import ast
        tree = ast.parse((Path(P.__file__).parent / "main.py").read_text())
        offered = {f.name[3:]: {a.arg for a in f.args.args} - {"ctx"} for f in tree.body
                   if isinstance(f, ast.AsyncFunctionDef) and f.name.startswith("gt_")}
        self.assertEqual(offered, {n: set(params) for n, (_, params) in goober_tools.TOOLS.items()})


class ReadOnlyCommands(unittest.TestCase):
    def test_options_that_run_a_program_or_write_are_not_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            for cmd in ("git grep -Osh x", "git grep --open-files-in-pager=sh x", "git grep --op=sh x", "git diff --outp=x",
                        "git diff --ext-diff", "sort --compress-program=sh a", "sort -ro x a"):
                self.assertFalse(P.safe_readonly(cmd, d), cmd)
            for cmd in ("git log --oneline", "git diff --stat", "git grep -n x", "git ls-files --exclude-standard", "sort -r a"):
                self.assertTrue(P.safe_readonly(cmd, d), cmd)


class Swarm(unittest.TestCase):
    """An orchestrator with its settings file in a temporary folder."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.base = Path(self._t.name)
        self.state = self.base / "conf" / "swarm.json"
        p = mock.patch.object(P, "STATE_FILE", self.state); p.start(); self.addCleanup(p.stop)
        self.addCleanup(self._t.cleanup)

    def make(self):
        ws = git_fs.WorkspaceManager(str(self.base / "ws"))
        db = SwarmDB(str(self.base / "x.db"))
        self.addCleanup(lambda: getattr(db, "close", lambda: None)())
        return P.SwarmOrchestrator(FakeAgents(("DERP",), None), ws, db)

    def saved(self, **settings):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps(settings))

    def test_a_new_install_starts_in_the_sandbox(self):
        s = self.make().settings
        self.assertEqual((s["sandbox"], s["sandbox_ask"]), (True, False))

    def test_an_existing_install_is_asked_and_nothing_changes_until_then(self):
        for old in ({"run_mode": "all", "sandbox": False}, {"run_mode": "all"}):
            self.saved(**old)
            sw = self.make()
            self.assertEqual((sw.settings["sandbox"], sw.settings["sandbox_ask"]), (False, True))
            self.assertIsNone(sw.ws_main.gate_client())
            sw.update_settings(review=True)   # another setting is not an answer
            self.assertTrue(self.make().settings["sandbox_ask"])
            sw.update_settings(sandbox=False)
            again = self.make().settings
            self.assertEqual((again["sandbox"], again["sandbox_ask"]), (False, False))

    def test_an_existing_install_with_the_sandbox_on_is_not_asked(self):
        self.saved(sandbox=True)
        sw = self.make()
        self.assertEqual((sw.settings["sandbox"], sw.settings["sandbox_ask"]), (True, False))
        self.assertIs(sw.ws_main.gate_client(), sw.sandbox)

    def test_run_sites_are_checked(self):
        sw = self.make()
        self.assertEqual(sw.update_settings(run_sites=["B.com", "a.com", "a.com", " "])["run_sites"], ["a.com", "b.com"])
        with self.assertRaises(ValueError): sw.update_settings(run_sites=["http://a.com"])

    def ask(self, sw, cmd, port=0):
        calls = []

        async def run(c, tid="", sites=(), agent=""):
            calls.append((c, list(sites))); return f"RUN {c} -> exit 0"
        with mock.patch.object(sw, "_run", run):
            res = asyncio.run(sw._request_run("t1", "DERP", cmd, "", port))
        return res, calls

    def test_a_new_site_asks_even_when_every_command_is_allowed(self):
        sw = self.make(); sw.update_settings(run_mode="all")
        self.assertEqual(self.ask(sw, "make")[1], [("make", [])])
        self.assertEqual(self.ask(sw, "[sites pypi.org] make")[1], [("make", ["pypi.org"])])   # a registry never asks
        res, calls = self.ask(sw, "[sites pypi.org a.com] make")
        self.assertIsNone(res); self.assertEqual(calls, [])
        (r,) = sw.pending_runs.values()
        self.assertEqual((r["cmd"], r["bare"], r["sites"]), ("[sites a.com] make", "make", ["pypi.org", "a.com"]))
        self.assertIn("[RUN ERROR]", self.ask(sw, "[sites http://x] make")[0])

    def test_always_remembers_the_site_and_once_does_not(self):
        for decision, kept in (("allow", []), ("always", ["a.com"])):
            sw = self.make(); sw.update_settings(run_mode="all", run_sites=[], run_allow=[])
            self.ask(sw, "[sites a.com] make")
            got = []

            async def run(c, tid="", sites=(), agent=""):
                got.append((c, list(sites))); return "RUN make -> exit 0"
            with mock.patch.object(sw, "_run", run): asyncio.run(sw.decide_run(next(iter(sw.pending_runs)), decision))
            self.assertEqual(got, [("make", ["a.com"])])
            self.assertEqual((sw.settings["run_sites"], sw.settings["run_allow"]), (kept, []))

    def test_a_site_that_was_not_named_is_asked_about_afterwards(self):         # #358
        sw = self.make(); sw.update_settings(run_mode="all", run_sites=[], net_sites=[], net_denied=[])
        got = []

        async def run(*a, tell=None, who="", **k):
            got.append(list(a[6])); return "RUN" + S._blocked({"blocked": ["a.com:443", "b.com:443"]}, [], tell)
        with mock.patch.object(S, "run_command", run), mock.patch.object(sw.net, "sync"):
            self.assertIn("sees the refusal", asyncio.run(sw._run("make", "t1", agent="DERP")))
            self.assertEqual([(a["host"], a["who"]) for a in sw.net.asked], [("a.com", "t1~DERP~run"), ("b.com", "t1~DERP~run")])
            sw.decide_site("a.com", "always"); sw.decide_site("b.com", "deny"); sw.net._merge()
            self.assertEqual((sw.settings["run_sites"], sw.settings["net_sites"], sw.settings["net_denied"]), (["a.com"], [], ["b.com"]))
            self.assertEqual(sw.net.asked, [])
            asyncio.run(sw._run("make", "t1", agent="DERP")); self.assertEqual(got[-1], ["a.com"]); self.assertEqual(sw.net.asked, [])
            sw.update_settings(net_denied=[]); asyncio.run(sw._run("make", "t1", agent="DERP"))
            self.assertEqual([a["host"] for a in sw.net.asked], ["b.com"])
        self.assertIsNone(self.ask(sw, "[sites b.com] make")[0]); self.assertEqual(sw.net.asked, [], "the command itself asks now")

    def test_outside_the_sandbox_sites_mean_nothing(self):
        sw = self.make(); sw.update_settings(run_mode="all", sandbox=False)
        self.assertEqual(self.ask(sw, "[sites a.com] make")[1], [("make", [])])

    def test_plain_git_reading_works_without_the_sandbox_having_git(self):
        sw = self.make()
        repo = self.base / "ws" / "r"; repo.mkdir(parents=True)
        for a in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "hello"]):
            subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
        sw.ws_main.active_repo = repo
        with mock.patch.object(S, "run_command", side_effect=AssertionError("not here")):
            out = asyncio.run(sw._run("git log --oneline"))
        self.assertIn("-> exit 0", out); self.assertIn("hello", out)
        for cmd in ("git log | head", "git commit -m x", "git -c a=b log", "make"): self.assertEqual(sw._git_reading(cmd), [], cmd)

    def test_a_command_without_the_sandbox_service_fails_and_does_not_run(self):
        sw = self.make(); sw.sandbox = S.Client(str(self.base / "none.sock"), runner_uid=os.getuid())
        out = asyncio.run(sw._run("touch ran"))
        self.assertIn("[RUN ERROR] sandbox", out)
        self.assertFalse((sw.ws.active_repo / "ran").exists())


def project(root: Path, body: str) -> tuple:
    repo = root / "proj"
    (repo / "orchestrator" / "tests").mkdir(parents=True)
    (repo / "orchestrator" / "tests" / "test_x.py").write_text(
        "import os, unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        " + body + "\n")
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo, check=True, capture_output=True, text=True).stdout
    g("init", "-q", "-b", "main"); g("add", "."); g("commit", "-q", "-m", "base")
    return repo, g("rev-parse", "HEAD").strip()


class GateWithoutSandbox(unittest.TestCase):
    def test_the_gate_fails_and_runs_nothing_when_the_sandbox_is_not_there(self):
        with tempfile.TemporaryDirectory() as d:
            mark = Path(d) / "ran"
            repo, sha = project(Path(d), f"open({str(mark)!r}, 'w').close()")
            g = SD.run_gate(repo, sha, timeout=60, sandbox=S.Client(str(Path(d) / "none.sock"), runner_uid=os.getuid()))
            self.assertFalse(g.ok); self.assertIn("sandbox", g.detail)
            self.assertFalse(mark.exists())


class FakeCgroup:
    """Real cgroups need a delegated tree, which a test has not. The rest of the sandbox is the real one."""
    def __init__(self, path): self.path = path
    @classmethod
    def create(cls, _root, **_limits):
        d = Path(tempfile.mkdtemp(prefix="goober-cg-")); (d / "cgroup.procs").touch()
        return cls(d)
    def cleanup(self):
        try: os.killpg(int((self.path / "cgroup.procs").read_text() or 0) or 2 ** 22 + 1, signal.SIGKILL)
        except (ProcessLookupError, ValueError, PermissionError): pass
        shutil.rmtree(self.path, ignore_errors=True)


@unittest.skipUnless(BWRAP, "bubblewrap can't make a sandbox here")
class RealSandbox(unittest.TestCase):
    """The task runner on a socket, in its own thread, with a made-up internet: pypi.org is a small server here."""

    def setUp(self):
        import sandbox_cgroup
        self._t = tempfile.TemporaryDirectory(); self.addCleanup(self._t.cleanup)
        self.base = Path(self._t.name)
        self.seen, self.log = [], []

        async def resolve(host, port): self.seen.append(host); return ["93.184.216.34"]

        async def web(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\nConnection: close\r\n\r\npackge"); await writer.drain(); writer.close()

        async def opener(ip, port): return await asyncio.open_connection("127.0.0.1", self.port)
        real_argv, real_upstream = R.bwrap_argv, E.Upstream

        def argv(*a, **k):   # the image keeps sandbox_inner.py under /usr, which every sandbox sees; a checkout doesn't
            out = real_argv(*a, **k); i = out.index("--")
            return out[:i] + ["--ro-bind", str(R.INNER), str(R.INNER)] + out[i:]
        for p in (mock.patch.object(R, "bwrap_argv", argv), mock.patch.object(R, "STATE", self.base / "state"), mock.patch.object(R, "CGROUP_ROOT", "x"),
                  mock.patch.object(sandbox_cgroup, "SandboxCgroup", FakeCgroup),
                  mock.patch.object(E, "Upstream", lambda *a: real_upstream(*a, port=self.vm_proxy))):
            p.start(); self.addCleanup(p.stop)
        sock, up = str(self.base / "r.sock"), threading.Event()
        self.loop = asyncio.new_event_loop()

        async def start():
            self.port = (await asyncio.start_server(web, "127.0.0.1", 0)).sockets[0].getsockname()[1]
            vm = E.Egress(resolve, opener, lambda p: False)       # the VM's own proxy, which looks names up
            vm.kind, vm.log = "command", self.log.append
            self.vm_proxy = (await vm.serve(port=0)).sockets[0].getsockname()[1]
            await asyncio.start_unix_server(R.Runner(os.getuid()).handle, sock, limit=1 << 20)
            up.set()

        def serve():
            asyncio.set_event_loop(self.loop); self.loop.run_until_complete(start()); self.loop.run_forever()
        t = threading.Thread(target=serve, daemon=True); t.start(); up.wait(10)
        self.addCleanup(lambda: (self.loop.call_soon_threadsafe(self.loop.stop), t.join(10)))
        self.client = S.Client(sock, runner_uid=os.getuid())
        self.repo = self.base / "ws" / "r"; self.repo.mkdir(parents=True)

    def sh(self, cmd, sites=()):
        return asyncio.run(S.run_command(self.client, self.base / "ws", self.repo, "t", cmd, 60, sites, who="t~DERP~run"))

    FETCH = ("python3 -c \"import urllib.request as u; print(u.urlopen('http://{}/').read())\"")

    def test_no_site_is_reachable_unless_named(self):
        out = self.sh(self.FETCH.format("pypi.org"))
        self.assertIn("-> exit 1", out); self.assertIn("[NETWORK] Refused: pypi.org:80", out)
        self.assertEqual(self.seen, [])
        out = self.sh(self.FETCH.format("pypi.org"), ["pypi.org"])
        self.assertIn("-> exit 0", out); self.assertIn("packge", out); self.assertNotIn("[NETWORK]", out)
        self.assertEqual([(r["host"], r["who"], r["ok"]) for r in self.log], [("pypi.org", "t~DERP~run", True)])
        self.assertIn("Refused: other.org:80", self.sh(self.FETCH.format("other.org"), ["pypi.org"]))

    def test_no_way_around_the_proxy(self):
        out = self.sh("python3 -c \"import socket; socket.create_connection(('10.0.2.2', 80), 3)\"", ["*"])
        self.assertIn("unreachable", out.lower())
        out = self.sh(f"python3 -c \"import socket; socket.create_connection(('127.0.0.1', {self.port}), 3)\"", ["*"])
        self.assertIn("refused", out.lower())

    def test_the_commit_gate_runs_inside(self):
        repo, sha = project(self.base, "self.assertEqual((os.getcwd(), os.environ['HOME']), ('/workspace', '/home/goober'))")
        g = SD.run_gate(repo, sha, timeout=120, sandbox=self.client)
        self.assertTrue(g.ok, g.detail)
        self.assertEqual(list((self.base / "state" / "work").iterdir()), [])   # and its copy is gone
        repo2, sha2 = project(self.base / "two", "self.fail('no')")
        g = SD.run_gate(repo2, sha2, timeout=120, sandbox=self.client)
        self.assertEqual((g.ok, g.step), (False, "tests")); self.assertIn("FAILED", g.detail)

    def test_the_cargo_copy_is_emptied_between_gates_but_keeps_its_downloads(self):
        clone = self.base / "clone"; clone.mkdir(); (clone / "a.txt").write_text("1")
        box = S.GateBox(self.client, clone, "o/r")
        p = box.run(["sh", "-c", ": cargo; mkdir -p ~/.cargo && echo x > ~/.cargo/config.toml && echo d > ~/.cargo/dl && echo e > build.rs"], timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout)
        p = S.GateBox(self.client, clone, "o/r").run(["sh", "-c", ": cargo; ls -A . ~/.cargo"], timeout=60)
        self.assertEqual(p.stdout.split(), [".:", "a.txt", "/home/goober/.cargo:", "dl"])

    def test_a_target_repository_gate_runs_inside(self):
        origin, work = self.base / "origin", self.base / "work"
        g = lambda cwd, *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)
        origin.mkdir(); (origin / ".goober").mkdir(); (origin / ".goober" / "verify").write_text("test \"$HOME\" = /home/goober && cat src.py\n")
        g(origin, "init", "-q", "-b", "main"); g(origin, "add", "."); g(origin, "commit", "-q", "-m", "a")
        g(self.base, "clone", "-q", str(origin), str(work)); (work / "src.py").write_text("1\n"); g(work, "add", "."); g(work, "commit", "-q", "-m", "b")
        mgr = git_fs.WorkspaceManager(str(work))
        self.assertFalse(mgr._external_test_gate("main")[0])   # outside the sandbox, HOME is another one
        mgr.gate_client = lambda: self.client
        ok, why = mgr._external_test_gate("main")
        self.assertTrue(ok, why)


if __name__ == "__main__":
    unittest.main()
