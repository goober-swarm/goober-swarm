"""Core checks for the orchestrator: tag parsing, file reading and editing, the read-only command check, quota
cooldowns and @GIT:SYNC. Standard library only:  python3 -m unittest discover -s orchestrator/tests -v"""
import os, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agents as A            # noqa: E402
import db as DB               # noqa: E402
import git_fs                 # noqa: E402
import protocol as P          # noqa: E402

FENCE = "`" * 3


def workspace(root: Path) -> git_fs.WorkspaceManager:
    ws = git_fs.WorkspaceManager.__new__(git_fs.WorkspaceManager)
    ws.root = ws.active_repo = root.resolve()
    return ws


class Holder:   # the bits of SwarmOrchestrator that _edit and _fit use
    def __init__(self, ws): self.ws = ws


class Tags(unittest.TestCase):
    def test_blaming_own_tools_is_recognised(self):
        """A Goober whose CLI tools are off (on purpose) mustn't give up: such a @BLOCKED is held with a hint."""
        for s in ("Shell access was denied for all five investigations", "I have no shell access",
                  "permission to run the command was rejected",
                  "This turn is blocked by the protocol interface: I am not able to submit or receive "
                  "@READ/@SEARCH/@EDIT/@RUN/@GIT messages from the orchestrator.",
                  "I can't send @RUN commands here"):
            self.assertTrue(P.OWN_TOOLS_RE.search(s), s)
        for s in ("The npm package was not found", "tests failed", "iFlow shut down in April",
                  "I cannot reproduce the bug without a GPU", "unable to reach pypi.org"):
            self.assertFalse(P.OWN_TOOLS_RE.search(s), s)

    def test_leaked_markup_is_cut(self):
        self.assertEqual(P.MARKUP_RE.sub("", "git log -1</arg_value:6124c78e></tool_call:6124c78e>"), "git log -1")
        self.assertEqual(P.MARKUP_RE.sub("", 'echo "a<b>c"'), 'echo "a<b>c"')
        self.assertEqual(P.MARKUP_RE.sub("", 'vibe -p "hi" | head -40</｜DSML｜ parameter>'), 'vibe -p "hi" | head -40')
        self.assertEqual(P.LEAK_RE.sub("", "x</｜DSML｜ parameter>\ny"), "x\ny")
        reply = P.LEAK_RE.sub("", f"@WRITE:a.txt\n{FENCE}\nhi\n{FENCE}</arg_value:6124c78e>\n")
        self.assertEqual([m.group(1) for m in P.WRITE_RE.finditer(reply)], ["a.txt"])

    def test_line_ranges(self):
        self.assertEqual(P.split_range("a.py"), ("a.py", 0, 0))
        self.assertEqual(P.split_range("a.py:10-20"), ("a.py", 10, 20))
        self.assertEqual(P.split_range("a.py#L10-L20"), ("a.py", 10, 20))
        self.assertEqual(P.split_range("x:y.py"), ("x:y.py", 0, 0))

    def test_search_alternation_is_not_a_glob(self):
        self.assertEqual(P.split_search("def classify|classify\\(|verdict"), ("def classify|classify\\(|verdict", ""))
        self.assertEqual(P.split_search("foo|bar"), ("foo|bar", ""))
        self.assertEqual(P.split_search("foo|*.py"), ("foo", "*.py"))
        self.assertEqual(P.split_search("x|orchestrator/"), ("x", "orchestrator/"))
        self.assertEqual(P.split_search("x|agents.py"), ("x", "agents.py"))

    def test_run_takes_heredocs_and_blocks(self):
        reply = "@RUN:python3 - <<'PY'\nimport sys\nprint(1)\nPY\n@DONE:x"
        c = next(P.CMD_RE.finditer(reply))
        self.assertEqual(P.run_body(reply, c.end(), c.group(2)), "python3 - <<'PY'\nimport sys\nprint(1)\nPY")
        reply = f"@RUN:\n{FENCE}bash\nls\nwc -l x\n{FENCE}\n"
        c = next(P.CMD_RE.finditer(reply))
        self.assertEqual(P.run_body(reply, c.end(), c.group(2)), "ls\nwc -l x")
        self.assertEqual(P.run_body("@RUN:ls\nmore", 7, "ls"), "ls")

    def test_split_files_must_look_like_paths(self):
        self.assertEqual(P.split_brief("Add tests|orchestrator/tests/test_x.py, orchestrator/x.py"),
                         ("Add tests", "orchestrator/tests/test_x.py, orchestrator/x.py"))
        self.assertEqual(P.split_brief("codex support|Inspect codex --help and change agents.py"),
                         ("codex support|Inspect codex --help and change agents.py", ""))
        self.assertEqual(P.split_brief("Just a brief"), ("Just a brief", ""))

    def test_edit_tag_parses(self):
        reply = f"@EDIT:s.py\n{FENCE}python\n<<<<<<< SEARCH\na = 1\n=======\na = 10\n>>>>>>> REPLACE\n{FENCE}\n@DONE:ok"
        edits = [(m.group(1), len(P.parse_hunks(m.group(2)))) for m in P.EDIT_RE.finditer(reply)]
        self.assertEqual(edits, [("s.py", 1)])
        self.assertEqual([c.group(1) for c in P.CMD_RE.finditer(reply)], ["DONE"])

    def test_edit_can_fix_git_conflict_markers(self):
        conflict = "<<<<<<< HEAD\nup = 1\n=======\nmine = 2\n>>>>>>> abc123 (msg)"
        body = f"<<<<<<< SEARCH\n{conflict}\n=======\nup = 1\nmine = 2\n>>>>>>> REPLACE"
        self.assertEqual(P.parse_hunks(body), [(conflict, "up = 1\nmine = 2")])

    def test_lead_read_counting(self):
        self.assertTrue(P.RUN_READ_RE.search("cat x.py"))
        self.assertTrue(P.RUN_READ_RE.search("git log | head -5"))
        self.assertFalse(P.RUN_READ_RE.search('python3 -c "p=1; nl=chr(10)"'))
        self.assertFalse(P.RUN_READ_RE.search("wc -l x"))


