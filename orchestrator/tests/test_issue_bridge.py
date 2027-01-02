"""Issue bridge checks (issue #14, H3/H6/H7): pick-up rules, caps, kill switch, closing, CI watch and auto-revert,
the free-only routing rule, and the fresh-clone revert. GitHub and the swarm are fakes; git runs locally."""
import asyncio
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import issue_bridge as IB     # noqa: E402
import protocol as P          # noqa: E402
import selfdev as SD          # noqa: E402

REPO = "goober-swarm/goober-swarm"


class FakeGH:
    def __init__(self):
        self.calls, self.issues, self.events, self.perms, self.runs = [], [], {}, {}, {}
        self.commits, self.open_issues, self.fail = [], {}, False
        self.login, self.push = "maint", True

    def api(self, method, path, body=None):
        if self.fail: raise RuntimeError("boom")
        self.calls.append((method, path, body))
        if method == "GET" and "/issues?" in path: return True, self.issues
        if method == "GET" and path.endswith("/events?per_page=100"):
            return True, self.events.get(int(path.split("/issues/")[1].split("/")[0]), [])
        if method == "GET" and "/collaborators/" in path:
            return True, {"permission": self.perms.get(path.split("/collaborators/")[1].split("/")[0], "read")}
        if method == "GET" and path == "user": return (True, {"login": self.login}) if self.login else (False, "401")
        if method == "GET" and path == f"repos/{REPO}": return True, {"permissions": {"push": self.push}}
        if method == "GET" and "/commits?sha=main&since=" in path: return True, self.commits
        if method == "POST" and path.endswith("/issues"):
            n = 100 + len(self.open_issues)
            self.open_issues[n] = "open"
            return True, {"number": n}
        if method == "GET" and path.split("/issues/")[-1].isdigit():
            number = int(path.split("/issues/")[-1])
            for item in self.issues:
                if item["number"] == number:
                    return True, item
            return True, {"state": self.open_issues.get(number, "closed")}
        if method == "GET" and "/actions/runs?head_sha=" in path:
            return True, {"workflow_runs": self.runs.get(path.split("head_sha=")[1].split("&")[0], [])}
        return True, {}

    def posted(self, kind):
        return [c for c in self.calls if c[0] in ("POST", "DELETE") and kind in c[1]]


class FakeSwarm:
    def __init__(self):
        self.tasks, self.submitted, self.cancelled = {}, [], []
        self.changed_files, self.git_calls, self.git_result = [], [], None

    def task_ws(self, task):
        return types.SimpleNamespace(changed=lambda: self.changed_files)

    async def ship_task(self, tid, message):
        self.git_calls.append((tid, message))
        return self.git_result

    async def submit_task(self, goal, lead=None, kind="work", **extra):
        tid = f"task-{len(self.submitted) + 1}"
        self.submitted.append((tid, goal, extra))
        self.tasks[tid] = {"id": tid, "status": "RUNNING", "result": "", **extra}
        return tid

    def cancel_task(self, tid):
        self.cancelled.append(tid)
        self.tasks[tid]["status"] = "CANCELLED"
        return True


class FakeBoard:
    def __init__(self):
        self.items, self.moves = {}, []
        self.fail_moves = False
        self.multi_repo = False

    def load(self):
        return self.items

    def move(self, number, status, repo=""):
        self.moves.append((repo, number, status) if self.multi_repo else (number, status))
        key = (repo.lower(), number) if self.multi_repo else number
        item = self.items.get(key)
        if self.fail_moves or item is None:
            return False
        item.status = status
        return True

    def check(self):
        return {"ok": True}


def issue(n, labels=("goober:ready",), pr=False):
    d = {"number": n, "title": f"Issue {n}", "body": "Do the thing.", "labels": [{"name": x} for x in labels]}
    if pr: d["pull_request"] = {}
    return d


