"""Long-running jobs (#384): a command that outlives the 3 minutes of goober_run, in the same sandbox.

The task runner already keeps a dev server alive for a task, so a job is one: a small supervisor (SUPERVISOR, inside the
sandbox) starts the command, keeps the end of its output, and tells anyone who connects to its port how it is doing. That
works with the runner of every VM that has a sandbox. A job has a private copy of the repo of its own, so that the commands
the Goobers run meanwhile don't get in its way. When it ends or is stopped, its files come back like those of a command.
It lives in the runner's service: a restart of the orchestrator doesn't touch it, a restart of the VM ends it."""
import asyncio
import hashlib
import json
import random
import shlex
import time
from pathlib import Path
from typing import Iterable, List, Optional

import task_sandbox as S
import task_transfer as T

MAX_PER_TASK = 2
MAX_ALL = 4                     # the runner keeps at most 6 servers, dev servers included
MAX_HOURS = 24
PORTS = (20000, 29999)
TAIL = 4000                     # characters of output kept in the task
LOST_AFTER = 4                  # looks in a row without an answer
EVERY = 15                      # seconds between looks

# Shared by both programs below: every regular file, as [size, mtime]
_WALK = r'''
import json, os
SKIP = %r
def walk():
    out = {}
    for top, dirs, files in os.walk("/workspace"):
        dirs[:] = [d for d in dirs if d not in SKIP and not os.path.islink(os.path.join(top, d))]
        for f in files:
            p = os.path.join(top, f)
            try: s = os.lstat(p)
            except OSError: continue
            if (s.st_mode & 0o170000) == 0o100000: out[os.path.relpath(p, "/workspace")] = [s.st_size, s.st_mtime_ns]
    return out
BEFORE = os.path.expanduser("~/.job-before.json")
''' % (sorted(T.DEFAULT_IGNORED),)

SUPERVISOR = _WALK + r'''
import signal, socket, subprocess, sys, threading, time
cmd, limit, t0 = sys.argv[1], float(sys.argv[2]), time.time()
port = int(os.environ.pop("PORT"))
with open(BEFORE, "w") as f: json.dump(walk(), f)
tail, end, why = bytearray(), 0, ""
p = subprocess.Popen(["/bin/sh", "-c", cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                     start_new_session=True, env={**os.environ, "PYTHONUNBUFFERED": "1"})
def read():
    while data := os.read(p.stdout.fileno(), 65536):
        tail.extend(data); del tail[:-8000]
threading.Thread(target=read, daemon=True).start()
def alive():   # the shell, or what it left in the background
    if p.poll() is None: return True
    try: os.killpg(p.pid, 0); return True
    except OSError: return False
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", port)); s.listen(16); s.settimeout(1)
while True:
    if not end and not alive(): time.sleep(0.3); end = time.time()
    if not end and time.time() - t0 > limit:
        why = "time limit"
        try: os.killpg(p.pid, signal.SIGKILL)
        except OSError: pass
    try: c, _ = s.accept()
    except OSError: continue
    try:
        c.sendall(json.dumps({"running": not end, "exit": p.poll(), "secs": int((end or time.time()) - t0), "why": why,
                              "tail": bytes(tail).decode("utf-8", "replace")}).encode())
    except OSError: pass
    c.close()
'''

CHANGES = _WALK + r'''
with open(BEFORE) as f: old = json.load(f)
new = walk(); out = []
for p in sorted({*old, *new}):
    if p not in new: out.append([p, "del", 0])
    elif p not in old: out.append([p, "add", new[p][0]])
    elif old[p] != new[p]: out.append([p, "mod", new[p][0]])
print("\nCHANGES" + json.dumps([len(out), out[:400]]))
'''


def space_key(tid: str, repo, jid: str) -> str:
    return hashlib.sha256(f"{tid}\0{Path(repo)}\0job\0{jid}".encode()).hexdigest()[:24]


def _baseline_file(ws_root, key: str) -> Path:
    return Path(ws_root) / ".goober" / "jobs" / f"{key}.json"


def program(source: str, *args: str) -> str:
    return "exec " + shlex.join(["python3", "-I", "-c", source, *args])


