"""Text files attached to a task: by an MCP client (`submit_task(context_files=...)` or `library=...`, #365/#392)
or by the person in the chat.

Names and contents are a stranger's text. Context files live outside every repository, in
<workspace>/.goober/context/<task id>/, and library pages in <workspace>/.goober/library/<task id>/, so they can't be
committed, and the swarm's file tools can't reach those folders: a Goober reads a context file with its read tool as
task-context/<name>, and looks up a library page with goober_know, and only this module opens them. A client's files are
deleted when the task ends. The person's context files stay until the task is deleted, because a message continues an
ended task."""
import os, re, shutil
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

MAX_FILES = 20
MAX_FILE_BYTES = 200_000
MAX_PAGES = 200
MAX_PAGE_BYTES = 20_000
MAX_ABOUT = 150
MAX_TOTAL_BYTES = 1_000_000
MAX_NAME = 200
PREFIX = "task-context/"     # what a Goober puts before the name
LINE_MAX = 2000              # a longer line (minified JSON) is shown in pieces, so a line range can reach all of it
PART_RE = re.compile(r"\w[\w.\- ]*")   # one folder or file name: no "..", ":" or "\", no dotfiles, no control characters


def check(files, label: str = "context_files", most: int = MAX_FILES, size: int = MAX_FILE_BYTES) -> Dict[str, bytes]:
    """The files as name -> bytes. Raises ValueError, saying what is wrong, before anything is written."""
    if not files: return {}
    if not isinstance(files, dict): raise ValueError(f"{label} must map file names to their text")
    if len(files) > most: raise ValueError(f"{label}: {len(files)} files, at most {most} are allowed")
    out, total = {}, 0
    for name, text in files.items():
        shown = repr(name)[:120]
        if not isinstance(name, str) or not isinstance(text, str):
            raise ValueError(f"{label}: {shown} must be a file name with its text")
        if len(name) > MAX_NAME: raise ValueError(f"{label}: {shown} is longer than {MAX_NAME} characters")
        if not all(PART_RE.fullmatch(p) and p == p.rstrip(" .") for p in name.split("/")):
            raise ValueError(f"{label}: {shown} is not allowed. Use a relative path such as context/brief.md, with "
                             "letters, digits, '.', '-', '_' and spaces")
        try: data = text.encode("utf-8")
        except UnicodeEncodeError: raise ValueError(f"{label}: {shown} is not valid text") from None
        if len(data) > size:
            raise ValueError(f"{label}: {shown} has {len(data)} bytes, at most {size} per file are allowed")
        total += len(data)
        if total > MAX_TOTAL_BYTES: raise ValueError(f"{label}: more than {MAX_TOTAL_BYTES} bytes in total")
        out[name] = data
    check_names(out, label)
    return out


def check_names(names: Iterable[str], label: str = "context_files"):
    names = list(names)
    folded = {n.casefold() for n in names}
    if len(folded) < len(names): raise ValueError(f"{label}: two names differ only in upper and lower case")
    for n in folded:
        parts = n.split("/")
        if any("/".join(parts[:i]) in folded for i in range(1, len(parts))):
            raise ValueError(f"{label}: {n!r} needs a folder where another file is")


def check_library(library) -> Tuple[Dict[str, bytes], Dict[str, str]]:
    """A task's library (#392): (page name -> bytes, page name -> its one-line about). Raises ValueError, saying what is
    wrong, before anything is written."""
    if not library: return {}, {}
    if not isinstance(library, dict): raise ValueError("library must map page names to pages")
    if len(library) > MAX_PAGES: raise ValueError(f"library: {len(library)} pages, at most {MAX_PAGES} are allowed")
    texts, abouts = {}, {}
    for name, page in library.items():
        shown = repr(name)[:120]
        text, about = (page.get("text"), page.get("about")) if isinstance(page, dict) else (page, None)
        if not isinstance(name, str) or not isinstance(text, str) or not isinstance(about, (str, type(None))):
            raise ValueError(f'library: {shown} must be a page name with {{"about": "one line", "text": "..."}}, or with just its text')
        if about is None: about = next((x for x in text.splitlines() if x.strip()), "").strip()[:MAX_ABOUT]
        elif len(about) > MAX_ABOUT: raise ValueError(f"library: the about of {shown} has {len(about)} characters, at most {MAX_ABOUT} are allowed")
        elif len(about.splitlines()) > 1: raise ValueError(f"library: the about of {shown} must be one line")
        texts[name], abouts[name] = text, " ".join(about.split())
    return check(texts, "library", MAX_PAGES, MAX_PAGE_BYTES), abouts


