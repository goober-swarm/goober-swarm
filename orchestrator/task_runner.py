"""The task runner (#33): Goobers' @RUN and @SERVE commands, as goober-task, inside a sandbox.

Runs as its own systemd service and user (goober-task: no login, no home, no groups, no sudo), from a root-owned copy
in /usr/local/lib/goober. Only the orchestrator's user may talk to it, over a Unix socket checked with SO_PEERCRED
(the kernel's word for who connected), so nothing else in the VM can run commands through it.

The orchestrator sends a copy of the active repo (regular files only, no .git, no .env*, no secrets; task_transfer)
into a private folder kept per task and repo (a "space"). Each command then runs in bubblewrap with:
  * that folder at /workspace (read-write) and a private home; the system's /usr and /etc read-only; fresh /tmp;
  * new user, PID, IPC, UTS, network and cgroup namespaces, no capabilities, no nested namespaces, the seccomp
    deny-list (seccomp_policy), a cgroup of its own with memory, CPU and process limits, and a clean environment;
  * no network but an HTTP(S) proxy that reaches only the sites sent with that command (#349: none unless the
    orchestrator names them) and never a private address (egress, sandbox_inner).
After a run the runner reports what changed; the orchestrator fetches what it wants and decides what to copy back.
Anything missing (bubblewrap, cgroup delegation, seccomp) is an error: there is no unsandboxed fallback.
"""
import argparse
import asyncio
import os
import pwd
import re
import resource
import shutil
import socket
import stat
import sys
import time
from pathlib import Path

# The service starts this with `python3 -I`, which (3.11+) leaves the script's own folder off sys.path: put the
# root-owned /usr/local/lib/goober back so its sibling modules import (without it the runner crash-looped and the
# sandbox was never reachable).
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path: sys.path.insert(0, _HERE)

import task_transfer as T  # noqa: E402

SOCKET = os.environ.get("GOOBER_TASK_SOCKET", "/run/goober-task/runner.sock")
CLIENT_USER = os.environ.get("GOOBER_TASK_CLIENT", "aiuser")
STATE = Path(os.environ.get("GOOBER_TASK_STATE", "/var/lib/goober-task"))
CGROUP_ROOT = os.environ.get("GOOBER_SANDBOX_CGROUP_ROOT", "")
INNER = Path(__file__).with_name("sandbox_inner.py")
SANDBOX_HOME = "/home/goober"
PROXY_PORT = 3128
RUSTUP_HOME = "/usr/local/rustup"
MAX_SITES = 200
SPACE_RE = re.compile(r"^[0-9a-f]{24}$")
MAX_TIMEOUT = 600
MAX_RUNS = 2                       # commands at once, all tasks together
MAX_SERVERS = 6                    # dev servers at once, all tasks together
SERVE_WAIT = 40
MEMORY_LIMIT = 2 * 1024 ** 3       # per sandbox
PIDS_LIMIT = 1024
CPU_QUOTA = 200_000                # 2 CPUs (per 100 ms)
OUTPUT_HEAD, OUTPUT_TAIL = 16 * 1024, 48 * 1024
STALE_DAYS = 7
BLOCKED_PORTS = {3128, 5700, 5762, 5763, 5764, 5765, 5766, 5767, 5768, 8888, 9222, 9223}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


class Output:
    """Bounded command output: the first 16 KiB and the last 48 KiB."""

    def __init__(self):
        self.head, self.tail, self.total = bytearray(), bytearray(), 0

    def add(self, data: bytes):
        self.total += len(data)
        room = OUTPUT_HEAD - len(self.head)
        if room > 0:
            self.head += data[:room]
            data = data[room:]
        self.tail += data
        del self.tail[:-OUTPUT_TAIL]

    def text(self) -> str:
        cut = self.total - len(self.head) - len(self.tail)
        mid = f"\n…[{cut} bytes cut]…\n".encode() if cut > 0 else b""
        return (bytes(self.head) + mid + bytes(self.tail)).decode("utf-8", "replace")