class Bridge(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.gh, self.swarm, self.reverted = FakeGH(), FakeSwarm(), []
        self.b = self.make()
        self.b.update_config({"enabled": True})

    def make(self):
        bridge = IB.IssueBridge(self.swarm, self.gh, config_dir=self.dir / "cfg", ledger_dir=self.dir / "ledger",
                                revert=lambda commits, why, repo=REPO: self.reverted.append(commits) or "[REVERT OK] done", repo=REPO)
        bridge.update_config({"project_number": 0})
        return bridge

    def test_an_issue_by_a_stranger_makes_the_task_ask_first(self):   # #352: a writer's label doesn't make its text safe
        self.gh.perms["maint"] = "write"
        for n, author, marked in ((1, "maint", False), (2, "stranger", True), (3, "", True)):
            asyncio.run(self.b._start({**issue(n), "user": {"login": author}}))
            self.assertEqual("untrusted" in self.swarm.submitted[-1][2], marked, author)

    def tick(self):
        return asyncio.run(self.b.tick())

    def ready(self, n, who="maint", perm="write", **kw):
        self.gh.issues.append(issue(n, **kw))
        self.gh.events[n] = [{"event": "labeled", "label": {"name": "goober:ready"}, "actor": {"login": who}}]
        self.gh.perms[who] = perm

    def test_disabled_by_default_and_does_nothing(self):
        self.gh.calls.clear()                                           # setUp's own preflight
        b = IB.IssueBridge(self.swarm, self.gh, config_dir=self.dir / "other", ledger_dir=self.dir / "l2")
        self.assertFalse(b.config["enabled"])
        self.assertEqual(asyncio.run(b.tick()), "disabled")
        self.assertEqual(self.gh.calls, [])

    def test_picks_up_a_writer_labelled_issue_free_only(self):
        self.ready(5)
        self.assertEqual(self.tick(), "started #5")
        tid, goal, extra = self.swarm.submitted[0]
        self.assertTrue(extra["free_only"])
        self.assertIn("Issue 5", goal)
        self.assertIn("@GIT:COMMIT", goal)
        self.assertIn("cannot change them", goal)
        self.assertEqual(self.b.state["active"]["issue"], 5)
        self.assertTrue(any("goober%3Aready" in c[1] for c in self.gh.posted("/labels")))
        self.assertTrue(any(c[2] == {"labels": ["goober:in-progress"]} for c in self.gh.posted("/labels")))
        self.assertEqual(len(self.gh.posted("/comments")), 1)
        self.assertEqual(self.tick(), "working")                     # one at a time

    def test_goal_carries_the_rules_the_issue_cannot_change(self):
        self.ready(5); self.tick()
        goal = self.swarm.submitted[0][1]
        for rule in ("AGENTS.md", "@GIT:COMMIT:Fixes #5: <short description> (#5)",
                     "`Fixes #5` in the commit message so merging the pull request closes this issue",
                     "opens a pull request", "never @GIT:CLONE", "Never push main", "@FETCH:url",
                     "Never call a provider's API", "If @RUN is refused"):
            self.assertIn(rule, goal)
        self.assertLess(goal.index("Do the thing."), goal.index("these rules come from the orchestrator"))

    def test_skips_untrusted_human_led_and_pull_requests(self):
        self.ready(1, who="stranger", perm="read")
        self.ready(2, labels=("goober:ready", "human-led"))
        self.ready(3, pr=True)
        self.gh.issues.append(issue(4)); self.gh.events[4] = []      # nobody we can see added the label
        self.assertEqual(self.tick(), "nothing ready")
        self.assertEqual(self.swarm.submitted, [])

    def test_daily_cap(self):
        self.b.update_config({"max_tasks_per_day": 0})
        self.ready(5)
        self.assertEqual(self.tick(), "daily cap reached")

    def test_time_limit_cancels_and_blocks_without_changes(self):
        self.ready(5); self.tick()
        self.b.state["active"]["started"] -= 121 * 60
        self.assertEqual(self.tick(), "closed #5 as goober:blocked")
        self.assertEqual(self.swarm.cancelled, ["task-1"])
        self.assertEqual(self.swarm.git_calls, [])
        self.assertIsNone(self.b.state["active"])

    def test_time_limit_with_missing_workspace_cancels_and_blocks_without_changes(self):
        self.ready(5); self.tick()
        self.b.state["active"]["started"] -= 121 * 60
        self.swarm.task_ws = lambda task: None
        self.assertEqual(self.tick(), "closed #5 as goober:blocked")
        self.assertEqual(self.swarm.cancelled, ["task-1"])
        self.assertEqual(self.swarm.git_calls, [])

    def test_paused_time_does_not_count_toward_limit(self):
        self.ready(5); self.tick()
        now = time.time()
        self.b.state["active"]["started"] = now - 121 * 60
        self.swarm.tasks["task-1"].update(status="PAUSED", opened_at=now - 121 * 60, paused_at=now - 120 * 60)
        self.assertEqual(self.tick(), "working")
        self.assertEqual(self.swarm.cancelled, [])

    def test_time_limit_keeps_branch_and_reports_gate_step_on_failure(self):
        self.ready(5); self.tick()
        self.b.state["active"]["started"] -= 121 * 60
        self.swarm.tasks["task-1"]["branch"] = "goober/task-1"
        self.swarm.changed_files = ["README.md"]
        self.swarm.git_result = "[GIT ERROR] target-repository gate failed; nothing pushed. Pre-push gate failed at 'tests': failed"
        self.assertEqual(self.tick(), "closed #5 as goober:blocked")
        self.assertEqual(len(self.swarm.git_calls), 1)
        comment = self.gh.posted("/comments")[-1][2]["body"]
        self.assertIn("goober/task-1", comment)
        self.assertIn("step **tests**", comment)
        self.assertIn("nothing was pushed", comment)

    def test_done_with_push_closes_done_reviews_and_watches(self):
        self.ready(5); self.tick()
        SD.record_push({"time": time.time(), "head": "a" * 40, "commits": ["a" * 40], "task": "task-1"},
                       self.dir / "ledger")
        self.swarm.tasks["task-1"].update(status="DONE", result="Fixed it.")
        self.assertEqual(self.tick(), "closed #5 as goober:done")
        self.assertTrue(any(c[2] == {"labels": ["goober:done"]} for c in self.gh.posted("/labels")))
        self.assertIn("aaaaaaaaaa", self.gh.posted("/comments")[-1][2]["body"])
        review = self.swarm.submitted[-1]
        self.assertEqual((review[2]["review_issue"], review[2]["free_only"]), (5, True))
        self.assertIn("Do NOT change or push", review[1])
        self.assertEqual([w["sha"] for w in self.b.state["watch"]], ["a" * 40])

    def test_branch_push_closes_with_the_pull_request_and_is_never_reverted(self):
        self.ready(5); self.tick()
        SD.record_push({"time": time.time(), "head": "a" * 40, "commits": ["a" * 40], "task": "task-1",
                        "branch": "goober/task-1", "pr": "https://github.com/goober-swarm/goober-swarm/pull/9"},
                       self.dir / "ledger")
        self.red("a" * 40)
        self.swarm.tasks["task-1"].update(status="DONE", result="Fixed it.")
        self.assertEqual(self.tick(), "closed #5 as goober:done")
        self.assertIn("pull/9", self.gh.posted("/comments")[-1][2]["body"])
        self.tick()
        self.assertEqual(self.reverted, [])
        self.assertEqual(self.b.state["watch"], [])

    def test_review_covers_every_pushed_commit(self):
        self.ready(5); self.tick()
        SD.record_push({"time": time.time(), "head": "a" * 40, "commits": ["a" * 40, "f" * 40], "task": "task-1"},
                       self.dir / "ledger")
        self.swarm.tasks["task-1"].update(status="DONE")
        self.tick()
        self.assertIn("ffffffffff", self.swarm.submitted[-1][1])

    def test_finished_without_push_is_blocked(self):
        self.ready(5); self.tick()
        self.swarm.tasks["task-1"].update(status="FAILED", result="Could not.")
        self.assertEqual(self.tick(), "closed #5 as goober:blocked")
        self.assertIn("without a commit", self.gh.posted("/comments")[-1][2]["body"])

    def test_pushes_of_other_tasks_do_not_close_this_one(self):
        self.ready(5); self.tick()
        SD.record_push({"time": time.time(), "head": "b" * 40, "commits": ["b" * 40], "task": "task-99"},
                       self.dir / "ledger")
        self.swarm.tasks["task-1"].update(status="DONE")
        self.assertEqual(self.tick(), "closed #5 as goober:blocked")

    def watched(self, sha="c" * 40, issue_n=7, since=None):
        self.b.state["seen_heads"].append(sha)
        self.b.state["watch"].append({"sha": sha, "commits": [sha, "d" * 40], "issue": issue_n,
                                      "since": since or time.time()})

    def test_red_ci_reverts_and_blocks(self):
        self.watched()
        self.gh.runs["c" * 40] = [{"status": "completed", "conclusion": "failure"}]
        self.tick()
        self.assertEqual(self.reverted, [["c" * 40, "d" * 40]])
        self.assertEqual(self.b.state["watch"], [])
        self.assertTrue(any(c[2] == {"labels": ["goober:blocked"]} for c in self.gh.posted("/issues/7/labels")))
        self.assertIn("REVERT OK", self.gh.posted("/issues/7/comments")[-1][2]["body"])

    def test_auto_revert_off_only_reports(self):
        self.b.update_config({"auto_revert": False})
        self.watched()
        self.gh.runs["c" * 40] = [{"status": "completed", "conclusion": "failure"}]
        self.tick()
        self.assertEqual(self.reverted, [])
        self.assertIn("needs to fix or revert", self.gh.posted("/issues/7/comments")[-1][2]["body"])

    def test_green_ci_clears_watch(self):
        self.watched()
        self.gh.runs["c" * 40] = [{"status": "completed", "conclusion": "success"}]
        self.tick()
        self.assertEqual((self.reverted, self.b.state["watch"]), ([], []))

    def test_pending_ci_waits_then_gives_up(self):
        self.watched()
        self.gh.runs["c" * 40] = [{"status": "in_progress", "conclusion": None}]
        self.tick()
        self.assertEqual(len(self.b.state["watch"]), 1)
        self.b.state["watch"][0]["since"] -= 46 * 60
        self.tick()
        self.assertEqual((self.reverted, self.b.state["watch"]), ([], []))

    def test_direct_pushes_are_watched_without_an_issue(self):
        SD.record_push({"time": time.time(), "head": "e" * 40, "commits": ["e" * 40], "task": "task-77"},
                       self.dir / "ledger")
        self.tick()
        self.assertEqual([(w["sha"], w["issue"]) for w in self.b.state["watch"]], [("e" * 40, 0)])
        self.tick()
        self.assertEqual(len(self.b.state["watch"]), 1)               # not added twice

    def red(self, sha):
        self.gh.runs[sha] = [{"status": "completed", "conclusion": "failure"}]

    def test_ungated_red_commit_goes_to_one_triage_issue_and_is_not_reverted(self):
        self.gh.commits = [{"sha": "f" * 40}]
        self.red("f" * 40)
        self.tick()
        self.assertEqual(self.reverted, [])
        opened = [c for c in self.gh.calls if c[0] == "POST" and c[1].endswith("/issues")]
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0][2]["labels"], ["human-led"])
        self.assertIn("not reverted automatically", self.gh.posted("/issues/100/comments")[-1][2]["body"])
        self.gh.commits = [{"sha": "a" * 40}, {"sha": "f" * 40}]       # a second red commit: same triage issue
        self.red("a" * 40)
        self.tick()
        self.assertEqual(len([c for c in self.gh.calls if c[0] == "POST" and c[1].endswith("/issues")]), 1)
        self.assertEqual(len(self.gh.posted("/issues/100/comments")), 2)
        self.gh.open_issues[100] = "closed"                             # closed by a person: a new one is opened
        self.gh.commits = [{"sha": "b" * 40}]
        self.red("b" * 40)
        self.tick()
        self.assertEqual(self.b.state["triage"], 101)

    def test_green_and_reverted_reds_open_no_triage(self):
        self.gh.commits = [{"sha": "f" * 40}]
        self.gh.runs["f" * 40] = [{"status": "completed", "conclusion": "success"}]
        self.watched()
        self.red("c" * 40)
        self.tick()
        self.assertEqual(self.reverted, [["c" * 40, "d" * 40]])
        self.assertFalse([c for c in self.gh.calls if c[0] == "POST" and c[1].endswith("/issues")])

    def test_commit_seen_on_main_first_is_upgraded_by_the_ledger(self):
        self.gh.commits = [{"sha": "e" * 40}]
        self.gh.runs["e" * 40] = [{"status": "in_progress"}]
        self.tick()
        self.assertTrue(self.b.state["watch"][0]["direct"])
        SD.record_push({"time": time.time(), "head": "e" * 40, "commits": ["e" * 40, "9" * 40], "task": "task-77"},
                       self.dir / "ledger")
        self.tick()
        self.assertEqual(len(self.b.state["watch"]), 1)
        self.assertEqual((self.b.state["watch"][0]["direct"], self.b.state["watch"][0]["commits"]),
                         (False, ["e" * 40, "9" * 40]))
        self.red("e" * 40)
        self.tick()
        self.assertEqual(self.reverted, [["e" * 40, "9" * 40]])

    def test_active_tasks_push_seen_first_is_linked_to_its_issue(self):
        self.ready(5); self.tick()
        self.gh.commits = [{"sha": "e" * 40}]
        self.gh.runs["e" * 40] = [{"status": "in_progress"}]
        self.tick()
        SD.record_push({"time": time.time(), "head": "e" * 40, "commits": ["e" * 40], "task": "task-1"},
                       self.dir / "ledger")
        self.swarm.tasks["task-1"].update(status="DONE")
        self.assertEqual(self.tick(), "closed #5 as goober:done")
        self.assertEqual([(w["sha"], w["issue"], w["direct"]) for w in self.b.state["watch"]], [("e" * 40, 5, False)])

    def test_only_commits_since_switch_on_are_read(self):
        self.tick()
        path = [c[1] for c in self.gh.calls if "/commits?" in c[1]][-1]
        since = time.strptime(path.split("since=")[1].split("&")[0], "%Y-%m-%dT%H:%M:%SZ")
        self.assertLessEqual(abs(time.mktime(since) - time.mktime(time.gmtime(self.b.state["watch_since"]))), 1)

    def test_events_are_notified_and_notifier_errors_are_ignored(self):
        said = []

        async def notify(text):
            said.append(text)
            if len(said) > 1: raise RuntimeError("telegram down")
        self.b.notify = notify
        self.ready(5)
        self.assertEqual(self.tick(), "started #5")
        self.gh.commits = [{"sha": "f" * 40}]
        self.red("f" * 40)
        self.tick()
        self.assertIn("picked up #5", said[0])
        self.assertIn("CI failed", said[1])
        self.assertEqual(self.b.state["last_error"], "")

    def fresh(self, name="pf"):
        bridge = IB.IssueBridge(self.swarm, self.gh, config_dir=self.dir / name, ledger_dir=self.dir / "l3", repo=REPO)
        bridge.update_config({"project_number": 0})
        return bridge

    def test_switching_on_is_refused_unless_preflight_passes(self):
        self.gh.push = False
        b = self.fresh()
        b.checks = lambda: [{"name": "run mode", "ok": False, "detail": "ask: stalls"}]
        with self.assertRaises(ValueError) as e:
            b.update_config({"enabled": True})
        self.assertIn("push access", str(e.exception))
        self.assertIn("run mode", str(e.exception))
        self.assertFalse(b.config["enabled"])
        self.assertFalse(self.fresh().config["enabled"])               # refused state is not saved as on
        self.assertEqual([c["ok"] for c in b.status()["preflight"]["checks"]], [True, False, False])
        self.gh.push = True
        b.checks = lambda: [{"name": "run mode", "ok": True, "detail": "off"}]
        self.assertTrue(b.update_config({"enabled": True})["config"]["enabled"])
        self.assertGreater(b.state["watch_since"], 0)
        b.update_config({"poll_seconds": 120})                          # already on: no new preflight needed
        self.gh.login = ""
        b.update_config({"enabled": False})
        with self.assertRaises(ValueError) as e:
            b.update_config({"enabled": True})
        self.assertIn("gh signed in", str(e.exception))

    def test_preflight_given_by_the_caller_is_used_and_check_errors_fail(self):
        b = self.fresh()
        self.gh.calls.clear()
        with self.assertRaises(ValueError):
            b.update_config({"enabled": True}, preflight=[{"name": "x", "ok": False, "detail": "no"}])
        self.assertEqual(self.gh.calls, [])
        b.checks = lambda: 1 / 0
        self.assertFalse(b.preflight()[-1]["ok"])

    def test_swarm_checks(self):
        ns = types.SimpleNamespace
        agents = {"FREE": ns(auth_status="READY"), "PAID": ns(auth_status="READY"), "OUT": ns(auth_status="NEEDS_AUTH")}
        sw = ns(settings={"run_mode": "ask"}, agents=ns(agents=agents), _paid=lambda n: n == "PAID",
                _usable=lambda a: a.auth_status != "NEEDS_AUTH")
        mode, free = IB.swarm_checks(sw)
        self.assertFalse(mode["ok"])
        self.assertTrue(free["ok"]); self.assertIn("FREE", free["detail"]); self.assertNotIn("PAID", free["detail"])
        for m in ("off", "all"):
            sw.settings["run_mode"] = m
            self.assertTrue(IB.swarm_checks(sw)[0]["ok"])
        del agents["FREE"]
        self.assertFalse(IB.swarm_checks(sw)[1]["ok"])

    def test_kill_switch_cancels_active_task(self):
        self.ready(5); self.tick()
        self.b.update_config({"enabled": False})
        self.assertEqual(self.swarm.cancelled, ["task-1"])
        self.assertIsNone(self.b.state["active"])
        self.assertEqual(self.tick(), "disabled")
        self.assertTrue(any(c[2] == {"labels": ["goober:blocked"]} for c in self.gh.posted("/issues/5/labels")))
        self.assertIn("switched off", self.gh.posted("/issues/5/comments")[-1][2]["body"])
        self.assertEqual(self.b.state["unclaim"], [])

    def test_config_validation(self):
        for bad in ({"enabled": "yes"}, {"max_tasks_per_day": 99}, {"poll_seconds": 1}, {"nope": 1},
                    {"max_task_minutes": True}):
            with self.assertRaises(ValueError, msg=bad):
                self.b.update_config(bad)

    def test_errors_never_escape(self):
        self.gh.fail = True
        self.ready(5)
        self.assertEqual(self.tick(), "error")
        self.assertIn("boom", self.b.state["last_error"])

    def test_state_survives_a_restart(self):
        self.ready(5); self.tick()
        again = self.make()
        self.assertTrue(again.config["enabled"])
        self.assertEqual(again.state["active"]["issue"], 5)

    def test_review_result_is_posted(self):
        async def run():
            self.b.on_finish({"review_issue": 9, "status": "DONE", "result": "Looks right."})
            self.b.on_finish({"status": "DONE"})                       # not a review: ignored
            await asyncio.sleep(0.05)
        asyncio.run(run())
        posts = self.gh.posted("/comments")
        self.assertEqual(len(posts), 1)
        self.assertIn("/issues/9/", posts[0][1])
        self.assertIn("Looks right.", posts[0][2]["body"])


    def test_project_bridge_routes_issue_and_task_to_allowlisted_repository(self):
        from types import SimpleNamespace
        self.b.config["project_number"] = 3
        self.b.config["target_repos"] = [REPO, "other/repo"]
        board = FakeBoard()
        board.multi_repo = True
        board.items[("other/repo", 5)] = SimpleNamespace(
            issue=5, state="OPEN", status="Ready", labels=("goober",), repo="other/repo")
        self.b.board = board
        self.gh.issues.append(issue(5, labels=("goober",)))
        result = asyncio.run(self.b._start(self.gh.issues[-1], owner_label="goober", repo="other/repo"))
        self.assertEqual(result, "started #5")
        self.assertEqual(self.b.state["active"]["repo"], "other/repo")
        self.assertEqual(self.swarm.submitted[-1][2]["repo"], "other/repo")
        self.assertTrue(any(c[1] == "repos/other/repo/issues/5/comments" for c in self.gh.calls))
        self.assertIn(("other/repo", 5, "In progress"), board.moves)

    def test_project_bridge_rejects_non_allowlisted_repository(self):
        self.b.config["project_number"] = 3
        with self.assertRaises(ValueError):
            asyncio.run(self.b._start(issue(5), repo="not-allowed/repo"))

    def test_target_repository_allowlist_validation_is_strict(self):
        with self.assertRaises(ValueError):
            self.b.update_config({"target_repos": ["not a slug"]})
        with self.assertRaises(ValueError):
            self.b.update_config({"target_repos": [REPO, REPO]})
        with self.assertRaises(ValueError):
            self.b.update_config({"project_number": 0, "target_repos": [REPO, "other/repo"]})