class Files(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.ws = workspace(self.root)

    def test_big_file_is_numbered_with_next_range(self):
        (self.root / "big.py").write_text("\n".join(f"line {i} " + "x" * 80 for i in range(1, 1001)))
        out = self.ws.read_file("big.py")
        self.assertTrue(out.startswith("    1  line 1 "))
        self.assertIn("Read more with @READ:big.py:", out)
        out = self.ws.read_file("big.py", 500, 502)
        self.assertEqual(out.splitlines()[0][:14], "  500  line 50")
        self.assertIn("this shows 500-502", out)

    def test_small_file_is_whole(self):
        (self.root / "s.txt").write_text("a\nb\n")
        self.assertEqual(self.ws.read_file("s.txt"), "a\nb\n")

    def test_hidden_and_outside_are_blocked(self):
        (self.root / ".env").write_text("K=1")
        self.assertIn("FS ERROR", self.ws.read_file(".env"))
        self.assertIn("FS ERROR", self.ws.read_file("../etc/passwd"))

    def test_edit(self):
        (self.root / "s.py").write_text("a = 1\nb = 2\nc = 3\n")
        h = Holder(self.ws)
        body = ("<<<<<<< SEARCH\nb = 2\n=======\nb = 20\n>>>>>>> REPLACE\n"
                "<<<<<<< SEARCH\nc = 3\n=======\nc = 30\n>>>>>>> REPLACE")
        self.assertTrue(P.SwarmOrchestrator._edit(h, "s.py", body).startswith("[FS OK]"))
        self.assertEqual((self.root / "s.py").read_text(), "a = 1\nb = 20\nc = 30\n")
        res = P.SwarmOrchestrator._edit(h, "s.py", "<<<<<<< SEARCH\nzzz\n=======\nq\n>>>>>>> REPLACE")
        self.assertIn("matches 0 times", res)
        self.assertIn("EDIT ERROR", P.SwarmOrchestrator._edit(h, "../x.py", body))

    def test_secrets_never_reach_a_model(self):
        h = Holder(self.ws)
        key = "sk-or-v1-" + "a1b2c3d4" * 6
        h._guard = lambda: P.Guard([key])
        out = P.SwarmOrchestrator._fit(h, [f"RUN cat .env -> exit 0\nOPENROUTER_API_KEY={key}", "fine"])
        self.assertNotIn(key, out)
        self.assertIn("fine", out)
        out = P.SwarmOrchestrator._fit(h, [f"RUN rev -> exit 0\n{key[::-1]}"])
        self.assertIn("[WITHHELD]", out)
        self.assertNotIn(key[::-1], out)

    def test_feedback_is_capped(self):
        h = Holder(self.ws)
        h._guard = lambda: P.Guard([])
        self.assertLessEqual(len(P.SwarmOrchestrator._fit(h, ["x" * 50000, "y" * 50000])), P.FEEDBACK_MAX)


class ReadOnlyCommands(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        (self.repo / "a.py").write_text("x")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "b.py").write_text("y")
        os.symlink(os.path.expanduser("~"), self.repo / "home")

    def test_safe(self):
        for c in ["git status --short", "git log --oneline -10 && git diff --stat", "grep -n 'def ' a.py | head -50",
                  "wc -l src/*.py", "sed -n '10,40p' a.py", "python3 -m py_compile a.py", "git branch -a",
                  "git remote -v", "rg -n foo", "find . -name '*.py'", "cat .gitignore", "grep -rn foo src",
                  "node --check x.js"]:
            self.assertTrue(P.safe_readonly(c, self.repo), c)

    def test_unsafe(self):
        (self.repo / ".env").write_text("K=1")
        for c in ["rm -rf x", "git push", "git commit -m x", "cat /etc/passwd", "cat ~/.bashrc", "cat ../x",
                  "ls home", "echo hi > a.py", "sed -i 's/a/b/' a.py", "sed -n 'w out' a.py", "python3 x.py",
                  "python3 -c 'import os'", "git branch new", "git branch -D x", "git -c core.pager=sh log",
                  "git log --output=x", "find . -delete", "find . -exec rm {} ;", "rg --pre sh x", "sort -o a.py a.py",
                  "curl http://x", "git fetch", "echo $(id)", "ls `id`", "git remote add x y", "git tag v1",
                  "npm test", "sudo ls", "cat .env", "cat .e*", "git show HEAD:.env", "rg --hidden KEY", "rg -uu KEY",
                  "grep -r KEY .", "ls .goober/shots", "cat a.py\\\nrm -rf /",
                  "ls & touch x", "ls &touch x", "uniq a.py b.py"]:
            self.assertFalse(P.safe_readonly(c, self.repo), c)

    def test_in_the_sandbox_reading_may_look_anywhere(self):
        for c in ["ls /workspace /home /tmp 2>&1", "find /home -name \"x\" -type d 2>&1 | head -20", "ls /tmp 2>&1 | head -10; echo \"===\"; pwd",
                  "pwd && ls -la && whoami && git --version", "ls /home/aiuser/ 2>/dev/null; echo $HOME", "cd /tmp\nls ..", "ls x 2>&1; echo $?",
                  'grep -n "KEEP\\|delay\\|1.0" /workspace/a.py | head -30', "grep -E '(a|b);$' a.py", 'echo "a (b) & c"', "sed -n '/a;/p' a.py"]:
            self.assertTrue(P.safe_readonly(c, self.repo, True), c)
            self.assertFalse(P.safe_readonly(c, self.repo), c)
        for c in ["ls > a.py", "ls 2> a.py", "ls 2>&1 > a.py", "echo x >/dev/null/../a", "ls & touch x", "ls 2>&1 & touch x", "cat $(id)", "echo $HOMEX", "ls\ntouch x",
                  "find / -delete", "find / -exec rm {} ;", "python3 /tmp/x.py", "sort -o a.py b", "curl -sI http://x", "git clone x",
                  "cat .env", "bash -c ls", "ls; make", "git --version; rm x", "cd x && npm test", "ls >/dev/nullx", "uniq a b",
                  "cat \"'$(touch x)'\"", "cat \"'`touch x`'\"", 'echo "a" ; touch "b"', "echo \\' ; touch x '", "echo 'a'; touch 'b'", "ls # '\ntouch x '",
                  'echo "\\\\" ; touch x', "sed -n '1p;w x' a.py", "cat '.env'", 'echo "a|b" > x', "find / '-exec' rm x"]:
            self.assertFalse(P.safe_readonly(c, self.repo, True), c)


class Quotas(unittest.TestCase):
    def test_classify_verdicts(self):
        self.assertEqual(A.classify(1, "Unauthorized: invalid API key"), "AUTH")
        self.assertEqual(A.classify(1, "429 rate limit exceeded"), "RATE")
        self.assertEqual(A.classify(1, "Maximum context length exceeded"), "CONTEXT")
        self.assertEqual(A.classify(0, "The answer is 42."), "OK")

    def test_quota_is_a_cooldown_for_as_long_as_said(self):
        out = "Individual quota reached. Please upgrade your subscription. Resets in 124h19m19s."
        self.assertEqual(A.classify(1, out), "RATE")
        self.assertEqual(A.reset_secs(out), 124 * 3600 + 19 * 60 + 19)
        self.assertEqual(A.reset_secs("rate limit, try again in 3m"), 180)
        self.assertEqual(A.reset_secs("boom"), 0)


class TaskState(unittest.TestCase):
    def test_what_a_restart_needs_is_saved(self):
        d = DB.SwarmDB(os.path.join(tempfile.mkdtemp(), "t.db"))
        t = {"id": "t1", "goal": "g", "lead": "A", "status": "PAUSED", "steps": 0, "result": "", "subtasks": [],
             "active": [], "failed": {"X": 1.0}, "restart_resume": True, "lead_reads": ["a.py"], "errors": 2}
        d.save_task(t)
        u = d.load_tasks()["t1"]
        for k in ("failed", "restart_resume", "lead_reads", "errors"): self.assertEqual(u.get(k), t[k], k)


class AgentCommands(unittest.TestCase):
    def test_blorp_disables_vibes_own_tools(self):
        """BLORP must only use the swarm's @ tags: a Vibe tool call waits for an approval nobody can give."""
        blorp = next(a for a in A.ROSTER if a.name == "BLORP")
        self.assertEqual(blorp.cmd, ["vibe", "-p", "{prompt}", "--max-turns", "8", "--disabled-tools", "*"])

    def test_honk_denies_copilots_own_tools(self):
        """HONK must only use the swarm's @ tags: deny every built-in tool kind Copilot documents."""
        honk = next(a for a in A.ROSTER if a.name == "HONK")
        self.assertEqual(honk.cmd, ["copilot", "-p", "{prompt}", "-s",
                                    "--deny-tool", "shell", "--deny-tool", "write", "--deny-tool", "read",
                                    "--deny-tool", "memory", "--deny-tool", "url"])


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)


