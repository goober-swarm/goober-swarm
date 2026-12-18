import json, re, subprocess, time
from pathlib import Path
from typing import List, Optional, Tuple

import selfdev

# owner/repo, github.com/owner/repo, https://host/path(.git), git@github.com:owner/repo(.git)
_SHORT = re.compile(r"^(?:github\.com/)?([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")
_SCP = re.compile(r"^git@github\.com:([\w.-]+)/([\w.-]+?)(?:\.git)?$")
_HTTPS = re.compile(r"^https://[\w.-]+(?::\d+)?/[\w./~%-]+$")
_BRANCH = re.compile(r"^[\w./-]{1,100}$")


def normalize_repo(url: str) -> Optional[str]:
    """A clonable https URL, or None. Only https (GitHub shorthands included): no file://, ext:: or options."""
    url = url.strip().strip("`'\"<>")
    if m := _SCP.match(url) or _SHORT.match(url):
        return f"https://github.com/{m[1]}/{m[2]}.git"
    if _HTTPS.match(url) and ".." not in url: return url
    return None


def gh_user() -> str:
    """The GitHub login gh is signed in as ('' if none). Also lets git use gh's credentials (private repos)."""
    try:
        p = subprocess.run(["gh", "api", "user", "-q", ".login"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    login = p.stdout.strip() if p.returncode == 0 else ""
    if login: subprocess.run(["gh", "auth", "setup-git"], capture_output=True, timeout=10)
    return login


class WorkspaceManager:
    def __init__(self, root: str = "/home/aiuser/workspace", repo: str = ""):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.active_repo: Path = self.root
        self.pinned = bool(repo)   # a task's own worktree: always that repo, and never the saved choice
        if repo:
            self.active_repo = Path(repo).resolve()
            return
        self._state = self.root / ".goober" / "active_repo"   # survives restarts
        try:
            saved = self._state.read_text().strip()
            if saved and (self.root / saved / ".git").is_dir(): self.active_repo = (self.root / saved).resolve()
        except OSError:
            pass

    def _remember(self):
        if self.pinned: return
        self._state.parent.mkdir(parents=True, exist_ok=True)
        self._state.write_text("" if self.active_repo == self.root else self.active_repo.name)

    # ---------- one worktree per task: tasks running at once never share a checkout ----------
    TASKS_DIR = "goober-tasks"

    def task_worktree(self, task_id: str, branch: str = "") -> Tuple[str, str]:
        """A git worktree of the active repo for one task, on its own branch goober/<task id>, from origin's default
        branch when there is one (else the current commit). With `branch` (an existing pull request's goober/ branch):
        on that branch as it is on origin. Returns (path, '') or ('', why not)."""
        repo = self.active_repo
        if repo == self.root or not (repo / ".git").exists(): return "", "no active git repo"
        dest = self.root / self.TASKS_DIR / selfdev.task_branch(task_id).split("/", 1)[1]
        if (dest / ".git").exists(): return str(dest), ""
        if branch:
            if not branch.startswith("goober/"): return "", f"{branch} is not a goober/ branch"
            rc, out = self._git(["fetch", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"], cwd=repo,
                                timeout=120)
            if rc != 0: return "", out[-300:]
            dest.parent.mkdir(parents=True, exist_ok=True)
            self._git(["worktree", "prune"], cwd=repo)
            if self._git(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=repo)[0] == 0:
                # -f: the branch may still be checked out where the pull request was made; catch up with origin
                rc, out = self._git(["worktree", "add", "-f", str(dest), branch], cwd=repo)
                if rc != 0: return "", out[-300:]
                self._git(["merge", "--ff-only", f"origin/{branch}"], cwd=dest)
            else:
                rc, out = self._git(["worktree", "add", "-b", branch, str(dest), f"origin/{branch}"], cwd=repo)
                if rc != 0: return "", out[-300:]
            self._identity(dest)
            return str(dest), ""
        branch = selfdev.task_branch(task_id)
        base = "HEAD"
        if self._git(["remote", "get-url", "origin"], cwd=repo)[0] == 0:
            _, head = self._git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=repo)
            default = head.strip().split("/", 1)[1] if head.strip().startswith("origin/") else "main"
            if self._git(["fetch", "origin", default], cwd=repo, timeout=120)[0] == 0: base = f"origin/{default}"
        if self._git(["rev-parse", "--verify", "--quiet", base], cwd=repo)[0] != 0: return "", "the repo has no commits"
        dest.parent.mkdir(parents=True, exist_ok=True)
        self._git(["worktree", "prune"], cwd=repo)
        if self._git(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=repo)[0] == 0:
            rc, out = self._git(["worktree", "add", str(dest), branch], cwd=repo)   # a task reopened: its own branch
        else:
            rc, out = self._git(["worktree", "add", "-b", branch, str(dest), base], cwd=repo)
        if rc != 0: return "", out[-300:]
        self._identity(dest)   # (the refusing pre-push hook is shared: worktrees use the main checkout's hooks)
        return str(dest), ""

    def remove_task_worktree(self, path: str) -> bool:
        """Remove a finished task's worktree, only when nothing in it is uncommitted (its branch stays)."""
        d = Path(path)
        if not (d / ".git").exists() or d.parent != self.root / self.TASKS_DIR: return False
        if self._git(["status", "--porcelain"], cwd=d)[1].strip(): return False
        return self._git(["worktree", "remove", str(d)], cwd=d)[0] == 0

    def unshipped(self, pushed: str = "") -> str:
        """What a task's work still lacks before it reaches a pull request: uncommitted changes, or (Goober Swarm
        itself) commits beyond origin/main that the gate hasn't pushed. '' when nothing is left."""
        rc, out = self._git(["status", "--porcelain"])
        if rc != 0: return ""
        if out.strip(): return f"uncommitted changes ({len(out.strip().splitlines())} file(s))"
        if self._is_self():
            _, ahead = self._git(["rev-list", "--count", "origin/main..HEAD"])
            _, head = self._git(["rev-parse", "HEAD"])
            if ahead.strip() not in ("", "0") and head.strip() != pushed: return f"{ahead.strip()} commit(s) not pushed"
        return ""

    def head(self) -> str:
        rc, out = self._git(["rev-parse", "HEAD"])
        return out.strip() if rc == 0 else ""

    # ---------- GitHub issues: read one, comment on one ----------
    def _slug(self) -> str:
        _, url = self._git(["remote", "get-url", "origin"])
        m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url.strip())
        return m.group(1) if m else ""

    def pr_branch(self, number: str) -> str:
        """The goober/ head branch of an open pull request of Goober Swarm itself, or ''."""
        if not self._is_self() or not str(number).isdigit(): return ""
        rc, out = self._gh(["pr", "view", str(number), "--repo", selfdev.SELF_REPO, "--json",
                            "headRefName,state,isCrossRepository"], timeout=60)
        if rc != 0: return ""
        try: d = json.loads(out)
        except ValueError: return ""
        head = d.get("headRefName") or ""
        return head if d.get("state") == "OPEN" and not d.get("isCrossRepository") and head.startswith("goober/") else ""

    def issue_view(self, number: str) -> str:
        """@GIT:ISSUE:n: an issue of the active repo, with its comments."""
        n = number.strip().lstrip("#")
        if not n.isdigit(): return "[GIT ERROR] @GIT:ISSUE:number (e.g. @GIT:ISSUE:47)"
        if not (slug := self._slug()): return "[GIT ERROR] The active repo's origin isn't on GitHub."
        # (`gh issue view --comments` prints only the comments: an issue without any came back empty, and the lead
        # of #44 blocked because it "couldn't see the issue")
        rc, out = self._gh(["issue", "view", n, "--repo", slug, "--json", "title,state,labels,body,comments"], timeout=60)
        if rc != 0: return f"[GIT ERROR] gh issue view {n}: {out[-400:]}"
        try: d = json.loads(out)
        except ValueError: return f"[GIT ERROR] gh issue view {n}: unreadable answer: {out[:300]}"
        labels = ", ".join(x.get("name", "") for x in d.get("labels") or [])
        text = [f"#{n}: {d.get('title', '')}  [{d.get('state', '')}{'; ' + labels if labels else ''}]", "",
                (d.get("body") or "(no description)").strip()]
        for c in d.get("comments") or []:
            text += ["", f"--- comment by {(c.get('author') or {}).get('login', '?')}:", (c.get("body") or "").strip()]
        return f"[GIT OK] Issue #{n} of {slug}:\n" + "\n".join(text)[:12000]

    def issue_comment(self, number: str, text: str) -> str:
        """@GIT:COMMENT:n|text: comment on an issue (or pull request) of Goober Swarm itself. Other repos belong to
        other people: a comment there is the user's to post."""
        n = number.strip().lstrip("#")
        if not n.isdigit() or not text.strip(): return "[GIT ERROR] @GIT:COMMENT:number|text"
        if not self._is_self():
            return ("[GIT ERROR] Goobers comment only on Goober Swarm's own issues. For this repo, @ASK the user to "
                    "post it, with the text.")
        rc, out = self._gh(["issue", "comment", n, "--repo", selfdev.SELF_REPO, "--body",
                            text.strip()[:6000] + "\n\n_Posted by Goober Swarm._"], timeout=60)
        if rc != 0: return f"[GIT ERROR] gh issue comment {n}: {out[-400:]}"
        url = re.search(r"https://github\.com/\S+", out)
        return f"[GIT OK] Commented on #{n}: {url.group(0) if url else 'posted'}"

    def issue_create(self, title: str, body: str) -> str:
        """Create an issue on Goober Swarm itself, preserving literal Markdown and newlines."""
        if not title.strip() or not body.strip(): return "[GIT ERROR] @GIT:CREATE_ISSUE:title|body"
        if not self._is_self():
            return "[GIT ERROR] Goobers only create issues on Goober Swarm itself. For another repo, ask the user to create it."
        rc, out = self._gh(["issue", "create", "--repo", selfdev.SELF_REPO, "--title", title.strip()[:200],
                            "--body", body], timeout=90)
        if rc != 0: return f"[GIT ERROR] gh issue create: {out[-400:]}"
        url = re.search(r"https://github\.com/\S+/issues/\d+", out)
        return f"[GIT OK] Created issue: {url.group(0) if url else out.strip()[-200:]}"

    def repos(self) -> List[dict]:
        """Git repos in the workspace (top level), newest first."""
        out = []
        for d in self.root.iterdir():
            if d.is_dir() and (d / ".git").is_dir() and not d.name.startswith("."):
                _, url = self._git(["remote", "get-url", "origin"], cwd=d)
                _, br = self._git(["branch", "--show-current"], cwd=d)
                out.append({"name": d.name, "url": url if url.startswith("http") else "", "branch": br,
                            "active": d.resolve() == self.active_repo, "mtime": d.stat().st_mtime})
        return sorted(out, key=lambda r: -r["mtime"])

    def use_repo(self, name: str) -> str:
        """Make workspace/<name> the active repo ('' = the workspace itself)."""
        if not name.strip() or name.strip() in (".", "workspace"):
            self.active_repo = self.root
        else:
            d = (self.root / name.strip()).resolve()
            if d.parent != self.root or not (d / ".git").is_dir(): return f"[GIT ERROR] No repo named {name!r} in the workspace."
            self.active_repo = d
        self._remember()
        return f"[GIT OK] Active repo: {self.active_repo.name if self.active_repo != self.root else 'workspace'}"

    HIDDEN = (".goober_swarm.db", ".env", ".goober")  # .goober: swarm scratch (screenshots, server logs)

    def _safe_path(self, rel_path: str) -> Path:
        target = (self.active_repo / rel_path.strip().strip("`'\"").lstrip("/")).resolve()
        if not target.is_relative_to(self.active_repo):
            raise PermissionError(f"Blocked path: {rel_path}")
        if any(part.startswith(self.HIDDEN) for part in target.relative_to(self.root).parts):
            raise PermissionError(f"Blocked path: {rel_path}")
        return target

    READ_MAX = 24000

    def read_file(self, rel_path: str, lo: int = 0, hi: int = 0) -> str:
        """A file (or a directory listing). lo-hi: those lines, numbered. A file over READ_MAX characters comes back as
        its first lines, numbered, with how to read the rest."""
        try: t = self._safe_path(rel_path)
        except PermissionError as e: return f"[FS ERROR] {e}"
        if not t.exists(): return f"[FS ERROR] Not found: {rel_path}"
        if t.is_dir(): return "\n".join(sorted(p.name + ("/" if p.is_dir() else "") for p in t.iterdir()))
        lines = t.read_text(encoding="utf-8", errors="replace").split("\n")
        if not lo and sum(len(x) + 1 for x in lines) <= self.READ_MAX: return "\n".join(lines)
        lo = max(1, lo or 1)
        hi = min(len(lines), hi or len(lines))
        out, size, end = [], 0, lo - 1
        for i in range(lo - 1, hi):
            row = f"{i + 1:>5}  {lines[i]}"
            if size + len(row) > self.READ_MAX: break
            out.append(row); size += len(row) + 1; end = i + 1
        more = (f"\n[{len(lines)} lines in all; this shows {lo}-{end}. Read more with @READ:{rel_path}:{end + 1}-{min(len(lines), end + 400)}]"
                if end < len(lines) else f"\n[{len(lines)} lines in all]")
        return "\n".join(out) + more

    def write_file(self, rel_path: str, content: str) -> str:
        t = self._safe_path(rel_path)
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(content, encoding="utf-8")
        return f"[FS OK] Wrote {len(content)} bytes to {rel_path}"

    def list_tree(self, max_depth: int = 3) -> str:
        lines = []
        for p in sorted(self.active_repo.rglob("*")):
            if any(x in p.parts for x in [".git", "node_modules", "__pycache__", ".venv"]) or p.name.startswith(self.HIDDEN): continue
            rel = p.relative_to(self.active_repo)
            if len(rel.parts) <= max_depth: lines.append(str(rel) + ("/" if p.is_dir() else ""))
        return "\n".join(lines[:150]) or "(empty workspace)"

    def _git(self, args: list, cwd: Path = None, timeout: int = 300) -> Tuple[int, str]:
        try: p = subprocess.run(["git"] + args, cwd=str(cwd or self.active_repo), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired: return 124, f"git {args[0]} took over {timeout}s; gave up."
        return p.returncode, (p.stdout + "\n" + p.stderr).strip()

    def _gh(self, args: list, timeout: int = 60) -> Tuple[int, str]:
        try: p = subprocess.run(["gh"] + args, cwd=str(self.active_repo), capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e: return 1, f"gh: {e}"
        return p.returncode, (p.stdout + "\n" + p.stderr).strip()

    def _github(self) -> dict:
        """The active repo on GitHub: its slug, default branch, and the repo it was forked from (if any)."""
        _, url = self._git(["remote", "get-url", "origin"])
        m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url.strip())
        if not m: raise ValueError("The active repo's origin isn't on GitHub.")
        slug = m.group(1)
        rc, out = self._gh(["api", f"repos/{slug}", "--jq",
                            '[.default_branch, (.parent.full_name // ""), (.parent.default_branch // "")] | @tsv'])
        if rc != 0: raise ValueError(f"Couldn't ask GitHub about {slug} (is GitHub connected in the swarm?): {out[-300:]}")
        default, parent, parent_default = (out.strip().split("\t") + ["", ""])[:3]
        return {"slug": slug, "default": default, "parent": parent, "parent_default": parent_default}

    def _branch(self) -> str:
        rc, b = self._git(["branch", "--show-current"])
        if rc != 0 or not b.strip(): raise ValueError("Not on a branch (detached HEAD).")
        return b.strip()

    def _rebasing(self) -> str:
        """The branch an unfinished @GIT:SYNC is rebasing ('' when none is)."""
        _, gitdir = self._git(["rev-parse", "--git-dir"])
        head = (self.active_repo / gitdir.strip() / "rebase-merge" / "head-name")
        try: return head.read_text().strip().removeprefix("refs/heads/") if head.is_file() else ""
        except OSError: return ""

    def _conflicted(self) -> List[str]:
        """Files that still have conflict markers (or that git still calls unmerged and haven't been fixed)."""
        _, out = self._git(["diff", "--name-only", "--diff-filter=U"])
        left = []
        for f in out.split():
            try: text = (self.active_repo / f).read_text(encoding="utf-8", errors="replace")
            except OSError: continue
            if re.search(r"^(<{7}|={7}|>{7})( |$)", text, re.M): left.append(f)
        return left

    def _conflict_report(self, branch: str, onto: str, files: List[str]) -> str:
        return (f"[GIT CONFLICT] Syncing {branch} onto {onto} stopped at a conflict in: {', '.join(files)}. Those files now "
                "contain both versions between <<<<<<< / ======= / >>>>>>> markers (ours and theirs). @READ them, keep what "
                "both sides meant (usually both changes), remove the markers with @EDIT, then @GIT:SYNC again to carry on. "
                "@GIT:SYNC:ABORT gives up and puts everything back.")

    def resolve_conflict(self, rel_path: str, how: str) -> str:
        """@GIT:RESOLVE:path|both|mine|upstream: settle every conflict block in a file one way. During a sync (a
        rebase) git's first side is upstream and the second is the branch's own commit ("mine")."""
        if how not in ("both", "mine", "upstream"): return "[GIT ERROR] @GIT:RESOLVE:path|both (or |mine, |upstream)"
        try: f = self._safe_path(rel_path)
        except PermissionError as e: return f"[GIT ERROR] {e}"
        try: text = f.read_text(encoding="utf-8")
        except OSError as e: return f"[GIT ERROR] {rel_path}: {e}"
        out, side, a, b, n = [], None, [], [], 0
        for ln in text.split("\n"):
            if side is None and ln.startswith("<<<<<<< "): side, a, b = "a", [], []; continue
            if side == "a" and re.fullmatch(r"\|{7}.*", ln): side = "base"; continue   # diff3 style: skip the base
            if side in ("a", "base") and ln == "=======": side = "b"; continue
            if side == "b" and ln.startswith(">>>>>>> "):
                out += {"both": a + b, "upstream": a, "mine": b}[how]; side = None; n += 1; continue
            if side == "a": a.append(ln)
            elif side == "b": b.append(ln)
            elif side is None: out.append(ln)
        if side is not None: return f"[GIT ERROR] {rel_path}: a conflict block isn't closed; fix it with @EDIT or @WRITE."
        if not n: return f"[GIT OK] {rel_path} has no conflict blocks."
        f.write_text("\n".join(out), encoding="utf-8")
        return (f"[GIT OK] {rel_path}: {n} conflict(s) settled ({how}). Check it reads right (@READ; with 'both', anything "
                "added twice), then @GIT:SYNC to carry on.")

    def _is_self(self, repo: Path = None) -> bool:
        """The active repo is Goober Swarm itself: every push gated, to a goober/ branch with a pull request (#14, H1)."""
        return selfdev.is_self_repo(self._git(["remote", "get-url", "origin"], cwd=repo)[1])

    def _push_synced(self, gh: dict, branch: str, what: str) -> str:
        if self._is_self():
            return f"[GIT OK] {what}. Not pushed: every push here is gated, so @GIT:COMMIT to test, push and open the PR."
        protected = branch in (gh["default"], "main", "master")
        rc, push = self._git(["push", "-u", "origin", branch] + ([] if protected else ["--force-with-lease"]), timeout=180)
        return f"[GIT OK] {what}" + (f"; pushed.\n{push[-300:]}" if rc == 0 else f"; push failed: {push[-400:]}")

    def sync_upstream(self, abort: bool = False) -> str:
        """@GIT:SYNC: bring the current branch up to date with where it will be merged (the fork's upstream, or the
        repo's default branch) by rebasing onto it, then push. Never force-pushes a default branch. A conflict stops
        the rebase with markers in the files; @GIT:SYNC again continues once they're fixed, @GIT:SYNC:ABORT gives up."""
        if branch := self._rebasing():
            if abort:
                self._git(["rebase", "--abort"])
                return f"[GIT OK] Gave up the sync: {branch} is as it was before."
            if left := self._conflicted(): return self._conflict_report(branch, "upstream", left)
            self._git(["add", "-A"])
            rc, out = self._git(["-c", "core.editor=true", "rebase", "--continue"])
            if rc != 0:
                if left := self._conflicted() or self._git(["diff", "--name-only", "--diff-filter=U"])[1].split():
                    return self._conflict_report(branch, "upstream", left)
                return f"[GIT ERROR] Continuing the sync failed: {out[-400:]}"
            try: gh = self._github()
            except ValueError as e: return f"[GIT ERROR] {e}"
            return self._push_synced(gh, branch, f"Sync finished: {branch} is rebased with the conflicts resolved")
        if abort: return "[GIT OK] No sync in progress."
        try: gh, branch = self._github(), self._branch()
        except ValueError as e: return f"[GIT ERROR] {e}"
        if self._git(["status", "--porcelain"])[1].strip():
            return "[GIT ERROR] There are uncommitted changes: @GIT:COMMIT:message first, then @GIT:SYNC."
        if gh["parent"]:
            want = f"https://github.com/{gh['parent']}.git"
            if self._git(["remote", "get-url", "upstream"])[0] != 0: self._git(["remote", "add", "upstream", want])
            else: self._git(["remote", "set-url", "upstream", want])
            remote, base = "upstream", gh["parent_default"]
        else:
            remote, base = "origin", gh["default"]
        rc, out = self._git(["fetch", remote, base], timeout=180)
        if rc != 0: return f"[GIT ERROR] fetch {remote}/{base}: {out[-400:]}"
        _, behind = self._git(["rev-list", "--count", f"HEAD..{remote}/{base}"])
        if behind.strip() == "0": return f"[GIT OK] {branch} already has everything from {remote}/{base}."
        self._identity(self.active_repo)   # rebasing writes commits: it needs an author
        rc, out = self._git(["rebase", f"{remote}/{base}"])
        if rc != 0:
            _, conflicts = self._git(["diff", "--name-only", "--diff-filter=U"])
            if not conflicts.strip():
                self._git(["rebase", "--abort"])
                return f"[GIT ERROR] Rebasing {branch} onto {remote}/{base} failed; nothing changed: {out[-400:]}"
            return self._conflict_report(branch, f"{remote}/{base}", conflicts.split())
        return self._push_synced(gh, branch, f"Rebased {branch} onto {remote}/{base} ({behind.strip()} new commit(s) from there)")

    def _self_pr(self, branch: str, title: str, body: str = "") -> Tuple[bool, str]:
        """The pull request for a gated goober/ branch of Goober Swarm itself, into main: opened, or the open one."""
        if not branch.startswith("goober/"): return False, f"{branch} is not a goober/ branch"
        rc, out = self._gh(["pr", "list", "--repo", selfdev.SELF_REPO, "--head", branch, "--state", "open",
                            "--json", "url", "--jq", ".[0].url"], timeout=60)
        if rc == 0 and out.strip().startswith("https://"): return True, out.strip().splitlines()[0]
        rc, out = self._gh(["pr", "create", "--repo", selfdev.SELF_REPO, "--head", branch, "--base", "main",
                            "--title", title[:200], "--body", (body.strip() + "\n\n" if body.strip() else "")
                            + "_Opened by Goober Swarm. Its commits passed the pre-push gate (compileall + the full "
                              "unit suite in a fresh clone). A person reviews and merges; Goobers never push main._"],
                           timeout=90)
        url = re.search(r"https://github\.com/\S+/pull/\d+", out)
        return (True, url.group(0)) if url else (False, out.strip()[-400:])

    def open_pr(self, title: str, body: str) -> str:
        """@GIT:PR: open a pull request from the current branch: into the upstream repo for a fork, else into the
        repo's default branch. If one is open already, returns it."""
        if self._rebasing(): return "[GIT ERROR] A @GIT:SYNC is unfinished: fix its conflicts and @GIT:SYNC again first."
        if self._is_self():   # its branches are pushed by the gate only; this just (re)opens the pull request
            try: branch = self._branch()
            except ValueError as e: return f"[GIT ERROR] {e}"
            if not branch.startswith("goober/"):
                return "[GIT ERROR] @GIT:COMMIT:message first: it tests your work and pushes it to a goober/ branch."
            rc, remote = self._git(["ls-remote", "--heads", "origin", branch], timeout=60)
            if rc == 0 and not remote.strip():   # gh's "Head sha can't be blank": there is nothing on GitHub to propose
                return (f"[GIT ERROR] {branch} isn't on GitHub: nothing has been pushed, so there is no pull request. "
                        "@GIT:COMMIT:message tests your work, pushes the branch and opens the pull request.")
            ok, url = self._self_pr(branch, title, body)
            return f"[GIT OK] Pull request: {url}" if ok else f"[GIT ERROR] gh pr create: {url}"
        try: gh, branch = self._github(), self._branch()
        except ValueError as e: return f"[GIT ERROR] {e}"
        target = gh["parent"] or gh["slug"]
        base = gh["parent_default"] if gh["parent"] else gh["default"]
        if not gh["parent"] and branch == base: return f"[GIT ERROR] You're on {base} itself: work on a branch to open a PR."
        if self._git(["status", "--porcelain"])[1].strip():
            return "[GIT ERROR] There are uncommitted changes: @GIT:COMMIT:message first."
        rc, push = self._git(["push", "-u", "origin", branch], timeout=180)
        if rc != 0: return f"[GIT ERROR] push: {push[-400:]}"
        head = f"{gh['slug'].split('/')[0]}:{branch}" if gh["parent"] else branch
        rc, out = self._gh(["pr", "create", "--repo", target, "--head", head, "--base", base, "--title", title[:200],
                            "--body", (body.strip() + "\n\n" if body.strip() else "") + "_Opened by Goober Swarm._"], timeout=90)
        if rc != 0:
            if m := re.search(r"https://github\.com/\S+/pull/\d+", out): return f"[GIT OK] A pull request is already open: {m.group(0)}"
            return f"[GIT ERROR] gh pr create: {out[-500:]}"
        url = re.search(r"https://github\.com/\S+/pull/\d+", out)
        return f"[GIT OK] Opened {url.group(0) if url else out.strip()[-200:]} ({head} → {target}:{base})"

    def clone_repo(self, url: str, branch: str = "") -> str:
        """Clone (or pull, if it's already here) and make it the active repo, on branch ai-goober-swarm."""
        norm = normalize_repo(url)
        if not norm: return f"[GIT ERROR] Not a repo URL: {url!r} (use owner/repo or an https URL)"
        if branch and not _BRANCH.match(branch): return f"[GIT ERROR] Bad branch name: {branch!r}"
        name = norm.rstrip("/").split("/")[-1].removesuffix(".git")
        dest = (self.root / name).resolve()
        if dest.parent != self.root or name.startswith("."): return f"[GIT ERROR] Bad repo name: {name!r}"
        if dest.exists():
            self.active_repo = dest; self._remember()
            if self._is_self(dest): selfdev.install_guard(dest)
            _, out = self._git(["pull"], cwd=dest)
            return f"[GIT] {name} was already here: switched to it and pulled.\n{out}"
        t0 = time.time()
        cmd = ["clone", "--quiet"] + (["-b", branch] if branch else []) + ["--", norm, str(dest)]
        try:
            p = subprocess.run(["git"] + cmd, cwd=str(self.root), capture_output=True, text=True, timeout=300,
                               env={"GIT_TERMINAL_PROMPT": "0", "PATH": "/usr/local/bin:/usr/bin:/bin",
                                    "HOME": str(Path.home())})
        except subprocess.TimeoutExpired:
            return "[GIT ERROR] Clone took over 5 minutes; gave up."
        if p.returncode != 0:
            err = (p.stderr or p.stdout).strip()
            if "could not read Username" in err or "Authentication failed" in err or "not found" in err.lower():
                err += "\n(Private repo? Sign in to GitHub with the 🐙 GitHub button first.)"
            return f"[GIT ERROR] {err[-600:]}"
        self.active_repo = dest; self._remember()
        self._identity(dest)
        if self._is_self(dest):
            selfdev.install_guard(dest)
            return (f"[GIT OK] Cloned {name} in {time.time() - t0:.0f}s; it's now the active repo, on `main`. "
                    "@GIT:COMMIT:message moves your work to the task's goober/ branch, runs the full test suite on it "
                    "in a fresh clone and, only if it passes, pushes that branch and opens a pull request. You never "
                    "push main. Read AGENTS.md first.")
        self._git(["checkout", "-B", "ai-goober-swarm"], cwd=dest)
        return (f"[GIT OK] Cloned {name} in {time.time() - t0:.0f}s; it's now the active repo, on branch "
                "'ai-goober-swarm'. File paths are relative to it.")

    def _identity(self, repo: Path):
        """Commits need an author: the signed-in GitHub account (its private noreply address), else a neutral one."""
        if self._git(["config", "user.email"], cwd=repo)[1].strip(): return
        name, email = "Goober Swarm", "goober-swarm@users.noreply.github.com"
        try:
            p = subprocess.run(["gh", "api", "user", "--jq", '"\\(.id) \\(.login)"'], capture_output=True, text=True, timeout=20)
            if p.returncode == 0 and len(p.stdout.split()) == 2:
                uid, login = p.stdout.split()
                name, email = login, f"{uid}+{login}@users.noreply.github.com"
        except (OSError, subprocess.SubprocessError): pass
        self._git(["config", "user.name", name], cwd=repo)
        self._git(["config", "user.email", email], cwd=repo)

    def git_status(self) -> str:
        _, out = self._git(["status", "-s"])
        return out or "Clean working tree."

    def git_commit_and_push(self, msg: str, branch: str = "", task_id: str = "") -> str:
        if self._rebasing(): return "[GIT ERROR] A @GIT:SYNC is unfinished: fix its conflicts and @GIT:SYNC again first."
        self._identity(self.active_repo)
        if self._is_self():
            return selfdev.gated_push(lambda a: self._git(a, timeout=180), self.active_repo, msg, task_id,
                                      pr=self._self_pr, branch=branch)
        self._git(["add", "-A"])
        _, oc = self._git(["commit", "-m", msg])
        rc, current = self._git(["branch", "--show-current"])
        target = branch or (current.strip() if rc == 0 else "") or "HEAD"
        _, op = self._git(["push", "-u", "origin", target])
        return f"[COMMIT] {oc}\n[PUSH] {op}"