async def start(client: S.Client, ws_root, repo, tid: str, jid: str, command: str, sites: Iterable[str], who: str,
                hours: float = MAX_HOURS) -> dict:
    """Starts it; the job's record. Raises SandboxError when it didn't start."""
    key, sites = space_key(tid, repo, jid), list(sites)
    _, baseline, skipped = await S._prepare(client, tid, Path(repo), key)
    kept = _baseline_file(ws_root, key)
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps(baseline))
    why = ""
    for _ in range(3):
        port = random.randint(*PORTS)
        try:
            r, _ = await client.call({"op": "serve", "space": key, "command": program(SUPERVISOR, command, str(hours * 3600)),
                                      "port": port, "who": who, **S._net(sites)}, timeout=S.SERVE_WAIT + 30)
        except S.SandboxError as e:
            if "already in use" not in (why := str(e)): break
            continue
        if r.get("up"):
            return {"id": jid, "command": command, "sites": sites, "port": port, "space": key, "repo": str(repo), "root": str(ws_root), "state": "running",
                    "started": time.time(), "tail": "", "exit": None, "skipped": skipped[:20]}
        why = str(r.get("log") or "it did not come up")[-500:]
        break
    await drop(client, {"space": key, "root": str(ws_root)})
    raise S.SandboxError(why)


async def look(job: dict, timeout: float = 10) -> Optional[dict]:
    """What the supervisor says, or None when it doesn't answer. It comes from inside the sandbox: only text and numbers count."""
    async def ask():
        r, w = await asyncio.open_connection("127.0.0.1", job["port"])
        try: return await _all(r)
        finally: w.close()
    try: d = json.loads(await asyncio.wait_for(ask(), timeout))
    except (OSError, ValueError, asyncio.TimeoutError): return None
    if not isinstance(d, dict): return None
    code = d.get("exit")
    return {"running": bool(d.get("running")), "exit": code if isinstance(code, int) else None,
            "why": "time limit" if d.get("why") == "time limit" else "", "tail": str(d.get("tail") or "")[-TAIL:]}


async def _all(r: asyncio.StreamReader, limit: int = 200_000) -> bytes:
    out = b""
    while len(out) < limit and (data := await r.read(65536)): out += data
    return out


async def finish(client: S.Client, job: dict) -> str:
    """Stops what still runs and brings the changed files back; the note for the Goober."""
    kept = _baseline_file(job["root"], job["space"])
    try:
        await client.call({"op": "stop", "space": job["space"]}, timeout=60)
        r, _ = await client.call({"op": "run", "space": job["space"], "command": program(CHANGES), "timeout": 120, **S._net([])}, timeout=300)
        found = str(r.get("output", "")).rpartition("\nCHANGES")[2]
        total, rows = json.loads(found)
        baseline = json.loads(kept.read_text())
    except (S.SandboxError, OSError, ValueError, TypeError) as e:
        return f"\n[COPY-BACK ERROR] Its files could not be brought back: {str(e)[:300]}"
    changes, big, size = [], [], 0
    for path, kind, n in rows:
        size += n
        if n > T.LIMITS["max_file_bytes"] or size > T.LIMITS["max_total_bytes"] - 1_000_000: big.append(f"{path} ({n / 1e6:.0f} MB)"); size -= n
        else: changes.append({"path": path, "kind": kind, "type": "f"})
    try: note = await S._harvest(client, job["root"], Path(job["repo"]), job["space"], baseline, changes)
    except S.SandboxError as e: note = f"\n[COPY-BACK ERROR] {e}"
    if big: note += f"\nToo big to copy back, so NOT saved in the repo: {', '.join(big[:10])}. Files up to 16 MB each come back, 128 MB in all."
    if total > len(rows): note += f"\nOnly the first {len(rows)} of {total} changed files were looked at."
    return note


async def drop(client: S.Client, job: dict):
    """Ends it and deletes its copy of the repo."""
    try: await client.call({"op": "drop", "space": job["space"]})
    except S.SandboxError: pass
    _baseline_file(job["root"], job["space"]).unlink(missing_ok=True)


def running(task: Optional[dict]) -> List[dict]:
    return [j for j in (task or {}).get("jobs") or [] if j["state"] == "running"]


def age(job: dict) -> str:
    m = int(((job.get("ended") or time.time()) - job["started"]) / 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


def describe(job: dict) -> str:
    state = {"running": f"runs since {age(job)}", "done": f"ended after {age(job)}, exit {job['exit']}",
             "stopped": f"stopped after {age(job)}", "lost": f"gone after {age(job)} (the VM or the sandbox restarted)"}[job["state"]]
    if job.get("why"): state += f" ({job['why']})"
    return f"JOB {job['id']} {state}: {job['command'][:300]}\n{S.BT3}\n{job['tail'][-TAIL:]}\n{S.BT3}"