def bwrap_argv(bwrap: str, ws: Path, home: Path, ctl_fd: int, command: str, *, port: int = 0) -> list:
    """The bubblewrap command line for one sandboxed command (shell syntax stays inside the sandbox)."""
    a = [bwrap, "--die-with-parent", "--new-session",
         "--unshare-user", "--unshare-ipc", "--unshare-pid", "--unshare-net", "--unshare-uts", "--unshare-cgroup-try",
         "--disable-userns", "--assert-userns-disabled", "--cap-drop", "ALL", "--hostname", "sandbox",
         "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc"]
    for d in ("bin", "sbin", "lib", "lib32", "lib64"):
        p = "/" + d
        if os.path.islink(p): a += ["--symlink", os.readlink(p), p]
        elif os.path.isdir(p): a += ["--ro-bind", p, p]
    a += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/var", "--tmpfs", "/var/tmp", "--dir", "/run",
          "--bind", str(ws), "/workspace", "--bind", str(home), SANDBOX_HOME, "--chdir", "/workspace", "--clearenv"]
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": SANDBOX_HOME, "LANG": "C.UTF-8", "TERM": "dumb",
           "TMPDIR": "/tmp", "CI": "1", "USER": "goober", "LOGNAME": "goober"}
    if os.path.isdir(RUSTUP_HOME): env["RUSTUP_HOME"] = RUSTUP_HOME   # rustup's cargo can't pick a toolchain without it
    # The proxy is there even when no site is allowed: it says what was refused instead of a bare "unknown host".
    proxy = f"http://127.0.0.1:{PROXY_PORT}"
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"): env[k] = proxy
    env["NO_PROXY"] = env["no_proxy"] = "localhost,127.0.0.1,::1"
    if port: env["PORT"] = str(port)
    for k, v in env.items(): a += ["--setenv", k, v]
    inner = ["/usr/bin/python3", "-I", str(INNER), "--ctl", str(ctl_fd), "--proxy-port", str(PROXY_PORT)]
    if port: inner += ["--serve-port", str(port)]
    return a + ["--"] + inner + ["--", "/bin/sh", "-c", command]


def launch(cgroup: str, argv: list):
    """Fresh, single-threaded pre-exec step: join the sandbox cgroup, set rlimits, add seccomp, exec bubblewrap."""
    from seccomp_policy import create_seccomp_filter_fd
    Path(cgroup, "cgroup.procs").write_text(str(os.getpid()))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (4096, 4096))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 ** 3, 1024 ** 3))
    fd = create_seccomp_filter_fd()
    os.set_inheritable(fd, True)
    i = argv.index("--")
    argv[i:i] = ["--seccomp", str(fd)]
    os.execv(argv[0], argv)


