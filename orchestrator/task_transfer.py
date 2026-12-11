"""Moving files between the orchestrator and the task runner (#33), without trusting either tree.

Both sides import this: the orchestrator (as aiuser) and the task runner (as goober-task, from a root-owned copy in
/usr/local/lib/goober). Nothing here follows a symlink: every path is opened one component at a time relative to a
directory descriptor with O_NOFOLLOW, and only regular files are read or written. Secret-looking names (.env*, .git,
keys; repo_snapshot.EXCLUDED_NAMES) never cross in either direction.

Messages on the runner socket are frames: a 4-byte big-endian length, a JSON object, then `size` raw payload bytes
(a tar of regular files) when the object has a `size`.
"""
import hashlib
import io
import json
import os
import secrets
import socket
import stat
import struct
import tarfile

from repo_snapshot import _excluded

MAX_HEADER = 16 * 1024 * 1024
MAX_PAYLOAD = 256 * 1024 * 1024
MAX_PATH = 1024
MAX_DEPTH = 64
LIMITS = {"max_files": 20_000, "max_file_bytes": 16 * 1024 * 1024, "max_total_bytes": 128 * 1024 * 1024}
# Never copied in either direction, git repo or not: dependency folders and caches belong to the sandbox copy.
DEFAULT_IGNORED = frozenset({"node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
                             ".ruff_cache", ".tox", ".cache", ".npm", ".yarn", ".pnpm-store", ".next", ".parcel-cache"})
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class TransferError(RuntimeError):
    """A path, file or message is unsafe or over a limit; nothing more is done with it."""


# ---------- frames ----------
async def send_frame(writer, header: dict, payload: bytes = b""):
    if payload: header = dict(header, size=len(payload))
    data = json.dumps(header, separators=(",", ":")).encode()
    if len(data) > MAX_HEADER or len(payload) > MAX_PAYLOAD: raise TransferError("message too large")
    writer.write(struct.pack(">I", len(data)) + data)
    if payload: writer.write(payload)
    await writer.drain()


async def read_frame(reader):
    (n,) = struct.unpack(">I", await reader.readexactly(4))
    if n > MAX_HEADER: raise TransferError("message header too large")
    header = json.loads(await reader.readexactly(n))
    if not isinstance(header, dict): raise TransferError("message is not an object")
    size = header.get("size", 0)
    if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= MAX_PAYLOAD:
        raise TransferError("bad payload size")
    return header, (await reader.readexactly(size) if size else b"")


def peer_uid(sock: socket.socket) -> int:
    """The kernel-verified UID of the process on the other end of a Unix socket (SO_PEERCRED)."""
    _pid, uid, _gid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    return uid


# ---------- paths ----------
def check_rel(path) -> str:
    """A safe relative path (no '', '.', '..', absolute, backslash, NUL, non-UTF-8 or excluded component)."""
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path or "\x00" in path:
        raise TransferError(f"unsafe path {path!r}")
    try:
        if len(path.encode("utf-8")) > MAX_PATH: raise TransferError("path too long")
    except UnicodeError:
        raise TransferError("path is not UTF-8") from None
    parts = path.split("/")
    if len(parts) > MAX_DEPTH: raise TransferError("path too deep")
    for part in parts:
        if part in ("", ".", ".."): raise TransferError(f"unsafe path {path!r}")
        if _excluded(part): raise TransferError(f"excluded path {path!r}")
    return path


def default_ignored(path: str) -> bool:
    return any(part in DEFAULT_IGNORED for part in path.rstrip("/").split("/"))


def open_root(path) -> int:
    return os.open(path, _DIR)


def open_parent(root_fd: int, rel: str, create: bool = False):
    """(fd of rel's parent directory, last name). Every component must be a real directory, never a symlink."""
    parts = check_rel(rel).split("/")
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            try:
                nfd = os.open(part, _DIR, dir_fd=fd)
            except FileNotFoundError:
                if not create: raise
                os.mkdir(part, 0o755, dir_fd=fd)
                nfd = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = nfd
        return fd, parts[-1]
    except OSError as e:
        os.close(fd)
        if isinstance(e, FileNotFoundError): raise
        raise TransferError(f"{rel}: a parent folder is not a real directory") from None
    except BaseException:
        os.close(fd)
        raise


def read_file(root_fd: int, rel: str, limit: int = LIMITS["max_file_bytes"]):
    """(bytes, executable) of a regular file, or None when it does not exist. Links and specials raise."""
    try:
        dfd, name = open_parent(root_fd, rel)
    except FileNotFoundError:
        return None
    try:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        except FileNotFoundError:
            return None
        except OSError:
            raise TransferError(f"{rel} is not a regular file") from None
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode): raise TransferError(f"{rel} is not a regular file")
            if st.st_size > limit: raise TransferError(f"{rel} is larger than {limit} bytes")
            chunks, total = [], 0
            while chunk := os.read(fd, 1 << 20):
                total += len(chunk)
                if total > limit: raise TransferError(f"{rel} is larger than {limit} bytes")
                chunks.append(chunk)
            return b"".join(chunks), bool(st.st_mode & 0o111)
        finally:
            os.close(fd)
    finally:
        os.close(dfd)