class Sync(unittest.TestCase):
    def fork(self, mine: str, theirs: str):
        """upstream 'up' with a commit to theirs.txt, a fork with a commit to `mine` on ai-goober-swarm."""
        s = Path(tempfile.mkdtemp())
        git(s, "init", "-q", "-b", "main", "up"); git(s / "up", "commit", "-q", "--allow-empty", "-m", "base")
        git(s, "clone", "-q", "--bare", "up", "fork.git"); git(s, "clone", "-q", "fork.git", "work")
        git(s / "work", "checkout", "-q", "-b", "ai-goober-swarm")
        (s / "work" / mine).write_text("mine"); git(s / "work", "add", "."); git(s / "work", "commit", "-q", "-m", "mine")
        (s / "up" / theirs).write_text("theirs"); git(s / "up", "add", "."); git(s / "up", "commit", "-q", "-m", "theirs")
        ws = workspace(s / "work")
        ws._github = lambda: {"slug": "me/x", "default": "main", "parent": "them/x", "parent_default": "main"}
        real = ws._git

        def local(args, cwd=None, timeout=300):   # 'upstream' is the local repo, not GitHub
            if args[:2] in (["remote", "add"], ["remote", "set-url"]) and args[2] == "upstream":
                args = args[:3] + [str(s / "up")]
            return real(args, cwd, timeout)
        ws._git = local
        return s, ws

    def test_conflict_fix_and_continue(self):
        s, ws = self.fork("same.txt", "same.txt")
        self.assertIn("[GIT CONFLICT]", res := ws.sync_upstream())
        self.assertIn("same.txt", res)
        self.assertIn("<<<<<<<", (s / "work" / "same.txt").read_text())
        self.assertIn("unfinished", ws.git_commit_and_push("x"))
        self.assertIn("[GIT CONFLICT]", ws.sync_upstream())          # markers still there: not yet
        (s / "work" / "same.txt").write_text("theirs and mine")
        self.assertIn("Sync finished", ws.sync_upstream())
        self.assertEqual((s / "work" / "same.txt").read_text(), "theirs and mine")
        self.assertEqual(ws._rebasing(), "")

    def test_conflict_resolved_with_both(self):
        s, ws = self.fork("same.txt", "same.txt")
        self.assertIn("[GIT CONFLICT]", ws.sync_upstream())
        self.assertIn("1 conflict(s) settled", ws.resolve_conflict("same.txt", "both"))
        self.assertEqual((s / "work" / "same.txt").read_text().strip(), "theirs\nmine")
        self.assertIn("Sync finished", ws.sync_upstream())

    def test_conflict_abort_puts_it_back(self):
        s, ws = self.fork("same.txt", "same.txt")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=s / "work", capture_output=True, text=True).stdout
        self.assertIn("[GIT CONFLICT]", ws.sync_upstream())
        self.assertIn("Gave up", ws.sync_upstream(abort=True))
        self.assertEqual(subprocess.run(["git", "rev-parse", "HEAD"], cwd=s / "work", capture_output=True, text=True).stdout, head)
        self.assertEqual((s / "work" / "same.txt").read_text(), "mine")

    def test_rebases_onto_upstream_and_pushes(self):
        s, ws = self.fork("mine.txt", "theirs.txt")
        self.assertIn("Rebased ai-goober-swarm onto upstream/main", ws.sync_upstream())
        self.assertIn("already has everything", ws.sync_upstream())
        self.assertTrue((s / "work" / "theirs.txt").exists())
        (s / "work" / "dirty.txt").write_text("x")
        self.assertIn("uncommitted", ws.sync_upstream())


if __name__ == "__main__":
    unittest.main()