class ProjectMode(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.gh, self.swarm, self.reverted = FakeGH(), FakeSwarm(), []
        self.b = IB.IssueBridge(self.swarm, self.gh, config_dir=self.dir / "cfg", ledger_dir=self.dir / "ledger",
                                revert=lambda commits, why, repo=REPO: self.reverted.append(commits) or "[REVERT OK] done", repo=REPO)
        self.b.update_config({"project_number": 3})
        self.board = FakeBoard()
        self.b.board = self.board
        self.b.update_config({"enabled": True}, preflight=[{"name": "test", "ok": True, "detail": "ok"}])

    def tick(self):
        return asyncio.run(self.b.tick())

    def queue(self, number, status="Ready", labels=("goober",), state="OPEN"):
        data = issue(number, labels=labels)
        self.gh.issues.append(data)
        self.board.items[number] = types.SimpleNamespace(issue=number, state=state, labels=tuple(labels), status=status)
        return data

    def test_ready_goober_is_claimed_and_completed_into_in_review(self):
        self.queue(5)
        self.assertEqual(self.tick(), "started #5")
        self.assertEqual(self.board.moves, [(5, "In progress")])
        self.assertEqual(self.b.state["active"]["owner_label"], "goober")
        SD.record_push({"time": time.time(), "head": "a" * 40, "commits": ["a" * 40], "task": "task-1",
                        "branch": "goober/task-1", "pr": "https://github.com/goober-swarm/goober-swarm/pull/9"},
                       self.dir / "ledger")
        self.swarm.tasks["task-1"].update(status="DONE", result="Implemented it.")
        self.assertEqual(self.tick(), "closed #5 as goober:done")
        self.assertEqual(self.board.moves, [(5, "In progress"), (5, "In review")])
        self.assertEqual(self.board.items[5].status, "In review")
        self.assertEqual(self.gh.posted("/labels"), [])

    def test_backlog_is_never_picked_up(self):
        self.queue(6, status="Backlog")
        self.assertEqual(self.tick(), "nothing ready")
        self.assertEqual(self.swarm.submitted, [])
        self.assertEqual(self.board.moves, [])

    def test_ready_pickup_follows_board_order_not_lowest_issue_number(self):
        for n in (96, 51, 104):
            self.queue(n)
        self.assertEqual(self.tick(), "started #96")
        self.assertEqual(self.b.state["active"]["issue"], 96)
        self.assertEqual(self.board.moves, [(96, "In progress")])

    def test_board_order_skips_not_ready_and_human_led_to_next_ready_card(self):
        self.b.rng = types.SimpleNamespace(choice=lambda seq: "prospect")
        self.queue(96, status="Backlog")
        self.queue(51, labels=("goober", "human-led"))
        self.queue(104)
        self.assertEqual(self.tick(), "started #104")
        # no prospect Ready card: falls back to the other ownership kind, in board order
        self.assertEqual(self.b.state["active"]["owner_label"], "goober")

    def test_rng_choice_takes_first_prospect_in_board_order(self):
        self.b.rng = types.SimpleNamespace(choice=lambda seq: "prospect")
        self.queue(51)                                  # a goober card sits above the prospects
        self.queue(104, labels=("prospect",))
        self.queue(96, labels=("prospect",))
        self.assertEqual(self.tick(), "started #104")   # first prospect in board order, not lowest number
        self.assertEqual(self.b.state["active"]["owner_label"], "prospect")

    def test_ready_prospect_above_goober_is_taken_first(self):
        self.b.rng = types.SimpleNamespace(choice=lambda seq: "prospect")
        self.queue(96, labels=("prospect",))
        self.queue(51)
        self.assertEqual(self.tick(), "started #96")

    def test_in_review_pickup_follows_board_order(self):
        self.queue(96, status="In review")
        self.queue(51, status="In review")
        self.assertEqual(self.tick(), "started #96")
        self.assertEqual(self.b.state["active"]["kind"], "review")

    def test_ready_prospect_gets_research_guidance(self):
        self.queue(7, labels=("prospect",))
        self.assertEqual(self.tick(), "started #7")
        _, goal, extra = self.swarm.submitted[0]
        self.assertIn("Research this provider prospect", goal)
        self.assertIn("primary sources", goal)
        self.assertIn("Never run live provider probes", goal)
        self.assertNotIn("Land it with", goal)
        self.assertNotIn("@GIT:COMMIT:Fixes", goal)
        self.assertEqual(self.b.state["active"]["owner_label"], "prospect")
        self.assertEqual(self.board.moves, [(7, "In progress")])

    def test_finished_prospect_moves_to_in_review_not_blocked(self):
        self.queue(10, labels=("prospect",))
        self.assertEqual(self.tick(), "started #10")
        self.swarm.tasks["task-1"].update(status="DONE", result="Vetted: the primary sources agree.")
        self.assertEqual(self.tick(), "closed #10 as goober:done")
        self.assertEqual(self.board.moves, [(10, "In progress"), (10, "In review")])
        self.assertEqual(self.board.items[10].status, "In review")

    def test_failed_project_task_is_moved_to_blocked(self):
        self.queue(8)
        self.assertEqual(self.tick(), "started #8")
        self.swarm.tasks["task-1"].update(status="FAILED", result="Could not complete.")
        self.assertEqual(self.tick(), "closed #8 as goober:blocked")
        self.assertEqual(self.board.moves, [(8, "In progress"), (8, "Blocked")])
        self.assertEqual(self.board.items[8].status, "Blocked")

    def test_time_limit_gates_branch_work_and_moves_issue_to_in_review(self):
        self.queue(12)
        self.assertEqual(self.tick(), "started #12")
        now = time.time()
        self.b.state["active"]["started"] = now - 121 * 60
        self.swarm.tasks["task-1"].update(opened_at=now - 121 * 60, branch="goober/task-1")
        self.swarm.changed_files = ["README.md"]
        self.swarm.git_result = "[GIT OK] pushed goober/task-1 and opened/updated https://github.com/goober-swarm/goober-swarm/pull/42."
        self.assertEqual(self.tick(), "closed #12 as goober:done")
        self.assertEqual(self.board.items[12].status, "In review")
        self.assertEqual(len(self.swarm.git_calls), 1)
        self.assertIn("Fixes #12", self.swarm.git_calls[0][1])
        comment = self.gh.posted("/comments")[-1][2]["body"]
        self.assertIn("unreviewed", comment)
        self.assertIn("pull/42", comment)

    def test_in_review_issue_is_reviewed_once_and_returned_to_in_review(self):
        self.queue(9, status="In review", labels=("prospect",))
        self.assertEqual(self.tick(), "started #9")
        _, goal, extra = self.swarm.submitted[0]
        self.assertEqual(extra["source"], "review #9")
        self.assertIn("check the evidence, primary-source URLs", goal)
        self.assertIn("Do not edit, commit, or push anything", goal)
        self.assertEqual(self.board.moves, [(9, "In progress")])
        self.swarm.tasks["task-1"].update(status="DONE", result="Evidence is supported.")
        self.assertEqual(self.tick(), "closed #9 as goober:done")
        self.assertEqual(self.board.moves, [(9, "In progress"), (9, "In review")])
        self.assertIn(9, self.b.state["reviewed"])
        self.assertEqual(self.tick(), "nothing ready")
        self.assertEqual(len(self.swarm.submitted), 1)


class ConfigurableBridge(unittest.TestCase):
    """#238: the bridge works on anyone's repository, board, labels and columns, not just goober-swarm's."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.gh, self.swarm = FakeGH(), FakeSwarm()
        self.b = IB.IssueBridge(self.swarm, self.gh, config_dir=self.dir / "cfg", ledger_dir=self.dir / "ledger",
                                repo="alice/app")

    def configure(self, **changes):
        self.b.update_config({"project_owner": "alice", "project_number": 7, "target_repos": ["alice/app"],
                              "owner_labels": ["agent", "research"], "skip_label": "needs-human",
                              "status_columns": {"ready": "Todo", "in_progress": "Doing", "in_review": "Review",
                                                 "blocked": "Stuck", "done": "Shipped"}, **changes})
        self.board = FakeBoard()
        self.board.multi_repo = True
        self.b.board = self.board
        self.b.update_config({"enabled": True}, preflight=[{"name": "test", "ok": True, "detail": "ok"}])

    def card(self, n, status="Todo", labels=("agent",), state="OPEN"):
        self.board.items[("alice/app", n)] = types.SimpleNamespace(
            issue=n, state=state, labels=tuple(labels), status=status, repo="alice/app")
        self.gh.issues.append(issue(n, labels=labels))

    def tick(self):
        return asyncio.run(self.b.tick())

    def test_custom_labels_columns_and_repository_drive_pickup_and_moves(self):
        self.configure()
        self.card(6, status="Ready")        # the old default column is not special any more
        self.assertEqual(self.tick(), "nothing ready")
        self.card(5)
        self.assertEqual(self.tick(), "started #5")
        self.assertEqual(self.board.moves, [("alice/app", 5, "Doing")])
        self.assertEqual(self.b.state["active"]["owner_label"], "agent")
        self.assertEqual(self.swarm.submitted[-1][2]["repo"], "alice/app")
        SD.record_push({"time": time.time(), "head": "a" * 40, "commits": ["a" * 40], "task": "task-1",
                        "branch": "agent/task-1", "pr": "https://github.com/alice/app/pull/9"},
                       self.dir / "ledger")
        self.swarm.tasks["task-1"].update(status="DONE", result="Implemented it.")
        self.assertEqual(self.tick(), "closed #5 as goober:done")
        self.assertEqual(self.board.moves, [("alice/app", 5, "Doing"), ("alice/app", 5, "Review")])
        self.assertEqual(self.board.items[("alice/app", 5)].status, "Review")

    def test_a_failed_task_moves_to_the_configured_blocked_column(self):
        self.configure()
        self.card(8)
        self.assertEqual(self.tick(), "started #8")
        self.swarm.tasks["task-1"].update(status="FAILED", result="Could not.")
        self.assertEqual(self.tick(), "closed #8 as goober:blocked")
        self.assertEqual(self.board.moves[-1], ("alice/app", 8, "Stuck"))

    def test_the_configured_skip_label_is_never_taken(self):
        self.configure()
        self.card(6, labels=("agent", "needs-human"))
        self.card(7)
        self.assertEqual(self.tick(), "started #7")
        self.assertEqual(self.b.state["active"]["issue"], 7)

    def test_the_second_owner_label_is_research_only(self):
        self.configure()
        self.b.rng = types.SimpleNamespace(choice=lambda seq: "research")
        self.card(9, labels=("research",))
        self.assertEqual(self.tick(), "started #9")
        self.assertEqual(self.b.state["active"]["owner_label"], "research")
        self.assertIn("Research this provider prospect", self.swarm.submitted[-1][1])
        self.assertNotIn("Land it with", self.swarm.submitted[-1][1])

    def test_review_pickup_uses_the_configured_in_review_column(self):
        self.configure()
        self.card(9, status="Review", labels=("research",))
        self.assertEqual(self.tick(), "started #9")
        self.assertEqual(self.b.state["active"]["kind"], "review")
        self.assertEqual(self.board.moves, [("alice/app", 9, "Doing")])

    def test_legacy_label_mode_uses_the_configured_status_labels(self):
        self.b.update_config({"project_number": 0, "target_repos": ["alice/app"],
                              "legacy_status_labels": {"ready": "agent:todo", "in_progress": "agent:doing",
                                                       "done": "agent:shipped", "blocked": "agent:stuck"}})
        self.b.update_config({"enabled": True}, preflight=[{"name": "test", "ok": True, "detail": "ok"}])
        self.gh.issues.append(issue(5, labels=("agent:todo",)))
        self.gh.events[5] = [{"event": "labeled", "label": {"name": "agent:todo"}, "actor": {"login": "maint"}}]
        self.gh.perms["maint"] = "write"
        self.assertEqual(self.tick(), "started #5")
        self.assertTrue(any("agent%3Atodo" in c[1] for c in self.gh.posted("/labels")))
        self.assertTrue(any(c[2] == {"labels": ["agent:doing"]} for c in self.gh.posted("/labels")))
        self.swarm.tasks["task-1"].update(status="FAILED", result="Could not.")
        self.assertEqual(self.tick(), "closed #5 as agent:stuck")
        self.assertTrue(any(c[2] == {"labels": ["agent:stuck"]} for c in self.gh.posted("/labels")))

    def test_new_settings_are_validated_strictly(self):
        for bad in ({"owner_labels": ["agent"]}, {"owner_labels": ["agent", "agent"]},
                    {"owner_labels": "agent"}, {"owner_labels": ["agent", ""]},
                    {"skip_label": ""}, {"skip_label": 3},
                    {"status_columns": {"ready": "Todo"}},
                    {"status_columns": {"ready": "Todo", "in_progress": "Doing", "in_review": "Review",
                                        "blocked": "Stuck", "done": ""}},
                    {"status_columns": {"ready": "Todo", "in_progress": "Doing", "in_review": "Review",
                                        "blocked": "Stuck", "done": "Done", "extra": "X"}},
                    {"legacy_status_labels": {"ready": "x", "in_progress": "y", "done": "z"}},
                    {"legacy_status_labels": {"ready": "same", "in_progress": "same", "done": "z",
                                              "blocked": "w"}}):
            with self.assertRaises(ValueError, msg=bad):
                self.b.update_config(bad)

    def test_settings_persist_and_the_board_gets_the_repo_allowlist(self):
        self.b.update_config({"project_owner": "alice", "project_number": 7,
                              "target_repos": ["alice/app", "bob/tools"],
                              "owner_labels": ["agent", "research"], "skip_label": "needs-human",
                              "status_columns": {"ready": "Todo", "in_progress": "Doing", "in_review": "Review",
                                                 "blocked": "Stuck", "done": "Shipped"}})
        self.assertEqual(self.b.board.repos, {"alice/app", "bob/tools"})
        self.assertEqual((self.b.board.owner, self.b.board.number), ("alice", 7))
        again = IB.IssueBridge(self.swarm, self.gh, config_dir=self.dir / "cfg", ledger_dir=self.dir / "ledger",
                               repo="alice/app")
        self.assertEqual(again.config["owner_labels"], ["agent", "research"])
        self.assertEqual(again.config["skip_label"], "needs-human")
        self.assertEqual(again.config["status_columns"]["ready"], "Todo")


class FreeOnly(unittest.TestCase):
    def test_free_only_tasks_exclude_paid_goobers(self):
        cfg = lambda lp: types.SimpleNamespace(config=types.SimpleNamespace(logs_prompts=lp))
        fake = types.SimpleNamespace(agents=types.SimpleNamespace(agents={"FREE": cfg(False), "PAID": cfg(False),
                                                                          "LOGGER": cfg(True)}),
                                     _paid=lambda n: n == "PAID")
        nf = lambda t: P.SwarmOrchestrator._not_for(fake, t)
        self.assertEqual(nf({"free_only": True}), ("PAID",))
        self.assertEqual(nf({"kind": "help"}), ("LOGGER",))
        self.assertEqual(set(nf({"kind": "help", "free_only": True})), {"LOGGER", "PAID"})
        self.assertEqual(nf({}), ())
        self.assertEqual(nf(None), ())


def git(cwd, *args):
    p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, capture_output=True,
                       text=True)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


class Revert(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        w = self.work = self.root / "w"
        git(self.root, "init", "-q", "-b", "main", str(w))
        (w / "a.txt").write_text("a"); git(w, "add", "."); git(w, "commit", "-q", "-m", "base")
        (w / "bad.txt").write_text("bad"); git(w, "add", "."); git(w, "commit", "-q", "-m", "bad")
        self.bad = git(w, "rev-parse", "HEAD")
        git(self.root, "clone", "-q", "--bare", str(w), "origin.git")
        self.remote = str(self.root / "origin.git")
        self.ok = lambda repo, sha: SD.GateResult(True, "passed")

    def files_on_main(self):
        return git(self.root / "origin.git", "ls-tree", "--name-only", "main").split()

    def test_reverts_with_a_new_commit(self):
        before = git(self.root / "origin.git", "rev-parse", "main")
        res = SD.revert_on_main([self.bad], "CI failed", remote=self.remote, gate=self.ok)
        self.assertIn("[REVERT OK]", res)
        self.assertEqual(self.files_on_main(), ["a.txt"])
        self.assertEqual(git(self.root / "origin.git", "rev-parse", "main~1"), before)   # history kept, not rewritten

    def test_gate_failure_pushes_nothing(self):
        before = git(self.root / "origin.git", "rev-parse", "main")
        res = SD.revert_on_main([self.bad], "x", remote=self.remote,
                                gate=lambda r, s: SD.GateResult(False, "tests", "FAILED"))
        self.assertIn("failed the gate", res)
        self.assertEqual(git(self.root / "origin.git", "rev-parse", "main"), before)

    def test_conflicting_revert_is_refused(self):
        (self.work / "bad.txt").write_text("changed later"); git(self.work, "commit", "-qam", "later")
        git(self.work, "push", "-q", self.remote, "main")
        before = git(self.root / "origin.git", "rev-parse", "main")
        res = SD.revert_on_main([self.bad], "x", remote=self.remote, gate=self.ok)
        self.assertIn("did not apply cleanly", res)
        self.assertEqual(git(self.root / "origin.git", "rev-parse", "main"), before)

    def test_rejects_non_shas(self):
        self.assertIn("no valid commits", SD.revert_on_main(["--hard"], "x", remote=self.remote, gate=self.ok))





class LongIssueBodies(unittest.TestCase):
    """#394: long issue bodies are cut with a note that names @GIT:ISSUE and keep acceptance criteria."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.gh, self.swarm = FakeGH(), FakeSwarm()
        self.b = IB.IssueBridge(self.swarm, self.gh, config_dir=self.dir / "cfg",
                                ledger_dir=self.dir / "ledger", repo=REPO)
        self.b.update_config({"project_number": 0})

    def prompts(self, body, number=42):
        """The work, research, and review prompts built for one issue body."""
        data = {"number": number, "title": "Long issue", "body": body}
        work = self.b._goal(data, owner_label="goober", repo=REPO)
        research = self.b._goal(data, owner_label="prospect", repo=REPO)
        self.swarm.submitted.clear()
        self.b.state["active"] = None
        asyncio.run(self.b._start(data, kind="review", owner_label="goober", repo=REPO))
        return {"work": work, "research": research, "review": self.swarm.submitted[-1][1]}

    def test_short_body_is_unchanged_in_every_prompt(self):
        body = "Do the thing.\n\n## Acceptance criteria\n\n- [ ] It works\n"
        for kind, prompt in self.prompts(body).items():
            self.assertIn(body, prompt, kind)
            self.assertNotIn("was cut", prompt, kind)
            self.assertNotIn("@GIT:ISSUE:", prompt, kind)

    def test_long_body_is_cut_and_says_how_to_read_the_rest_in_every_prompt(self):
        body = "Background detail. " * 400
        self.assertGreater(len(body), 6000)
        for kind, prompt in self.prompts(body, number=392).items():
            self.assertIn("was cut after 6000 characters", prompt, kind)
            self.assertIn("@GIT:ISSUE:392", prompt, kind)

    def test_acceptance_criteria_after_the_limit_survives_in_every_prompt(self):
        body = ("Background detail.\n" * 400 + "\n## Acceptance criteria\n\n"
                "- [ ] Keep the goal intact\n- [ ] Keep the tests\n")
        self.assertGreater(body.index("## Acceptance criteria"), 6000)
        for kind, prompt in self.prompts(body).items():
            self.assertIn("## Acceptance criteria", prompt, kind)
            self.assertIn("- [ ] Keep the goal intact", prompt, kind)
            self.assertIn("- [ ] Keep the tests", prompt, kind)

    def test_done_when_section_after_the_limit_survives_in_every_prompt(self):
        body = ("Background detail.\n" * 400 + "\n### Done when\n\n"
                "- [ ] Live probes are never run\n- [ ] Sources are cited\n")
        self.assertGreater(body.index("### Done when"), 6000)
        for kind, prompt in self.prompts(body).items():
            self.assertIn("### Done when", prompt, kind)
            self.assertIn("- [ ] Live probes are never run", prompt, kind)
            self.assertIn("- [ ] Sources are cited", prompt, kind)

    def test_acceptance_section_straddling_the_limit_is_kept_whole_and_once(self):
        body = ("x" * 5950 + "\n\n## Acceptance criteria\n\n- [ ] First\n- [ ] After the limit\n")
        self.assertLess(body.index("## Acceptance criteria"), 6000)
        for kind, prompt in self.prompts(body).items():
            self.assertEqual(prompt.count("## Acceptance criteria"), 1, kind)
            self.assertIn("- [ ] After the limit", prompt, kind)


if __name__ == "__main__":
    unittest.main()
