import json, sqlite3, time
from pathlib import Path
from typing import Dict, List

META_KEYS = ("kind", "view", "participants", "files", "reviewed", "pending_done", "asking", "lead_reads", "failed",
             "restart_resume", "errors", "lead_was_busy", "worktree", "pushed", "pr", "ship_held",
             "stalled_at", "stall_resumes", "branch",
             # the time budget (#117, #155, #169): without these a restart measured it from created_at again
             "opened_at", "opened_steps", "leads", "paused_at", "budget_paused", "waiting_since", "repo")  # extra task fields kept in the JSON `meta` column

# Columns added after the first release: (table, column, DDL). Applied automatically to existing databases.
MIGRATIONS = [
    ("tasks", "subtasks", "TEXT DEFAULT '[]'"),
    ("tasks", "active", "TEXT DEFAULT ''"),
    ("tasks", "finished_at", "REAL"),
    ("tasks", "meta", "TEXT DEFAULT '{}'"),
    ("messages", "task_id", "TEXT DEFAULT ''"),
]


class SwarmDB:
    def __init__(self, db_path: str = "/home/aiuser/workspace/.goober_swarm.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS agents (
                    name TEXT PRIMARY KEY, talents TEXT, turns_used INTEGER DEFAULT 0,
                    session_summary TEXT DEFAULT '', auth_status TEXT DEFAULT 'UNKNOWN'
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, goal TEXT, lead TEXT, status TEXT,
                    steps INTEGER DEFAULT 0, result TEXT DEFAULT '', created_at REAL
                );
                CREATE TABLE IF NOT EXISTS stats (name TEXT PRIMARY KEY, data TEXT DEFAULT '{}');
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, sender TEXT, target TEXT, kind TEXT, body TEXT
                );
                CREATE TABLE IF NOT EXISTS usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, provider TEXT, model TEXT,
                    verdict TEXT, tokens INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS proposals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TIMESTAMP, action TEXT,
                    task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
                    target TEXT DEFAULT '', reason TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_proposals_task_id ON proposals(task_id);
            """)
            for table, col, ddl in MIGRATIONS:
                if col not in {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(str(self.db_path), check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    def load_agents(self) -> Dict[str, dict]:
        with self._conn() as c:
            return {r["name"]: dict(r) for r in c.execute("SELECT * FROM agents").fetchall()}

    def save_agent(self, name: str, talents: str, turns: int, summary: str, auth: str):
        with self._conn() as c:
            c.execute("""
                INSERT INTO agents (name, talents, turns_used, session_summary, auth_status) VALUES (?,?,?,?,?)
                ON CONFLICT(name) DO UPDATE SET talents=excluded.talents, turns_used=excluded.turns_used,
                session_summary=excluded.session_summary, auth_status=excluded.auth_status
            """, (name, talents, turns, summary, auth))

    def load_tasks(self) -> Dict[str, dict]:
        with self._conn() as c:
            out = {}
            for r in c.execute("SELECT * FROM tasks ORDER BY created_at ASC").fetchall():
                t = dict(r)
                try: t["subtasks"] = json.loads(t.get("subtasks") or "[]")
                except ValueError: t["subtasks"] = []
                t["active"] = [x for x in (t.get("active") or "").split(",") if x]
                try: meta = json.loads(t.pop("meta", None) or "{}")
                except ValueError: meta = {}
                t.update({k: meta[k] for k in META_KEYS if k in meta})
                t.setdefault("kind", "work")
                out[t["id"]] = t
            return out

    def save_task(self, t: dict):
        with self._conn() as c:
            c.execute("""
                INSERT INTO tasks (id, goal, lead, status, steps, result, created_at, subtasks, active, finished_at, meta)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET lead=excluded.lead, status=excluded.status, steps=excluded.steps,
                result=excluded.result, subtasks=excluded.subtasks, active=excluded.active,
                finished_at=excluded.finished_at, meta=excluded.meta
            """, (t["id"], t["goal"], t["lead"], t["status"], t["steps"], t["result"], t.get("created_at", time.time()),
                  json.dumps(t.get("subtasks", [])), ",".join(t.get("active") or []), t.get("finished_at"),
                  json.dumps({k: t[k] for k in META_KEYS if k in t})))

    def append_message(self, ts: float, sender: str, target: str, kind: str, body: str, task_id: str = ""):
        with self._conn() as c:
            c.execute("INSERT INTO messages (ts, sender, target, kind, body, task_id) VALUES (?,?,?,?,?,?)",
                      (ts, sender, target, kind, body, task_id))

    def load_messages(self, limit: int = 300) -> List[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT ts, sender, target, kind, body, task_id FROM messages ORDER BY id DESC LIMIT ?",
                             (limit,)).fetchall()
            return [dict(r) for r in reversed(rows)]

    def load_task_messages(self, tid: str, since: float = 0, kinds: tuple = (), limit: int = 2000) -> List[dict]:
        """A task's own history (newest `limit`, oldest first), optionally only messages after `since`."""
        q, args = "SELECT ts, sender, target, kind, body, task_id FROM messages WHERE task_id=? AND ts>?", [tid, since]
        if kinds:
            q += f" AND kind IN ({','.join('?' * len(kinds))})"; args += list(kinds)
        with self._conn() as c:
            rows = c.execute(q + " ORDER BY id DESC LIMIT ?", args + [limit]).fetchall()
            return [dict(r) for r in reversed(rows)]

    def delete_task(self, tid: str):
        with self._conn() as c:
            c.execute("DELETE FROM tasks WHERE id=?", (tid,))
            c.execute("DELETE FROM messages WHERE task_id=?", (tid,))

    def record_usage(self, provider: str, model: str, verdict: str, tokens: int = 0):
        """One finished turn's provider/model ledger row: the quota-aware scheduler's raw data (issue 6)."""
        with self._conn() as c:
            c.execute("INSERT INTO usage (ts, provider, model, verdict, tokens) VALUES (?,?,?,?,?)",
                      (time.time(), provider or "", model or "", verdict, max(0, int(tokens or 0))))

    def save_proposal(self, action: str, task_id: str = None, target: str = "", reason: str = "",
                      ts: float = None, task: str = None) -> int:
        """Record one advisory conductor proposal (#183). Nothing applies it. `task` aliases `task_id`."""
        tid = task_id if task_id is not None else task
        with self._conn() as c:
            cur = c.execute("INSERT INTO proposals (ts, action, task_id, target, reason) VALUES (?,?,?,?,?)",
                            (time.time() if ts is None else ts, action or "", tid, target or "", reason or ""))
            return cur.lastrowid

    # `append_proposal`/`record_proposal` aliases: the other append/record_* names in this class
    def append_proposal(self, *args, **kwargs) -> int:
        return self.save_proposal(*args, **kwargs)

    def record_proposal(self, *args, **kwargs) -> int:
        return self.save_proposal(*args, **kwargs)

    def load_proposals(self, task_id: str = None, limit: int = 300) -> List[dict]:
        """Proposals, oldest first (newest `limit`); all tasks when `task_id` is None."""
        q, args = "SELECT id, ts, action, task_id, target, reason FROM proposals", []
        if task_id is not None:
            q += " WHERE task_id=?"; args.append(task_id)
        with self._conn() as c:
            rows = c.execute(q + " ORDER BY id DESC LIMIT ?", args + [int(limit)]).fetchall()
            return [dict(r) for r in reversed(rows)]

    def load_task_proposals(self, tid: str, limit: int = 2000) -> List[dict]:
        return self.load_proposals(task_id=tid, limit=limit)

    # The pull for proposals (there is no generic SwarmDB.pull): all proposals, newest `limit`, oldest first
    def pull_proposals(self, limit: int = 300) -> List[dict]:
        return self.load_proposals(limit=limit)

    def usage_summary(self, hours: float = 24.0) -> Dict[str, dict]:
        """Per-provider rollup over a window: turns, outcomes and tokens. Quotas live per provider."""
        since = time.time() - hours * 3600
        with self._conn() as c:
            rows = c.execute("""SELECT provider, model, verdict, COUNT(*) AS turns, SUM(tokens) AS tokens
                                FROM usage WHERE ts > ? GROUP BY provider, model, verdict""", (since,)).fetchall()
        out: Dict[str, dict] = {}
        for r in rows:
            d = out.setdefault(r["provider"] or "?", {"models": {}, "turns": 0, "tokens": 0, "errors": 0})
            m = d["models"].setdefault(r["model"] or "?", {"turns": 0, "tokens": 0, "verdicts": {}})
            m["turns"] += r["turns"]; m["tokens"] += r["tokens"] or 0
            m["verdicts"][r["verdict"]] = m["verdicts"].get(r["verdict"], 0) + r["turns"]
            d["turns"] += r["turns"]; d["tokens"] += r["tokens"] or 0
            if r["verdict"] in ("ERROR", "AUTH", "RATE", "TIMEOUT"): d["errors"] += r["turns"]
        return out

    def load_stats(self) -> Dict[str, dict]:
        with self._conn() as c:
            return {r["name"]: json.loads(r["data"] or "{}") for r in c.execute("SELECT * FROM stats").fetchall()}

    def save_stats(self, name: str, data: dict):
        with self._conn() as c:
            c.execute("INSERT INTO stats (name, data) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET data=excluded.data",
                      (name, json.dumps(data)))
