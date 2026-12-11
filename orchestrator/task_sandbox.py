"""Sandboxed @RUN and @SERVE (#33): the orchestrator's side of the task runner (task_runner.py).

When Settings → Sandbox is on, a Goober's command never runs as the orchestrator's user. Instead:
  1. the active repo's files (git: tracked and untracked-but-not-ignored; never .git, .env*, keys or dependency
     folders) go to the runner, which keeps a private copy per task and repo;
  2. the runner runs the command there, as goober-task, in bubblewrap, and lists what changed;
  3. changed files that git does not ignore come back, and are copied into the real repo only if every one of
     them is still exactly as it was when sent (else nothing is copied: a conflict), under a rollback journal
     (.goober/apply in the workspace) so a crash midway is undone at the next start.
Every failure is an error the Goober sees; nothing falls back to running the command directly.
"""
import asyncio
import hashlib
import json
import os
import pwd
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional, Set

import task_transfer as T

SOCKET = os.environ.get("GOOBER_TASK_SOCKET", "/run/goober-task/runner.sock")
RUNNER_USER = os.environ.get("GOOBER_TASK_USER", "goober-task")
SERVE_WAIT = 40
GIT = ["git", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false"]
SPACES: Dict[str, Set[str]] = {}   # task id -> runner spaces used, dropped when the task ends
BT3 = "`" * 3


class SandboxError(RuntimeError):
    """The sandbox could not do what was asked; the command did not run outside it either."""


def space_key(tid: str, repo) -> str:
    return hashlib.sha256(f"{tid}\0{Path(repo)}".encode()).hexdigest()[:24]


class Client:
    def __init__(self, path: str = SOCKET, runner_uid: Optional[int] = None):
        self.path, self.runner_uid = path, runner_uid

    def _uid(self) -> int:
        if self.runner_uid is None:
            try:
                self.runner_uid = pwd.getpwnam(RUNNER_USER).pw_uid
            except KeyError:
                raise SandboxError(f"this VM has no {RUNNER_USER} user; the sandbox needs a VM image built "
                                   "after #33 (./vm.sh rebuild)") from None
        return self.runner_uid

    async def call(self, header: dict, payload: bytes = b"", timeout: float = 60):
        uid = self._uid()
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(self.path), 5)
        except (OSError, asyncio.TimeoutError) as e:
            raise SandboxError(f"the task runner is not reachable ({e.__class__.__name__}); "
                               "is goober-task.service running?") from None
        try:
            if T.peer_uid(writer.get_extra_info("socket")) != uid:
                raise SandboxError("the task runner socket is not served by goober-task; refusing to use it")
            await T.send_frame(writer, header, payload)
            reply, data = await asyncio.wait_for(T.read_frame(reader), timeout)
        except (OSError, EOFError, asyncio.IncompleteReadError, asyncio.TimeoutError, T.TransferError, ValueError) as e:
            raise SandboxError(f"the task runner failed ({e.__class__.__name__}: {e})"[:300]) from None
        finally:
            writer.close()
        if "error" in reply: raise SandboxError(str(reply["error"])[:500])
        return reply, data


# ---------- which files ----------
def _is_git(repo: Path) -> bool:
    return (repo / ".git").exists()


