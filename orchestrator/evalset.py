"""An eval set from this repository's own history (plan step 19), SWE-bench style: each case is a past fix that came
with tests. The swarm gets the parent commit plus the fix's tests (which fail there) and the original goal; the case
passes when those tests pass afterwards. Results are recorded per orchestrator version, so two versions can be
compared on the same cases (A/B). Standard library only; nothing here calls a model or the network.

Cases are mined from local git history: commits whose subject names an issue "(#N)" and that change both code under
orchestrator/ and a test under orchestrator/tests/.
"""
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional

TEST_RE = re.compile(r"^orchestrator/tests/test_\w+\.py$")
ISSUE_RE = re.compile(r"\(#(\d+)\)")
MAX_CASES = 50


def _git(repo, *args, timeout: int = 60) -> str:
    p = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0: raise RuntimeError(f"git {' '.join(args[:2])}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout


def build_cases(repo, limit: int = 20, scan: int = 400) -> List[dict]:
    """The newest `limit` usable cases in the last `scan` commits of HEAD (no merges)."""
    out = []
    log = _git(repo, "log", "--no-merges", f"-n{scan}", "--format=%H%x1f%s%x1f%ct")
    for line in log.splitlines():
        sha, subject, ts = line.split("\x1f")
        if not ISSUE_RE.search(subject): continue
        files = [f for f in _git(repo, "show", "--name-only", "--format=", sha).splitlines() if f]
        tests = [f for f in files if TEST_RE.match(f)]
        code = [f for f in files if f.startswith("orchestrator/") and f.endswith(".py") and f not in tests]
        if not tests or not code: continue
        try: parent = _git(repo, "rev-parse", f"{sha}^").strip()
        except RuntimeError: continue
        goal = ISSUE_RE.sub("", subject).strip(" .-")
        out.append({"id": sha[:10], "fix": sha, "base": parent, "goal": goal, "issue": ISSUE_RE.search(subject).group(1),
                    "tests": tests, "code_files": code, "at": int(ts)})
        if len(out) >= min(limit, MAX_CASES): break
    return out


def check_command(case: dict) -> str:
    mods = " ".join(Path(t).stem for t in case["tests"])
    return f"cd orchestrator/tests && python3 -m unittest -q {mods}"


def prepare(repo, case: dict, dest) -> Path:
    """A fresh clone at the case's base commit, with the fix's tests copied in and no remote (nothing can be pushed).
    Returns the checkout."""
    dest = Path(dest)
    if dest.exists(): shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _git(dest.parent, "clone", "--quiet", "--no-local", str(Path(repo).resolve()), str(dest), timeout=300)
    _git(dest, "-c", "advice.detachedHead=false", "checkout", "--quiet", case["base"])
    _git(dest, "checkout", case["fix"], "--", *case["tests"])
    _git(dest, "remote", "remove", "origin")
    (dest / ".goober").mkdir(exist_ok=True)
    (dest / ".goober" / "verify").write_text(check_command(case) + "\n", encoding="utf-8")   # the verify gate runs them
    return dest


def goal_for(case: dict) -> str:
    return (f"{case['goal']} (issue #{case['issue']} of Goober Swarm). The tests for it are already in "
            f"{', '.join(case['tests'])} and fail now: make them pass without weakening them. Work in this checkout "
            "and leave your changes in the working tree; do not commit or push.")


def score(checkout, case: dict, timeout: int = 600) -> dict:
    """Run the case's tests in the checkout: {"passed": bool, "detail": tail of the output}."""
    try:
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}   # a stale .pyc must never decide a score
        p = subprocess.run(check_command(case), shell=True, cwd=str(checkout), capture_output=True, text=True,
                           timeout=timeout, env=env)
        return {"passed": p.returncode == 0, "detail": ((p.stdout or "") + (p.stderr or ""))[-1500:]}
    except subprocess.TimeoutExpired:
        return {"passed": False, "detail": f"timed out after {timeout}s"}


def record(path, version: str, case: dict, result: dict, task: Optional[dict] = None):
    """Append one result line: which orchestrator version, which case, passed, and the task's cost."""
    t = task or {}
    row = {"at": round(time.time()), "version": version, "case": case["id"], "passed": bool(result.get("passed")),
           "status": t.get("status"), "turns": t.get("steps"), "tokens": (t.get("usage") or {}).get("tokens"),
           "secs": round((t.get("finished_at") or time.time()) - (t.get("created_at") or time.time()))}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a", encoding="utf-8") as f: f.write(json.dumps(row) + "\n")
    return row


def summarize(path) -> Dict[str, dict]:
    """Per orchestrator version: cases run, passed, pass rate, mean turns and tokens (the A/B view)."""
    out: Dict[str, dict] = {}
    try: rows = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError): return {}
    for r in rows:
        v = out.setdefault(r["version"], {"runs": 0, "passed": 0, "turns": 0, "tokens": 0})
        v["runs"] += 1; v["passed"] += int(r["passed"])
        v["turns"] += r.get("turns") or 0; v["tokens"] += r.get("tokens") or 0
    for v in out.values():
        v["pass_rate"] = round(v["passed"] / v["runs"], 3)
        v["mean_turns"] = round(v.pop("turns") / v["runs"], 1)
        v["mean_tokens"] = round(v.pop("tokens") / v["runs"])
    return out