class Sandbox:
    """One running sandboxed command, its cgroup and its control channel."""

    def __init__(self, space: "Space", command: str, *, sites=(), port: int = 0, who: str = ""):
        from egress import Upstream
        self.space, self.command, self.port = space, command, port
        self.egress = Upstream(sites, who)     # its own: what it refused is this command's
        self.out, self.up = Output(), asyncio.Event()
        self.proc = self.cg = self.ctl = self.listener = None
        self.tasks = []

    async def start(self):
        from sandbox_cgroup import SandboxCgroup, SandboxCgroupError
        bwrap = shutil.which("bwrap")
        if not bwrap: raise RuntimeError("bubblewrap is not installed")
        if not CGROUP_ROOT: raise RuntimeError("no delegated cgroup (GOOBER_SANDBOX_CGROUP_ROOT)")
        try:
            self.cg = SandboxCgroup.create(CGROUP_ROOT, memory_limit_bytes=MEMORY_LIMIT, cpu_quota=CPU_QUOTA,
                                           pids_limit=PIDS_LIMIT)
        except SandboxCgroupError as e:
            raise RuntimeError(f"cannot set resource limits: {e}") from None
        mine, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            argv = bwrap_argv(bwrap, self.space.ws, self.space.home, theirs.fileno(), self.command,
                              port=self.port)
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable, "-I", str(Path(__file__).resolve()), "--launch", str(self.cg.path), "--", *argv,
                pass_fds=[theirs.fileno()], stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, start_new_session=True, env={"PATH": "/usr/bin:/bin"}, cwd="/")
        except BaseException:
            mine.close()
            self.cg.cleanup()
            raise
        finally:
            theirs.close()
        self.ctl = mine
        mine.setblocking(False)
        asyncio.get_running_loop().add_reader(mine, self._on_ctl)
        self.tasks.append(asyncio.ensure_future(self._read_output()))

    async def _read_output(self):
        while data := await self.proc.stdout.read(65536): self.out.add(data)

    def _on_ctl(self):
        try:
            msg, fds, _f, _a = socket.recv_fds(self.ctl, 16, 1)
        except BlockingIOError:
            return
        except OSError:
            msg, fds = b"", []
        for fd in fds: os.close(fd)   # the sandbox never sends us descriptors
        if not msg:
            asyncio.get_running_loop().remove_reader(self.ctl)
        elif msg == b"U":
            self.up.set()
        elif msg[:1] == b"E" and len(msg) == 5:
            self.tasks.append(asyncio.ensure_future(self._egress(msg[1:])))

    async def _egress(self, rid: bytes):
        """A fresh stream to the egress proxy, handed into the sandbox."""
        ours, theirs = socket.socketpair()
        try:
            socket.send_fds(self.ctl, [b"e" + rid], [theirs.fileno()])
        except OSError:
            ours.close()
            return
        finally:
            theirs.close()
        reader, writer = await asyncio.open_connection(sock=ours)
        await self.egress.handle(reader, writer)

    async def serve_on(self, port: int):
        """Accept browser connections on the VM's 127.0.0.1:port and pass each one into the sandbox."""
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            s.close()
            raise RuntimeError(f"port {port} is already in use") from None
        s.listen(64)
        s.setblocking(False)
        self.listener = s
        self.tasks.append(asyncio.ensure_future(self._accept()))

    async def _accept(self):
        loop = asyncio.get_running_loop()
        while True:
            conn, _ = await loop.sock_accept(self.listener)
            try:
                socket.send_fds(self.ctl, [b"C"], [conn.fileno()])
            except OSError:
                pass
            finally:
                conn.close()

    def blocked(self) -> list:
        """The sites this command tried to reach and was refused, each once, in order."""
        return list(dict.fromkeys(f"{r['host']}:{r['port']}" for r in self.egress.refused))[:20]

    async def wait(self, timeout: float):
        """Exit code, or None after killing it on timeout."""
        try:
            return await asyncio.wait_for(self.proc.wait(), timeout)
        except asyncio.TimeoutError:
            return None

    async def close(self):
        if self.listener: self.listener.close()
        try:
            if self.cg: self.cg.cleanup()
        finally:
            if self.ctl:
                try: asyncio.get_running_loop().remove_reader(self.ctl)
                except (ValueError, OSError): pass
                self.ctl.close()
            if self.proc and self.proc.returncode is None:
                try: await asyncio.wait_for(self.proc.wait(), 5)
                except asyncio.TimeoutError: pass
            for t in self.tasks:
                if not t.done(): t.cancel()


class Space:
    """A task's private copy of one repo, kept between its commands."""

    def __init__(self, key: str):
        self.dir = STATE / "work" / key
        self.ws, self.home = self.dir / "ws", self.dir / "home"
        self.lock = asyncio.Lock()
        self.servers = {}

    def ensure(self):
        STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        for d in (STATE / "work", self.dir, self.ws, self.home):
            d.mkdir(mode=0o700, exist_ok=True)
        os.utime(self.dir)

    def root(self) -> int:
        self.ensure()
        return T.open_root(self.ws)