def tidy(files: Iterable[Tuple[str, str]]) -> Dict[str, bytes]:
    """The person's files, checked, as name -> bytes. Their names come from their disk ("notes (1).md", ".env"), so characters
    that aren't allowed become "_" instead of an error. Two files with one name both stay."""
    out: Dict[str, str] = {}
    for name, text in files:
        name = re.sub(r"[^\w.\- ]", "_", re.split(r"[/\\]", name)[-1]).rstrip(" .")[-150:]
        if not re.match(r"\w", name): name = "_" + name
        stem, dot, ext = name.rpartition(".")
        if not stem: stem, dot, ext = name, "", ""
        taken, n = {x.casefold() for x in out}, 2
        while name.casefold() in taken: name, n = f"{stem}-{n}{dot}{ext}", n + 1
        out[name] = text
    return check(out)


KINDS = ("context", "library")


def _base(root, kind: str = "context") -> Path:
    if kind not in KINDS: raise ValueError(f"bad task-context kind: {kind!r}")
    return Path(root).resolve() / ".goober" / kind


def folder(root, tid: str, kind: str = "context") -> Path:
    if not re.fullmatch(r"[\w-]+", tid): raise ValueError(f"bad task id: {tid!r}")
    return _base(root, kind) / tid


def _inside(d: Path, name: str) -> Path:
    """The file's real path. Refuses one that a symlink takes out of the task's folder."""
    p = d / name
    if d.resolve() != d or p.resolve() != p or not p.is_relative_to(d): raise ValueError(f"{name!r} leaves the task's folder")
    return p


def write(root, tid: str, files: Dict[str, bytes], kind: str = "context"):
    d = folder(root, tid, kind)
    d.mkdir(parents=True, mode=0o700)   # (an existing folder is an error: it isn't this task's)
    try:
        for name, data in files.items():
            p = _inside(d, name)
            p.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as f: f.write(data)
    except Exception:
        remove(root, tid, kind)
        raise


def add(root, tid: str, files: Dict[str, bytes]):
    """Files the person attached to a message. One with the same name takes the place of the earlier one."""
    d = folder(root, tid)
    if d.is_symlink(): raise ValueError("the task's folder is a link")
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    keep = {p.relative_to(d).as_posix(): p.stat().st_size for p in d.rglob("*") if p.is_file() and not p.is_symlink()}
    keep = {n: size for n, size in keep.items() if n not in files}
    check_names([*keep, *files])
    if len(keep) + len(files) > MAX_FILES: raise ValueError(f"A task can have at most {MAX_FILES} attached files")
    if sum(keep.values()) + sum(map(len, files.values())) > MAX_TOTAL_BYTES:
        raise ValueError(f"A task's attached files can be at most {MAX_TOTAL_BYTES // 1000} kB together")
    for name, data in files.items():
        p = _inside(d, name)
        p.unlink(missing_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as f: f.write(data)


def drop(root, tid: str, names: Iterable[str]):
    """Some of a task's files; the others stay."""
    for n in names: _inside(folder(root, tid), n).unlink(missing_ok=True)


def lines(root, tid: str, name: str) -> List[str]:
    text = _inside(folder(root, tid), name).read_text(encoding="utf-8")
    return [row[i:i + LINE_MAX] for row in text.split("\n") for i in range(0, max(1, len(row)), LINE_MAX)]


def page(root, tid: str, name: str) -> str:
    """The text of a library page, as it was sent."""
    return _inside(folder(root, tid, "library"), name).read_bytes().decode("utf-8")


def remove(root, tid: str, kind: str = "context"):
    d = folder(root, tid, kind)
    if d.is_symlink(): d.unlink()
    elif d.exists(): shutil.rmtree(d)


def sweep(root, keep: Iterable[str], kind: str = "context"):
    """At startup: folders of tasks that ended or are gone (a crash came between the two steps)."""
    keep, base = set(keep), _base(root, kind)
    if base.is_symlink() or not base.is_dir(): return
    for d in base.iterdir():
        if d.name not in keep:
            if d.is_dir() and not d.is_symlink(): shutil.rmtree(d, ignore_errors=True)
            else: d.unlink(missing_ok=True)
