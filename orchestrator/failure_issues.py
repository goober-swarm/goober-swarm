"""Self-filed issues (#98): the swarm reports its own repeated failures as GitHub issues on Goober Swarm.

What counts: a Goober whose turns keep going quiet or failing (THRESHOLD in WINDOW seconds), and tasks that keep
pausing because no Goober could take over. One signature is filed once a week at most, MAX_PER_DAY issues in all per
day, and never twice while an issue with the same title is open. Issues get the `goober:triage` label, never
`goober:ready`: a person (or the coordinator) reads them first and relabels the ones worth working on.

Privacy: an issue says which Goober, which model, the kind of failure and how often (#241: gate, edit-format and
tool-error issues name no reason at all). It never carries a task's goal, messages, files, commands or output, which
can be the user's private work. Off with GOOBER_SELF_ISSUES=0.
State: ~/.config/goober/failure_issues.json. GitHub access is the VM's signed-in `gh` (issue_bridge.GitHub).
"""
import json, os, time
from pathlib import Path
from typing import Callable, Dict, List, Optional

import selfdev

LABEL = "goober:triage"
THRESHOLD = 5            # failures of one kind before an issue is drafted
STALL_THRESHOLD = 3      # task pauses before an issue is drafted
WINDOW = 86400           # seconds those are counted over
REFILE_AFTER = 7 * 86400
MAX_PER_DAY = 2
FOOTER = ("\n\n---\n_Filed automatically by Goober Swarm from its own failures (#98). Triage: relabel "
          "`goober:ready` to let the swarm work on it, or close it._")
KINDS = {"TIMEOUT": "keeps going quiet", "ERROR": "keeps failing"}
# The local OpenCode server failing is not a model error (#139): it gets its own kind, one shared signature (a
# burst across Goobers is one server fault, not one issue per Goober) and a title that never blames a model.
SERVER_ERROR = "SERVER_ERROR"
SERVER_SIG = f"{SERVER_ERROR}:opencode-server"
SERVER_TITLE = "OpenCode local server keeps failing Goober turns"


def enabled() -> bool:
    return os.environ.get("GOOBER_SELF_ISSUES", "1").strip() not in ("0", "false", "off", "")