def list_files(repo: Path) -> List[str]:
    """Files to send: git's tracked + untracked-not-ignored ones, or a plain walk; never excluded/dependency paths."""
    repo = Path(repo)
    if _is_git(repo):
        p = subprocess.run(GIT + ["-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        if p.returncode != 0: raise SandboxError("git ls-files failed in the active repo")
        names = p.stdout.decode("utf-8", "surrogateescape").split("\0")
    else:
        names = []
        for top, dirs, files in os.walk(repo, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in T.DEFAULT_IGNORED and not T._excluded(d))
            rel = os.path.relpath(top, repo)
            names += [f if rel == "." else f"{rel}/{f}" for f in sorted(files)]
            if len(names) > T.LIMITS["max_files"]: raise SandboxError("too many files in the active folder")
    out = []
    for n in dict.fromkeys(names):
        if not n or T.default_ignored(n): continue
        try:
            out.append(T.check_rel(n))
        except T.TransferError:
            pass
    return out


def ignored(repo: Path, paths: List[str]) -> Set[str]:
    """Which of these paths git ignores (folders end in '/'), plus dependency/cache folders always."""
    out = {p for p in paths if T.default_ignored(p)}
    rest = [p for p in paths if p not in out]
    if rest and _is_git(Path(repo)):
        p = subprocess.run(GIT + ["-C", str(repo), "check-ignore", "-z", "--stdin"], input="\0".join(rest).encode(),
                           capture_output=True, timeout=60)
        if p.returncode not in (0, 1): raise SandboxError("git check-ignore failed in the active repo")
        out |= {x for x in p.stdout.decode("utf-8", "surrogateescape").split("\0") if x}
    return out


# ---------- copy back, with a rollback journal ----------
def _put(path: Path, data: bytes):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview(data)
        while view: view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)


def _apply_dir(ws_root) -> Path:
    return Path(ws_root) / ".goober" / "apply"


def _journal(ws_root, repo: Path, ops) -> Path:
    base = _apply_dir(ws_root)
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    txn = base / f"{int(time.time())}-{secrets.token_hex(4)}"
    txn.mkdir(mode=0o700)
    entries = []
    for i, (rel, cur, _new) in enumerate(ops):
        e = {"path": rel}
        if cur is not None:
            _put(txn / f"b{i}", cur[0])
            e.update(backup=f"b{i}", executable=cur[1])
        entries.append(e)
    _put(txn / "journal.tmp", json.dumps({"repo": str(repo), "ops": entries}).encode())
    os.replace(txn / "journal.tmp", txn / "journal.json")   # from here on, recover() undoes the copy-back
    fd = os.open(txn, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)
    return txn


def _rollback(txn: Path):
    j = json.loads((txn / "journal.json").read_text())
    root = T.open_root(j["repo"])
    try:
        for e in j["ops"]:
            if "backup" in e:
                T.write_file(root, e["path"], (txn / e["backup"]).read_bytes(), bool(e.get("executable")))
            else:
                T.delete_file(root, e["path"])
    finally:
        os.close(root)
    shutil.rmtree(txn)


def recover(ws_root) -> List[str]:
    """Undo any copy-back that was interrupted (crash, power loss). Returns the repos it restored."""
    base, done = _apply_dir(ws_root), []
    if not base.is_dir(): return done
    for txn in sorted(base.iterdir()):
        if txn.is_symlink() or not txn.is_dir(): continue
        if not (txn / "journal.json").exists():   # nothing was changed yet
            shutil.rmtree(txn, ignore_errors=True)
            continue
        try:
            repo = json.loads((txn / "journal.json").read_text())["repo"]
            _rollback(txn)
            done.append(repo)
        except (OSError, ValueError, KeyError, T.TransferError) as e:
            raise SandboxError(f"an interrupted copy-back ({txn}) could not be undone: {e}. Fix the repo by hand, "
                               "then delete that folder.") from None
    return done


def apply_changes(ws_root, repo, baseline: Dict[str, str], writes: Dict[str, tuple], deletes: List[str]) -> dict:
    """Copy validated changes into the live repo: all of them, or (on any conflict) none."""
    recover(ws_root)
    root = T.open_root(repo)
    try:
        conflicts, ops = [], []
        for rel in sorted(set(writes) | set(deletes)):
            try:
                cur = T.read_file(root, T.check_rel(rel))
            except T.TransferError:
                conflicts.append(rel)
                continue
            if (T.sha256(cur[0]) if cur else None) != baseline.get(rel):
                conflicts.append(rel)   # changed in the real repo while the command ran (or never sent)
                continue
            new = writes.get(rel)
            if new == cur: continue
            ops.append((rel, cur, new))
        if conflicts or not ops: return {"applied": [], "conflicts": conflicts}
        txn = _journal(ws_root, Path(repo), ops)
        try:
            for rel, _cur, new in ops:
                if new is None: T.delete_file(root, rel)
                else: T.write_file(root, rel, *new)
        except (OSError, T.TransferError) as e:
            _rollback(txn)
            raise SandboxError(f"copying back failed and was undone: {e}") from None
        shutil.rmtree(txn)
        return {"applied": [(rel, "deleted" if new is None else "new" if cur is None else "changed")
                            for rel, cur, new in ops], "conflicts": []}
    finally:
        os.close(root)


# ---------- the operations ----------
async def _prepare(client: Client, tid: str, repo: Path):
    key = space_key(tid, repo)
    paths = await asyncio.to_thread(list_files, repo)
    root = T.open_root(repo)
    try:
        tar, baseline, skipped = await asyncio.to_thread(T.pack, root, paths)
    except T.TransferError as e:
        raise SandboxError(f"cannot copy the repo into the sandbox: {e}") from None
    finally:
        os.close(root)
    SPACES.setdefault(tid, set()).add(key)
    header = {"op": "sync", "space": key, "paths": sorted(baseline)}
    try:
        await client.call(header, tar, timeout=120)
    except SandboxError:   # the private copy got into a state sync refuses (e.g. a folder where a file goes): start over
        await client.call({"op": "drop", "space": key})
        await client.call(header, tar, timeout=120)
    return key, baseline, skipped


async def _harvest(client: Client, ws_root, repo: Path, key: str, baseline: dict, changes: list) -> str:
    files, dirs, deletes, skipped = [], [], [], []
    for c in changes:
        p, kind = c.get("path"), c.get("kind")
        try:
            T.check_rel(p)
        except T.TransferError:
            skipped.append(str(p))
            continue
        if kind == "newdir": dirs.append(p)
        elif kind in ("add", "mod"):
            (files if c.get("type") == "f" else skipped).append(p)
        elif kind == "del" and p in baseline: deletes.append(p)
    ign = await asyncio.to_thread(ignored, repo, files + [d + "/" for d in dirs])
    files = [f for f in files if f not in ign]
    dirs = [d for d in dirs if d + "/" not in ign]
    writes = {}
    if files or dirs:
        reply, data = await client.call({"op": "fetch", "space": key, "files": files, "dirs": dirs}, timeout=120)
        try:
            got = T.unpack(data)
        except T.TransferError as e:
            raise SandboxError(f"the changed files could not be copied back: {e}") from None
        asked = set(files)
        for rel, _d, _x in got:
            if rel not in asked and not any(rel.startswith(d + "/") for d in dirs):
                raise SandboxError(f"the task runner sent a file that was not asked for: {rel}")
        inside = await asyncio.to_thread(ignored, repo, [rel for rel, _d, _x in got if rel not in asked])
        writes = {rel: (d, x) for rel, d, x in got if rel not in inside}
        skipped += reply.get("skipped", [])
    if not writes and not deletes:
        return f"\n(Nothing to copy back.{_skipped(skipped)})" if changes else ""
    result = await asyncio.to_thread(apply_changes, ws_root, repo, baseline, writes, deletes)
    if result["conflicts"]:
        return (f"\n[COPY-BACK CONFLICT] Nothing was copied back: these changed in the repo while the command ran: "
                f"{', '.join(result['conflicts'][:10])}. Run it again.")
    applied = result["applied"]
    if not applied: return f"\n(No files changed.{_skipped(skipped)})"
    names = ", ".join(f"{rel} ({how})" for rel, how in applied[:15]) + (" …" if len(applied) > 15 else "")
    return f"\nCopied back into the repo: {names}{_skipped(skipped)}"


def _skipped(skipped: list) -> str:
    if not skipped: return ""
    return f" Not copied back (links, special or secret-looking files): {', '.join(map(str, skipped[:8]))}" + \
        (" …" if len(skipped) > 8 else "")


async def run_command(client: Client, ws_root, repo, tid: str, command: str, timeout: int) -> str:
    """@RUN in the sandbox. Returns the text the Goober sees, in the same shape as an unsandboxed run."""
    repo = Path(repo)
    try:
        key, baseline, _skipped_in = await _prepare(client, tid, repo)
        r, _ = await client.call({"op": "run", "space": key, "command": command, "timeout": timeout, "net": True},
                                 timeout=timeout + 60)
        note = await _harvest(client, ws_root, repo, key, baseline, r.get("changes", []))
    except SandboxError as e:
        return f"[RUN ERROR] sandbox: {e}"
    code = f"timeout after {timeout}s" if r.get("timed_out") else r.get("exit")
    text = str(r.get("output", ""))
    if len(text) > 6000: text = text[:1500] + "\n…[truncated]…\n" + text[-4000:]
    return f"RUN {command} -> exit {code} (sandboxed)\n{BT3}\n{text}\n{BT3}{note}"


async def serve_command(client: Client, repo, tid: str, command: str, port: int) -> str:
    """@SERVE in the sandbox: the runner relays the VM's 127.0.0.1:port into it."""
    try:
        key, _baseline, _sk = await _prepare(client, tid, Path(repo))
        r, _ = await client.call({"op": "serve", "space": key, "command": command, "port": port, "net": True},
                                 timeout=SERVE_WAIT + 30)
    except SandboxError as e:
        return f"[SERVE ERROR] sandbox: {e}"
    if r.get("up"):
        return (f"SERVING `{command}` on http://localhost:{port} (sandboxed) — look at it with "
                f"@SHOT:http://localhost:{port}\n{BT3}\n{r.get('log', '')}\n{BT3}")
    return (f"[SERVE ERROR] `{command}` did not start listening on port {port} within {SERVE_WAIT}s (sandboxed). "
            f"Output:\n{BT3}\n{r.get('log', '')}\n{BT3}")


async def end_task(client: Client, tid: str):
    """Stop a finished task's sandboxed servers and delete its private copies."""
    for key in SPACES.pop(tid, set()):
        try:
            await client.call({"op": "drop", "space": key})
        except SandboxError:
            pass
