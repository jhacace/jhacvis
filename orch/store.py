"""SQLite task store: tasks, per-step results, event log. Versioned migrations; stdlib only (portable to Postgres later:
all SQL here is plain ANSI)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

DB = Path(__file__).parent.parent / "state" / "orch.db"

MIGRATIONS = [
    """CREATE TABLE tasks(id TEXT PRIMARY KEY, title TEXT, mode TEXT, workflow TEXT, status TEXT, priority INTEGER,
         input TEXT, created REAL, updated REAL, error TEXT, result TEXT);
       CREATE TABLE steps(task_id TEXT, idx INTEGER, name TEXT, agent TEXT, status TEXT, input TEXT, output TEXT,
         started REAL, ended REAL, error TEXT, PRIMARY KEY(task_id, idx));
       CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, ts REAL, level TEXT, agent TEXT, msg TEXT, data TEXT);
       CREATE INDEX events_task ON events(task_id, id);""",
    """CREATE TABLE approvals(task_id TEXT, idx INTEGER, question TEXT, detail TEXT, decision TEXT, asked REAL, decided REAL,
         decided_by TEXT, PRIMARY KEY(task_id, idx));""",
]

TERMINAL = {"succeeded", "failed", "cancelled"}


class Store:
    def __init__(self, path: Path | str = DB):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self._migrate()

    def _migrate(self) -> None:
        v = self.db.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[v:], start=v):
            with self.lock:
                self.db.executescript("BEGIN;" + sql + f"PRAGMA user_version={i + 1};COMMIT;")

    def q(self, sql: str, *a) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, a).fetchall()]

    def x(self, sql: str, *a) -> None:
        with self.lock:
            self.db.execute(sql, a)

    # ---- tasks
    def create(self, title: str, mode: str, workflow: str, inp: dict, priority: int = 5) -> str:
        tid = uuid.uuid4().hex[:10]
        now = time.time()
        self.x("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?,?)", tid, title, mode, workflow, "queued", priority,
               json.dumps(inp), now, now, None, None)
        self.event(tid, "info", "orchestrator", f"task created: {workflow} (priority {priority})")
        return tid

    def get(self, tid: str) -> dict | None:
        r = self.q("SELECT * FROM tasks WHERE id=?", tid)
        return r[0] if r else None

    def set_status(self, tid: str, status: str, error: str | None = None, result: dict | None = None) -> None:
        # a terminal state is final: a late write can never un-cancel a task
        self.x("UPDATE tasks SET status=?, updated=?, error=COALESCE(?, error), result=COALESCE(?, result) "
               "WHERE id=? AND status NOT IN ('succeeded','failed','cancelled')",
               status, time.time(), error, json.dumps(result) if result is not None else None, tid)

    def list(self, status: str | None = None, limit: int = 50) -> list[dict]:
        if status:
            return self.q("SELECT * FROM tasks WHERE status=? ORDER BY updated DESC LIMIT ?", status, limit)
        return self.q("SELECT * FROM tasks ORDER BY updated DESC LIMIT ?", limit)

    def next_queued(self) -> dict | None:
        r = self.q("SELECT * FROM tasks WHERE status='queued' ORDER BY priority ASC, created ASC LIMIT 1")
        return r[0] if r else None

    # ---- steps
    def step_start(self, tid: str, idx: int, name: str, agent: str, inp: dict) -> None:
        self.x("INSERT OR REPLACE INTO steps VALUES(?,?,?,?,?,?,?,?,?,?)", tid, idx, name, agent, "running", json.dumps(inp, default=str),
               None, time.time(), None, None)

    def step_end(self, tid: str, idx: int, status: str, output: dict | None, error: str | None = None) -> None:
        self.x("UPDATE steps SET status=?, output=?, ended=?, error=? WHERE task_id=? AND idx=?", status,
               json.dumps(output, default=str) if output is not None else None, time.time(), error, tid, idx)

    def steps(self, tid: str) -> list[dict]:
        return self.q("SELECT * FROM steps WHERE task_id=? ORDER BY idx", tid)

    # ---- events / approvals
    def event(self, tid: str, level: str, agent: str, msg: str, data: dict | None = None) -> None:
        self.x("INSERT INTO events(task_id, ts, level, agent, msg, data) VALUES(?,?,?,?,?,?)", tid, time.time(), level, agent,
               msg[:500], json.dumps(data, default=str)[:2000] if data else None)

    def events(self, tid: str, limit: int = 200) -> list[dict]:
        return self.q("SELECT * FROM events WHERE task_id=? ORDER BY id DESC LIMIT ?", tid, limit)[::-1]

    def ask_approval(self, tid: str, idx: int, question: str, detail: dict) -> None:
        self.x("INSERT OR REPLACE INTO approvals VALUES(?,?,?,?,?,?,?,?)", tid, idx, question, json.dumps(detail, default=str),
               None, time.time(), None, None)

    def decide(self, tid: str, idx: int, decision: str, by: str) -> bool:
        with self.lock:
            n = self.db.execute("UPDATE approvals SET decision=?, decided=?, decided_by=? WHERE task_id=? AND idx=? AND decision IS NULL",
                                (decision, time.time(), by, tid, idx)).rowcount
        return n == 1

    def approval(self, tid: str, idx: int) -> dict | None:
        r = self.q("SELECT * FROM approvals WHERE task_id=? AND idx=?", tid, idx)
        return r[0] if r else None

    def pending_approvals(self) -> list[dict]:
        return self.q("SELECT a.*, t.title FROM approvals a JOIN tasks t ON t.id=a.task_id "
                      "WHERE a.decision IS NULL AND t.status='awaiting_approval'")
