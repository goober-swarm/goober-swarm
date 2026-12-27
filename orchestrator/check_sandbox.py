"""Try the command sandbox for real, in the VM (#349): `./vm.sh ssh 'python3 /mnt/orchestrator/check_sandbox.py'`.

Runs a few commands through goober-task.service the way the swarm does and says what held. Exit code 1 if anything
didn't. It needs the internet for one small download from PyPI.
  --gate REPO    also run the commit gate on REPO's HEAD in the sandbox
  --cargo REPO   also build and test REPO/link there, as the gate does for a change to link/
Standard library only.
"""
import argparse
import asyncio
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import jobs
import selfdev
import task_sandbox as S

GET = "python3 -c \"import urllib.request as u; print(len(u.urlopen('https://{}/', timeout=20).read()))\""
CONNECT = "python3 -c \"import socket; socket.create_connection(('{}', {}), 5); print('connected')\""
# (what it shows, command, sites, texts the result has, texts it hasn't)
CHECKS = [
    ("a command runs and its file comes back", "echo hi > made.txt && echo $HOME", [], ["-> exit 0", "/home/goober", "made.txt (new)"], []),
    ("it can't see the VM user's files", "ls /home/aiuser /mnt/orchestrator /home/goober/.config", [], [], ["-> exit 0"]),
    ("a site nobody named is refused", GET.format("example.com"), [], ["[NETWORK] Refused: example.com:443"], ["-> exit 0"]),
    ("a site that was allowed answers", GET.format("example.com"), ["example.com"], ["-> exit 0"], ["[NETWORK]"]),
    ("a direct connection fails, even with every site allowed", CONNECT.format("1.1.1.1", 443), ["*"], [], ["-> exit 0", "\nconnected"]),
    ("the host is out of reach", CONNECT.format("10.0.2.2", 22), ["*"], [], ["-> exit 0", "\nconnected"]),
    ("the swarm's own port is out of reach", CONNECT.format("127.0.0.1", 5700), ["*"], [], ["-> exit 0", "\nconnected"]),
    ("a package installs", "pip3 install --quiet --break-system-packages --target lib six && python3 -c 'import sys; sys.path[:0] = [\"lib\"]; "
     "import six; print(six.__name__)'", None, ["-> exit 0", "six"], ["[NETWORK]"]),
]


def small_repo(root: Path, line: str) -> tuple:
    (root / "orchestrator" / "tests").mkdir(parents=True)
    (root / "orchestrator" / "tests" / "test_x.py").write_text(
        f"import os, unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        {line}\n")
    def git(*a):
        return subprocess.run(["git", "-c", "user.name=check", "-c", "user.email=check@localhost", *a], cwd=root, check=True,
                              capture_output=True, text=True).stdout.strip()
    git("init", "-q"); git("add", "."); git("commit", "-q", "-m", "check")
    return root, git("rev-parse", "HEAD")


async def long_job(client, ws: Path, repo: Path) -> str:
    """A job (jobs.py), watched as the swarm does. Its process stays when the caller's connection is gone."""
    job = await jobs.start(client, ws, repo, "check", "j1", "sleep 8; echo made by the job | tee job.txt", [], "check")
    for _ in range(30):
        await asyncio.sleep(1)
        seen = await jobs.look(job)
        if seen and not seen["running"]: break
    note = await jobs.finish(client, job)
    await jobs.drop(client, job)
    return f"exit {(seen or {}).get('exit')}\n{(seen or {}).get('tail')}{note}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--gate", type=Path); ap.add_argument("--cargo", type=Path)
    args = ap.parse_args(argv)
    client, bad = S.Client(), []

    def say(ok: bool, what: str, detail: str, t0: float):
        print(f"{'ok   ' if ok else 'FAIL '} {what} ({time.time() - t0:.0f}s)" + ("" if ok else f"\n{detail}"), flush=True)
        if not ok: bad.append(what)

    with tempfile.TemporaryDirectory() as d:
        ws, repo = Path(d) / "ws", Path(d) / "ws" / "repo"
        repo.mkdir(parents=True); (repo / "a.txt").write_text("a\n")
        for what, cmd, sites, has, hasnt in CHECKS:
            t0 = time.time()
            out = asyncio.run(S.run_command(client, ws, repo, "check", cmd, 120, S.sites_for(cmd) if sites is None else sites))
            say("[RUN ERROR]" not in out and all(x in out for x in has) and not any(x in out for x in hasnt), what, out, t0)
        t0 = time.time()
        out = asyncio.run(long_job(client, ws, repo))
        say("made by the job" in out and "job.txt (new)" in out and "exit 0" in out, "a background job runs on and its file comes back", out, t0)
        asyncio.run(S.end_task(client, "check"))
        for what, line, want in (("the commit gate passes inside", "self.assertEqual(os.environ['HOME'], '/home/goober')", (True, "passed")),
                                 ("the commit gate fails when a test does", "self.fail('on purpose')", (False, "tests"))):
            t0 = time.time()
            g = selfdev.run_gate(*small_repo(Path(d) / want[1], line), timeout=300, sandbox=client)
            say((g.ok, g.step) == want, what, f"{g.step}: {g.detail}", t0)
        if args.gate:
            t0 = time.time()
            sha = subprocess.run(["git", "-C", str(args.gate), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
            g = selfdev.run_gate(args.gate, sha, sandbox=client)
            say(g.ok, f"the commit gate passes on {args.gate}", f"{g.step}: {g.detail}", t0)
        if args.cargo:
            t0, box = time.time(), S.GateBox(client, args.cargo, "check")
            try:
                p = box.run(["cargo", "test", "--locked"], cwd=args.cargo / "link")
                say(p.returncode == 0, "link/ builds and its tests pass", p.stdout[-3000:], t0)
            except (OSError, subprocess.TimeoutExpired) as e:
                say(False, "link/ builds and its tests pass", str(e), t0)
    print("The sandbox holds." if not bad else f"{len(bad)} check(s) failed.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