def write_file(root_fd: int, rel: str, data: bytes, executable: bool = False):
    """Atomically replace (or create) one regular file. Refuses to replace a directory, link or special file."""
    dfd, name = open_parent(root_fd, rel, create=True)
    try:
        try:
            st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode): raise TransferError(f"{rel} exists and is not a regular file")
        except FileNotFoundError:
            pass
        tmp = f".goober-tmp-{secrets.token_hex(6)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
        try:
            with os.fdopen(fd, "wb", closefd=False) as f:
                f.write(data)
                f.flush()
            os.fchmod(fd, 0o755 if executable else 0o644)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.rename(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
        except OSError:
            os.unlink(tmp, dir_fd=dfd)
            raise TransferError(f"cannot replace {rel}") from None
        os.fsync(dfd)
    finally:
        os.close(dfd)


def delete_file(root_fd: int, rel: str):
    """Remove one regular file or link (never a directory). A missing file is fine."""
    try:
        dfd, name = open_parent(root_fd, rel)
    except FileNotFoundError:
        return
    try:
        try:
            st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
        except FileNotFoundError:
            return
        if not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
            raise TransferError(f"{rel} is not a file")
        os.unlink(name, dir_fd=dfd)
    finally:
        os.close(dfd)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------- tar of regular files ----------
def pack(root_fd: int, paths, limits=None):
    """Tar the given regular files. Returns (tar bytes, {path: sha256}, [skipped paths: links, specials, too big])."""
    cfg = dict(LIMITS, **(limits or {}))
    buf, entries, skipped, total = io.BytesIO(), {}, [], 0
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for rel in paths:
            if rel in entries: continue
            try:
                got = read_file(root_fd, check_rel(rel), cfg["max_file_bytes"])
            except TransferError:
                skipped.append(rel)
                continue
            if got is None: continue
            data, executable = got
            total += len(data)
            if len(entries) >= cfg["max_files"] or total > cfg["max_total_bytes"]:
                raise TransferError(f"more than {cfg['max_files']} files or {cfg['max_total_bytes']} bytes")
            info = tarfile.TarInfo(rel)
            info.size, info.mode = len(data), 0o755 if executable else 0o644
            tf.addfile(info, io.BytesIO(data))
            entries[rel] = sha256(data)
    return buf.getvalue(), entries, skipped


def unpack(payload: bytes, limits=None):
    """[(path, bytes, executable)] from a tar made by pack(). Anything but a safe regular file is refused."""
    cfg = dict(LIMITS, **(limits or {}))
    out, total, seen = [], 0, set()
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as tf:
            for info in tf:
                if not info.isreg(): raise TransferError(f"{info.name}: only regular files may be sent")
                rel = check_rel(info.name)
                if rel in seen: raise TransferError(f"{rel} sent twice")
                seen.add(rel)
                total += info.size
                if info.size > cfg["max_file_bytes"] or total > cfg["max_total_bytes"] or len(out) >= cfg["max_files"]:
                    raise TransferError("files over the size or count limit")
                data = tf.extractfile(info).read()
                if len(data) != info.size: raise TransferError(f"{rel} truncated")
                out.append((rel, data, bool(info.mode & 0o111)))
    except tarfile.TarError as e:
        raise TransferError(f"bad archive: {e}") from None
    return out


# ---------- what changed ----------
def walk(root_fd: int, max_entries: int = 500_000) -> dict:
    """{path: (kind, size, mtime_ns, inode, executable)} for everything under root; kind is f, d, l or o."""
    out = {}

    def rec(fd, prefix, depth):
        if depth > MAX_DEPTH: raise TransferError("folders nested too deep")
        with os.scandir(fd) as it:
            items = list(it)
        for e in items:
            rel = prefix + e.name
            st = e.stat(follow_symlinks=False)
            m = st.st_mode
            kind = "d" if stat.S_ISDIR(m) else "f" if stat.S_ISREG(m) else "l" if stat.S_ISLNK(m) else "o"
            out[rel] = (kind, st.st_size, st.st_mtime_ns, st.st_ino, bool(m & 0o111))
            if len(out) > max_entries: raise TransferError("too many files")
            if kind == "d":
                sub = os.open(e.name, _DIR, dir_fd=fd)
                try:
                    rec(sub, rel + "/", depth + 1)
                finally:
                    os.close(sub)

    rec(root_fd, "", 0)
    return out


def _ancestors(rel: str):
    parts = rel.split("/")
    return ("/".join(parts[:i]) for i in range(1, len(parts)))


def diff(before: dict, after: dict) -> list:
    """Changes between two walk() results. A new folder is one 'newdir' entry, not every file inside it."""
    out, new_dirs = [], set()
    for rel in sorted(after):
        if any(a in new_dirs for a in _ancestors(rel)): continue
        a, b = after[rel], before.get(rel)
        if a[0] == "d":
            if b is None or b[0] != "d":
                new_dirs.add(rel)
                out.append({"path": rel, "kind": "newdir"})
            continue
        if b is None or b[0] == "d":
            out.append({"path": rel, "kind": "add", "type": a[0]})
        elif a[:5] != b[:5]:
            out.append({"path": rel, "kind": "mod", "type": a[0]})
    for rel in sorted(before):
        if rel not in after and before[rel][0] != "d":
            out.append({"path": rel, "kind": "del", "type": before[rel][0]})
    return out