class FailureReporter:
    def __init__(self, gh=None, repo: str = selfdev.SELF_REPO, path: Optional[Path] = None,
                 clock: Callable[[], float] = time.time):
        if gh is None:
            import issue_bridge
            gh = issue_bridge.GitHub()
        self.gh, self.repo, self.clock = gh, repo, clock
        self.path = Path(path or Path.home() / ".config" / "goober" / "failure_issues.json")
        self.state = {"events": {}, "filed": {}, "day": "", "today": 0, "last_error": "", "issues": []}
        try:
            data = json.loads(self.path.read_text())
            if isinstance(data, dict): self.state.update({k: v for k, v in data.items() if k in self.state})
        except (OSError, ValueError):
            pass

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, indent=1))
            os.replace(tmp, self.path)
        except OSError:
            pass

    # ------------------------------------------------------------ what happened
    def turn(self, name: str, verdict: str, model: str = "", reason: str = "") -> Optional[dict]:
        """A Goober's turn ended with `verdict`. Returns an issue draft when this makes a pattern, else None."""
        if verdict == SERVER_ERROR:
            sig, title = SERVER_SIG, SERVER_TITLE
            lines = [
                "Goober turns returned an OpenCode server error {n} times in the past 24 hours. This is the local "
                "OpenCode server failing, not the models: the same error can hit several Goobers on different "
                "providers within a minute.", "",
                "Ideas: read the OpenCode server log for the error ref, restart or health-check the server, and hand "
                "the turn to a Goober on a different agent before trying another OpenCode Goober. The model itself "
                "is not the problem."]
        elif verdict in KINDS:
            m = f" ({model})" if model else ""
            sig, title = f"{verdict}:{name}", f"{name}{m} {KINDS[verdict]}"
            lines = [f"{name}{m} returned {verdict} {{n}} times in the past 24 hours.", "",
                     "Ideas: check the model is still offered and free, shorten its prompt or session, or retire the "
                     "Goober in the registry."]
        else:
            return None
        if reason: lines[1:1] = ["", f"Last reason the orchestrator gave: {reason.strip().splitlines()[0][:300]}"]
        return self._note(sig, title, "\n".join(lines), THRESHOLD)

    def _is_intended_refusal(self, reason: str) -> bool:
        """Check if the reason indicates an intentional refusal."""
        if not reason:
            return False
        refusal_indicators = ["[OWNED]", "[DELEGATE]", "[DENIED]", "denied approval"]
        return any(indicator in reason for indicator in refusal_indicators)

    def gate(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        """Repeated verify-gate failures."""
        if self._is_intended_refusal(reason):
            return None
        return self._failure(name, "GATE", "verify gate keeps failing", model, reason)

    def gate_failure(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        return self.gate(name, model, reason)

    def verify_gate(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        return self.gate(name, model, reason)

    def verify_gate_failure(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        return self.gate(name, model, reason)

    def edit_format(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        """Repeated edit format errors."""
        if self._is_intended_refusal(reason):
            return None
        return self._failure(name, "EDIT_FORMAT", "edit format errors", model, reason)

    def edit_format_error(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        return self.edit_format(name, model, reason)

    def edit_fail(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        return self.edit_format(name, model, reason)

    def edit_error(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        return self.edit_format(name, model, reason)

    def tool_error(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        """Repeated tool errors."""
        if self._is_intended_refusal(reason):
            return None
        return self._failure(name, "TOOL_ERROR", "tool errors", model, reason)

    def tool_failure(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        return self.tool_error(name, model, reason)

    def tool(self, name: str, model: str = "", reason: str = "") -> Optional[dict]:
        return self.tool_error(name, model, reason)

    def _failure(self, name: str, kind: str, label: str, model: str = "", reason: str = "") -> Optional[dict]:
        m = f" ({model})" if model else ""
        sig = f"{kind}:{name}"
        title = f"{name}{m} {label}"
        lines = [f"{name}{m} hit {label} {{n}} times in the past 24 hours.", ""]
        # Privacy: do NOT include reason in issue body for gate/edit_format/tool_error
        body = "\n".join(lines) + "\n\nIdeas: check the tool output and retry."
        return self._note(sig, title, body, THRESHOLD)

    def stall(self, why: str) -> Optional[dict]:
        """A task paused because nobody could take over (why: e.g. "BLIP returned TIMEOUT")."""
        body = ("Tasks paused {n} times in the past 24 hours because no Goober could take over, so they waited for "
                f"a person to press play.\n\nLatest: {why.strip()[:300]}\n\nIdeas: more free Goobers that answer, "
                "retry a paused task by itself after a while, or wake the lead with a smaller prompt.")
        return self._note("stall", "Tasks pause when no Goober can take over", body, STALL_THRESHOLD)

    def _note(self, sig: str, title: str, body: str, threshold: int) -> Optional[dict]:
        now = self.clock()
        ev = [t for t in self.state["events"].get(sig, []) if now - t < WINDOW] + [now]
        self.state["events"][sig] = ev[-50:]
        draft = None
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        if self.state["day"] != day: self.state["day"], self.state["today"] = day, 0
        if (len(ev) >= threshold and now - self.state["filed"].get(sig, 0) > REFILE_AFTER
                and self.state["today"] < MAX_PER_DAY):
            self.state["filed"][sig] = now          # claimed now, so a burst of failures drafts one issue
            self.state["today"] += 1
            draft = {"sig": sig, "title": title, "body": body.replace("{n}", str(len(ev))) + FOOTER}
        self._save()
        return draft

    # ------------------------------------------------------------ GitHub (blocking: run it off the event loop)
    def file(self, draft: dict) -> str:
        """Open the issue unless one with the same title is open. Returns its URL, or "" (reason in last_error)."""
        page = 1
        while True:
            ok, found = self.gh.api(
                "GET", f"repos/{self.repo}/issues?state=open&per_page=100&page={page}")
            if not ok or not isinstance(found, list):
                self.state["last_error"] = (str(found)[:300] if not ok else
                                             "GitHub returned an invalid open issues response")
                self.state["filed"].pop(draft["sig"], None)   # try again next time the pattern shows
                self._save()
                return ""
            for issue in found:
                if (isinstance(issue, dict) and "pull_request" not in issue and
                        issue.get("title") == draft["title"]):
                    self.state["last_error"] = ""
                    self._save()
                    return issue.get("html_url", "")
            if len(found) < 100:
                break
            page += 1
        self.state["last_error"] = ""
        self.gh.api("POST", f"repos/{self.repo}/labels",
                    {"name": LABEL, "color": "fbca04", "description": "Filed by the swarm; a person triages it"})
        ok, out = self.gh.api("POST", f"repos/{self.repo}/issues",
                              {"title": draft["title"], "body": draft["body"], "labels": [LABEL]})
        if not ok or not isinstance(out, dict):
            self.state["last_error"] = str(out)[:300]
            self.state["filed"].pop(draft["sig"], None)   # try again next time the pattern shows
            self._save()
            return ""
        url = out.get("html_url", "")
        self.state["issues"] = (self.state["issues"] + [{"sig": draft["sig"], "url": url, "time": self.clock()}])[-50:]
        self._save()
        return url
