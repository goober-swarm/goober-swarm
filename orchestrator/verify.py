"""The deterministic verify gate (#120): a task with changed files is checked by running the repo's own tests before
its lead's @DONE counts, and before any reviewer looks at it. Copied from the harness pattern "verify inside the
loop" (the working agent owns its QA; a red check never reaches DONE). Standard library only.

Which checks run comes from the repo, in this order:
  1. `.goober/verify`: one shell command per line (blank lines and # comments skipped), when the repo has it;
  2. Goober Swarm itself (orchestrator/tests): compileall + the unit suite, as the pre-push gate runs them;
  3. Python with pytest set up (pytest.ini, or [tool.pytest] in pyproject.toml / setup.cfg [tool:pytest]): pytest;
  4. Node with a real `test` script in package.json: npm test;
otherwise none, and the gate says so instead of passing silently.
"""
import json
import re
from pathlib import Path
from typing import List, Tuple

VERIFY_FILE = ".goober/verify"
MAX_HOLDS = 3          # red gates that hold a lead's @DONE; past that it goes through, marked failed
TIMEOUT = 600          # seconds for one check: a whole suite, maybe on a busy machine (one @RUN gets 180)
EXIT_RE = re.compile(r"-> exit (\S+)")


def checks_for(repo) -> List[Tuple[str, str]]:
    """[(name, shell command)] for this repo; [] when it has no tests the gate knows how to run."""
    root = Path(repo)
    vf = root / VERIFY_FILE
    try:
        if vf.is_file():
            cmds = [ln.strip() for ln in vf.read_text(encoding="utf-8").splitlines()]
            return [(f"verify {i + 1}", c) for i, c in enumerate(x for x in cmds if x and not x.startswith("#"))][:6]
    except OSError:
        pass
    if (root / "orchestrator" / "tests").is_dir():
        return [("compile", "python3 -m compileall -q orchestrator"),
                ("tests", "python3 -m unittest discover -s orchestrator/tests")]
    if (root / "pytest.ini").is_file() or _has(root / "pyproject.toml", "[tool.pytest") or \
            _has(root / "setup.cfg", "[tool:pytest]"):
        return [("tests", "python3 -m pytest -q -x")]
    pkg = root / "package.json"
    if pkg.is_file():
        try: test = (json.loads(pkg.read_text(encoding="utf-8")).get("scripts") or {}).get("test", "")
        except (OSError, ValueError): test = ""
        if test and "no test specified" not in test:
            return [("tests", "npm test --silent")]
    return []


def _has(path: Path, text: str) -> bool:
    try: return path.is_file() and text in path.read_text(encoding="utf-8")
    except OSError: return False


def passed(run_output: str) -> bool:
    """A @RUN-style result ("RUN cmd -> exit 0 …") that exited 0."""
    m = EXIT_RE.search(run_output[:4000])
    return bool(m) and m.group(1) == "0"


def timed_out(run_output: str) -> bool:
    """The check was stopped at its time limit: that says nothing about whether it would have passed."""
    m = EXIT_RE.search(run_output[:4000])
    return bool(m) and m.group(1) == "timeout"


def summary(results: List[Tuple[str, str, str]]) -> str:
    """One line per check: name, ✓/✗, command."""
    return "\n".join(f"{'✓' if passed(out) else '⏱' if timed_out(out) else '✗'} {name}: `{cmd}`"
                     + (" (ran out of time)" if timed_out(out) else "") for name, cmd, out in results)