class Runner:
    def __init__(self, client_uid: int):
        self.client_uid = client_uid
        self.spaces = {}
        self.runs = asyncio.Semaphore(MAX_RUNS)

    def space(self, key) -> Space:
        if not isinstance(key, str) or not SPACE_RE.match(key): raise ValueError("bad space")
        if key not in self.spaces: self.spaces[key] = Space(key)
        return self.spaces[key]

    async def handle(self, reader, writer):
        sock = writer.get_extra_info("socket")
        try:
            uid = T.peer_uid(sock)
        except OSError:
            uid = -1
        if uid != self.client_uid:
            log(f"[runner] refused a connection from uid {uid}")
            writer.close()
            return
        try:
            while True:
                try:
                    header, payload = await T.read_frame(reader)
                except (asyncio.IncompleteReadError, ConnectionError):
                    return
                try:
                    reply, data = await self.dispatch(header, payload)
                except (ValueError, RuntimeError, OSError, T.TransferError) as e:
                    reply, data = {"error": str(e)[:500]}, b""
                await T.send_frame(writer, reply, data)
        except (OSError, T.TransferError, ValueError) as e:
            log(f"[runner] connection dropped: {e}")
        finally:
            writer.close()

    async def dispatch(self, h: dict, payload: bytes):
        op = h.get("op")
        if op == "ping":
            return {"ok": True, "bwrap": bool(shutil.which("bwrap")), "cgroup": bool(CGROUP_ROOT)}, b""
        space = self.space(h.get("space"))
        if op == "sync": return await self.sync(space, h, payload), b""
        if op == "run": return await self.run(space, h), b""
        if op == "fetch": return self.fetch(space, h)
        if op == "serve": return await self.serve(space, h), b""
        if op in ("stop", "drop"):
            for sb in list(space.servers.values()): await sb.close()
            space.servers.clear()
            if op == "drop":
                async with space.lock:
                    shutil.rmtree(space.dir, ignore_errors=True)
                self.spaces.pop(h["space"], None)
            return {"ok": True}, b""
        raise ValueError(f"unknown op {op!r}")

    async def sync(self, space: Space, h: dict, payload: bytes):
        """Make the copy match the files sent: write what differs, delete what was sent last time and is gone now."""
        paths = h.get("paths")
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths): raise ValueError("bad paths")
        files = T.unpack(payload) if payload else []
        async with space.lock:
            root = space.root()
            try:
                sent_file = space.dir / "sent"
                previous = set(sent_file.read_text().split("\0")) if sent_file.exists() else set()
                now = {T.check_rel(p) for p in paths}
                for rel in sorted(previous - now - {""}):
                    T.delete_file(root, rel)
                changed = 0
                for rel, data, executable in files:
                    if rel not in now: raise ValueError(f"{rel} sent but not listed")
                    try:
                        cur = T.read_file(root, rel)
                    except T.TransferError:   # a link in the way goes; a folder in the way is an error
                        T.delete_file(root, rel)
                        cur = None
                    if cur != (data, executable):
                        T.write_file(root, rel, data, executable)
                        changed += 1
                sent_file.write_text("\0".join(sorted(now)))
            finally:
                os.close(root)
        return {"ok": True, "changed": changed}

    @staticmethod
    def who(h: dict) -> str:
        """The task and Goober a command is for: a word for the connection log."""
        from egress import tag
        return tag(*str(h.get("who") or "").split("~")[:3])

    @staticmethod
    def sites(h: dict) -> list:
        """The sites this command may reach: none unless the orchestrator names them. `net` from an older one is ignored."""
        from egress import clean_site
        raw = h.get("sites", [])
        if not isinstance(raw, list) or len(raw) > MAX_SITES: raise ValueError("bad sites")
        out = [clean_site(s) for s in raw]
        if None in out: raise ValueError("bad sites")
        return out

    async def run(self, space: Space, h: dict):
        command, timeout, sites = h.get("command"), h.get("timeout", 180), self.sites(h)
        if not isinstance(command, str) or not command.strip(): raise ValueError("no command")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= MAX_TIMEOUT:
            raise ValueError("bad timeout")
        async with self.runs, space.lock:
            root = space.root()
            try:
                before = T.walk(root)
            finally:
                os.close(root)
            sb = Sandbox(space, command, sites=sites, who=self.who(h))
            await sb.start()
            try:
                code = await sb.wait(timeout)
            finally:
                await sb.close()
            for t in sb.tasks:
                try: await t
                except BaseException: pass
            root = space.root()
            try:
                changes = T.diff(before, T.walk(root))
            finally:
                os.close(root)
        return {"exit": code, "timed_out": code is None, "output": sb.out.text(), "changes": changes[:20_000],
                "more_changes": max(0, len(changes) - 20_000), "blocked": sb.blocked()}

    def fetch(self, space: Space, h: dict):
        """A tar of the asked-for files, and of every regular file under the asked-for folders."""
        files, dirs = h.get("files", []), h.get("dirs", [])
        if not all(isinstance(p, str) for p in files + dirs): raise ValueError("bad paths")
        root = space.root()
        try:
            wanted = [T.check_rel(p) for p in files]
            if dirs:
                tree = T.walk(root)
                for d in dirs:
                    prefix = T.check_rel(d) + "/"
                    wanted += [p for p, v in sorted(tree.items()) if p.startswith(prefix) and v[0] == "f"]
            safe = []
            for p in wanted:
                try: safe.append(T.check_rel(p))
                except T.TransferError: pass
            data, entries, skipped = T.pack(root, safe)
        finally:
            os.close(root)
        return {"ok": True, "files": len(entries), "skipped": skipped[:200]}, data

    async def serve(self, space: Space, h: dict):
        command, port, sites = h.get("command"), h.get("port"), self.sites(h)
        if not isinstance(command, str) or not command.strip(): raise ValueError("no command")
        if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535 or port in BLOCKED_PORTS:
            raise ValueError(f"port {port} is not allowed")
        live = space.servers.get(port)
        if live and live.proc.returncode is None: return {"up": True, "already": True, "log": ""}
        if sum(len(s.servers) for s in self.spaces.values()) >= MAX_SERVERS:
            raise ValueError(f"at most {MAX_SERVERS} sandboxed servers at once")
        space.ensure()
        sb = Sandbox(space, command, sites=sites, port=port, who=self.who(h))
        await sb.start()
        try:
            await sb.serve_on(port)
            exited = asyncio.ensure_future(sb.proc.wait())
            up = asyncio.ensure_future(sb.up.wait())
            await asyncio.wait({exited, up}, timeout=SERVE_WAIT, return_when=asyncio.FIRST_COMPLETED)
            for f in (exited, up):
                if not f.done(): f.cancel()
        except BaseException:
            await sb.close()
            raise
        if sb.up.is_set() and sb.proc.returncode is None:
            space.servers[port] = sb
            asyncio.ensure_future(self._reap(space, port, sb))
            return {"up": True, "log": sb.out.text()[-1500:], "blocked": sb.blocked()}
        await sb.close()
        return {"up": False, "log": sb.out.text()[-1500:], "blocked": sb.blocked()}

    async def _reap(self, space: Space, port: int, sb: Sandbox):
        await sb.proc.wait()
        if space.servers.get(port) is sb: space.servers.pop(port)
        await sb.close()


def tidy():
    """At start: forget copies unused for a week; remove sandbox cgroups left by a previous run."""
    cutoff = time.time() - STALE_DAYS * 86400
    work = STATE / "work"
    if work.is_dir():
        for d in work.iterdir():
            try:
                if not d.is_symlink() and d.stat().st_mtime < cutoff: shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass
    if CGROUP_ROOT and os.path.isdir(CGROUP_ROOT):
        for d in Path(CGROUP_ROOT).glob("goober-sandbox-*"):
            try:
                (d / "cgroup.kill").write_text("1")
                time.sleep(0.05)
                d.rmdir()
            except OSError:
                pass


async def serve(path: str, client_uid: int):
    runner = Runner(client_uid)
    if os.path.lexists(path):
        if not stat.S_ISSOCK(os.lstat(path).st_mode): raise SystemExit(f"{path} exists and is not a socket")
        os.unlink(path)
    server = await asyncio.start_unix_server(runner.handle, path, limit=1 << 20)
    os.chmod(path, 0o666)   # the folder (0750, group aiuser) and SO_PEERCRED decide who gets in
    log(f"[runner] listening on {path} for uid {client_uid}")
    async with server:
        await server.serve_forever()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--launch"]:
        if len(argv) < 4 or argv[2] != "--": raise SystemExit("usage: --launch CGROUP -- BWRAP...")
        return launch(argv[1], argv[3:])
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--socket", default=SOCKET)
    p.add_argument("--client", default=CLIENT_USER, help="the only user allowed to connect")
    args = p.parse_args(argv)
    if os.geteuid() == 0: raise SystemExit("the task runner must not run as root")
    tidy()
    asyncio.run(serve(args.socket, pwd.getpwnam(args.client).pw_uid))


if __name__ == "__main__":
    main()
