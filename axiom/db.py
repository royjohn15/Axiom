"""SQLite storage for Axiom. All data lives locally under XDG data dir."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, date
from pathlib import Path

PRIORITIES = {0: "none", 1: "low", 2: "med", 3: "high"}
STATUSES = ("todo", "doing", "done", "cancelled")
OPEN_STATUSES = ("todo", "doing")


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
    d = Path(os.environ.get("AXIOM_HOME", Path(base) / "axiom"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "axiom.db"


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    notes       TEXT NOT NULL DEFAULT '',
    project     TEXT NOT NULL DEFAULT '',
    priority    INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'todo',
    due_at      TEXT,
    remind_at   TEXT,
    recur       TEXT NOT NULL DEFAULT '',
    meeting_id  INTEGER REFERENCES meetings(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(due_at);

CREATE TABLE IF NOT EXISTS tags (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS task_tags (
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id)  ON DELETE CASCADE,
    PRIMARY KEY (task_id, tag_id)
);

CREATE TABLE IF NOT EXISTS meetings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    meeting_date TEXT NOT NULL,
    attendees    TEXT NOT NULL DEFAULT '',
    body         TEXT NOT NULL DEFAULT '',
    project      TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_meetings_date ON meetings(meeting_date);

CREATE TABLE IF NOT EXISTS mindmaps (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mind_nodes (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    map_id    INTEGER NOT NULL REFERENCES mindmaps(id) ON DELETE CASCADE,
    parent_id INTEGER REFERENCES mind_nodes(id) ON DELETE CASCADE,
    text      TEXT NOT NULL,
    note      TEXT NOT NULL DEFAULT '',
    pos       INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nodes_map ON mind_nodes(map_id, parent_id, pos);

-- one row per reminder actually delivered, so the daemon never double-fires
CREATE TABLE IF NOT EXISTS reminder_log (
    task_id   INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    remind_at TEXT NOT NULL,
    fired_at  TEXT NOT NULL,
    PRIMARY KEY (task_id, remind_at)
);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(db_path(), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init() -> None:
    con = connect()
    with con:
        con.executescript(SCHEMA)
    con.close()


def now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


def parse_when(s: str | None) -> datetime | None:
    """Accept a forgiving set of date/time spellings, including relative ones."""
    if not s:
        return None
    s = s.strip().lower()
    today = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    if s in ("today",):
        return today
    if s in ("tomorrow", "tmrw"):
        return today + timedelta(days=1)
    if s in ("yesterday",):
        return today - timedelta(days=1)
    if s.startswith("+") and s[1:].rstrip("dwhm").isdigit():
        n = int(s[1:].rstrip("dwhm"))
        unit = s[-1]
        delta = {"d": timedelta(days=n), "w": timedelta(weeks=n),
                 "h": timedelta(hours=n), "m": timedelta(minutes=n)}.get(unit, timedelta(days=n))
        base = datetime.now().replace(second=0, microsecond=0) if unit in "hm" else today
        return base + delta
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    if s in days:
        ahead = (days.index(s) - today.weekday()) % 7 or 7
        return today + timedelta(days=ahead)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d",
                "%d-%m-%Y %H:%M", "%d-%m-%Y", "%d/%m/%Y %H:%M", "%d/%m/%Y",
                "%d %b %Y", "%d %B %Y", "%H:%M"):
        try:
            dt = datetime.strptime(s, fmt)
            if fmt == "%H:%M":
                dt = datetime.now().replace(hour=dt.hour, minute=dt.minute,
                                            second=0, microsecond=0)
            return dt
        except ValueError:
            continue
    raise ValueError(f"could not understand date/time: {s!r}")


def fmt_when(s: str | None) -> str:
    """Human-friendly rendering of a stored timestamp."""
    if not s:
        return ""
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return s
    d = dt.date()
    today = date.today()
    diff = (d - today).days
    time_part = "" if (dt.hour == 0 and dt.minute == 0) else dt.strftime(" %H:%M")
    if diff == 0:
        return f"today{time_part}"
    if diff == 1:
        return f"tomorrow{time_part}"
    if diff == -1:
        return f"yesterday{time_part}"
    if -7 < diff < 7:
        return f"{dt.strftime('%a')}{time_part}" if diff > 0 else f"{-diff}d ago"
    return dt.strftime("%d %b %Y") + time_part


# ---------------------------------------------------------------- tasks

def add_task(title, notes="", project="", priority=0, due=None, remind=None,
             tags=(), recur="", meeting_id=None) -> int:
    due_at = parse_when(due).isoformat(sep=" ") if due else None
    remind_at = parse_when(remind).isoformat(sep=" ") if remind else None
    # A due date with no explicit reminder still deserves one, at the due moment.
    if due_at and not remind_at:
        remind_at = due_at
    con = connect()
    with con:
        cur = con.execute(
            """INSERT INTO tasks (title, notes, project, priority, status, due_at,
                                  remind_at, recur, meeting_id, created_at, updated_at)
               VALUES (?,?,?,?,'todo',?,?,?,?,?,?)""",
            (title, notes, project, priority, due_at, remind_at, recur,
             meeting_id, now(), now()))
        tid = cur.lastrowid
        _set_tags(con, tid, tags)
    con.close()
    return tid


def _set_tags(con, task_id, tags):
    con.execute("DELETE FROM task_tags WHERE task_id=?", (task_id,))
    for t in tags:
        t = t.strip().lstrip("#").lower()
        if not t:
            continue
        con.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (t,))
        row = con.execute("SELECT id FROM tags WHERE name=?", (t,)).fetchone()
        con.execute("INSERT OR IGNORE INTO task_tags (task_id, tag_id) VALUES (?,?)",
                    (task_id, row["id"]))


def update_task(task_id: int, **fields) -> None:
    tags = fields.pop("tags", None)
    for key in ("due", "remind"):
        if key in fields:
            v = fields.pop(key)
            col = "due_at" if key == "due" else "remind_at"
            fields[col] = parse_when(v).isoformat(sep=" ") if v else None
    con = connect()
    with con:
        if fields:
            if fields.get("status") == "done":
                fields.setdefault("completed_at", now())
            if fields.get("status") in ("todo", "doing"):
                fields["completed_at"] = None
            fields["updated_at"] = now()
            sets = ", ".join(f"{k}=?" for k in fields)
            con.execute(f"UPDATE tasks SET {sets} WHERE id=?",
                        (*fields.values(), task_id))
        if tags is not None:
            _set_tags(con, task_id, tags)
    con.close()
    if tags is not None:
        purge_orphan_tags()      # editing tags off a task can orphan them


def complete_task(task_id: int) -> None:
    """Mark done; if the task recurs, spawn the next occurrence."""
    con = connect()
    row = con.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    con.close()
    if row is None:
        return
    update_task(task_id, status="done")
    if row["recur"] and row["due_at"]:
        step = {"daily": timedelta(days=1), "weekly": timedelta(weeks=1),
                "monthly": timedelta(days=30), "weekdays": timedelta(days=1)}.get(row["recur"])
        if step:
            nxt = datetime.fromisoformat(row["due_at"]) + step
            if row["recur"] == "weekdays":
                while nxt.weekday() >= 5:
                    nxt += timedelta(days=1)
            add_task(row["title"], row["notes"], row["project"], row["priority"],
                     due=nxt.strftime("%Y-%m-%d %H:%M"), tags=task_tags(task_id),
                     recur=row["recur"])


def delete_task(task_id: int) -> None:
    con = connect()
    with con:
        con.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    con.close()
    purge_orphan_tags()


def task_tags(task_id: int) -> list[str]:
    con = connect()
    rows = con.execute(
        """SELECT t.name FROM tags t JOIN task_tags tt ON tt.tag_id=t.id
           WHERE tt.task_id=? ORDER BY t.name""", (task_id,)).fetchall()
    con.close()
    return [r["name"] for r in rows]


def get_task(task_id: int):
    con = connect()
    row = con.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    con.close()
    return row


def tasks(status=None, project=None, tag=None, priority=None,
          due_from=None, due_to=None, created_from=None, created_to=None,
          search=None, order="due") -> list[sqlite3.Row]:
    """The single query every surface (TUI, brief, report) funnels through."""
    sql = ["SELECT DISTINCT t.* FROM tasks t"]
    args: list = []
    if tag:
        sql.append("JOIN task_tags tt ON tt.task_id=t.id "
                   "JOIN tags g ON g.id=tt.tag_id AND g.name=?")
        args.append(tag.lstrip("#").lower())
    where, wargs = [], []
    if status:
        ss = [status] if isinstance(status, str) else list(status)
        where.append(f"t.status IN ({','.join('?' * len(ss))})")
        wargs += ss
    if project:
        where.append("t.project=?")
        wargs.append(project)
    if priority is not None:
        where.append("t.priority>=?")
        wargs.append(int(priority))
    if due_from:
        where.append("t.due_at>=?")
        wargs.append(str(due_from))
    if due_to:
        where.append("t.due_at<=?")
        wargs.append(str(due_to))
    if created_from:
        where.append("t.created_at>=?")
        wargs.append(str(created_from))
    if created_to:
        where.append("t.created_at<=?")
        wargs.append(str(created_to))
    if search:
        where.append("(t.title LIKE ? OR t.notes LIKE ? OR t.project LIKE ?)")
        wargs += [f"%{search}%"] * 3
    if where:
        sql.append("WHERE " + " AND ".join(where))
    orders = {
        # NULL due dates sort last, then by urgency, then by priority
        "due": "ORDER BY t.due_at IS NULL, t.due_at ASC, t.priority DESC, t.id DESC",
        "priority": "ORDER BY t.priority DESC, t.due_at IS NULL, t.due_at ASC",
        "created": "ORDER BY t.created_at DESC",
    }
    sql.append(orders.get(order, orders["due"]))
    con = connect()
    rows = con.execute(" ".join(sql), (*args, *wargs)).fetchall()
    con.close()
    return rows


def projects() -> list[str]:
    """Projects that something actually lives in.

    Projects aren't stored in their own table — they're whatever tasks and
    meeting notes currently say — so they appear and disappear on their own.
    Meetings have to be part of the union or a project used only by a note
    would never show up in the filters.
    """
    con = connect()
    rows = con.execute(
        """SELECT project FROM tasks    WHERE project<>''
           UNION
           SELECT project FROM meetings WHERE project<>''
           ORDER BY project""").fetchall()
    con.close()
    return [r["project"] for r in rows]


def purge_orphan_tags() -> int:
    """Drop tags no task points at any more.

    Deleting a task cascades its task_tags rows but leaves the tags row behind,
    so without this the filter dropdown accumulates names of tags nothing uses.
    """
    con = connect()
    with con:
        cur = con.execute(
            "DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM task_tags)")
        n = cur.rowcount
    con.close()
    return n


def all_tags() -> list[str]:
    """Only tags attached to at least one task."""
    con = connect()
    rows = con.execute(
        """SELECT DISTINCT t.name FROM tags t
           JOIN task_tags tt ON tt.tag_id = t.id
           ORDER BY t.name""").fetchall()
    con.close()
    return [r["name"] for r in rows]


# ------------------------------------------------------------- meetings

def add_meeting(title, meeting_date=None, attendees="", body="", project="") -> int:
    md = (parse_when(meeting_date) if meeting_date else datetime.now())
    con = connect()
    with con:
        cur = con.execute(
            """INSERT INTO meetings (title, meeting_date, attendees, body, project,
                                     created_at, updated_at) VALUES (?,?,?,?,?,?,?)""",
            (title, md.isoformat(sep=" "), attendees, body, project, now(), now()))
        mid = cur.lastrowid
    con.close()
    return mid


def update_meeting(meeting_id: int, **fields) -> None:
    if "meeting_date" in fields and fields["meeting_date"]:
        fields["meeting_date"] = parse_when(fields["meeting_date"]).isoformat(sep=" ")
    fields["updated_at"] = now()
    con = connect()
    with con:
        sets = ", ".join(f"{k}=?" for k in fields)
        con.execute(f"UPDATE meetings SET {sets} WHERE id=?",
                    (*fields.values(), meeting_id))
    con.close()


def delete_meeting(meeting_id: int) -> None:
    con = connect()
    with con:
        con.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))
    con.close()


def meetings(date_from=None, date_to=None, project=None, search=None):
    where, args = [], []
    if date_from:
        where.append("meeting_date>=?")
        args.append(str(date_from))
    if date_to:
        where.append("meeting_date<=?")
        args.append(str(date_to))
    if project:
        where.append("project=?")
        args.append(project)
    if search:
        where.append("(title LIKE ? OR body LIKE ? OR attendees LIKE ?)")
        args += [f"%{search}%"] * 3
    sql = "SELECT * FROM meetings"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY meeting_date DESC"
    con = connect()
    rows = con.execute(sql, args).fetchall()
    con.close()
    return rows


def get_meeting(meeting_id: int):
    con = connect()
    row = con.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
    con.close()
    return row


def meeting_actions(meeting_id: int):
    con = connect()
    rows = con.execute(
        "SELECT * FROM tasks WHERE meeting_id=? ORDER BY id", (meeting_id,)).fetchall()
    con.close()
    return rows


# ------------------------------------------------------------- mindmaps

def add_map(title: str) -> int:
    con = connect()
    with con:
        cur = con.execute(
            "INSERT INTO mindmaps (title, created_at, updated_at) VALUES (?,?,?)",
            (title, now(), now()))
        mid = cur.lastrowid
        con.execute(
            "INSERT INTO mind_nodes (map_id, parent_id, text, pos, created_at) "
            "VALUES (?,NULL,?,0,?)", (mid, title, now()))
    con.close()
    return mid


def root_node_id(map_id: int) -> int | None:
    con = connect()
    row = con.execute("SELECT id FROM mind_nodes WHERE map_id=? AND parent_id IS NULL "
                      "ORDER BY id LIMIT 1", (map_id,)).fetchone()
    con.close()
    return row["id"] if row else None


def add_node(map_id: int, parent_id: int | None, text: str, note: str = "") -> int:
    # A map has exactly one NULL-parent row (its root). "No parent" from a caller
    # means "top level of this map", i.e. a child of that root.
    if parent_id is None:
        parent_id = root_node_id(map_id)
    con = connect()
    with con:
        row = con.execute(
            "SELECT COALESCE(MAX(pos),-1)+1 AS p FROM mind_nodes "
            "WHERE map_id=? AND parent_id IS ?", (map_id, parent_id)).fetchone()
        cur = con.execute(
            "INSERT INTO mind_nodes (map_id, parent_id, text, note, pos, created_at) "
            "VALUES (?,?,?,?,?,?)", (map_id, parent_id, text, note, row["p"], now()))
        con.execute("UPDATE mindmaps SET updated_at=? WHERE id=?", (now(), map_id))
    con.close()
    return cur.lastrowid


def update_node(node_id: int, **fields) -> None:
    con = connect()
    with con:
        sets = ", ".join(f"{k}=?" for k in fields)
        con.execute(f"UPDATE mind_nodes SET {sets} WHERE id=?",
                    (*fields.values(), node_id))
    con.close()


def delete_node(node_id: int) -> None:
    con = connect()
    with con:
        con.execute("DELETE FROM mind_nodes WHERE id=?", (node_id,))
    con.close()


def delete_map(map_id: int) -> None:
    con = connect()
    with con:
        con.execute("DELETE FROM mindmaps WHERE id=?", (map_id,))
    con.close()


def maps(date_from=None, date_to=None, search=None):
    where, args = [], []
    if date_from:
        where.append("created_at>=?")
        args.append(str(date_from))
    if date_to:
        where.append("created_at<=?")
        args.append(str(date_to))
    if search:
        where.append("title LIKE ?")
        args.append(f"%{search}%")
    sql = "SELECT * FROM mindmaps"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC"
    con = connect()
    rows = con.execute(sql, args).fetchall()
    con.close()
    return rows


def map_nodes(map_id: int):
    con = connect()
    rows = con.execute(
        "SELECT * FROM mind_nodes WHERE map_id=? ORDER BY parent_id IS NOT NULL, parent_id, pos",
        (map_id,)).fetchall()
    con.close()
    return rows


def map_tree(map_id: int):
    """Return (root, children_by_parent) for recursive rendering."""
    rows = map_nodes(map_id)
    kids: dict = {}
    root = None
    for r in rows:
        if r["parent_id"] is None:
            root = r
        else:
            kids.setdefault(r["parent_id"], []).append(r)
    return root, kids


# ------------------------------------------------------------------ kv

def kv_get(key: str, default=None):
    con = connect()
    row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    con.close()
    return row["value"] if row else default


def kv_set(key: str, value: str) -> None:
    con = connect()
    with con:
        con.execute("INSERT INTO kv (key,value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
    con.close()


# ------------------------------------------------------------ summaries

def overview(due_soon_days: int = 3) -> dict:
    """The numbers behind both the daily brief and the TUI home screen."""
    today_end = datetime.now().replace(hour=23, minute=59, second=59).isoformat(sep=" ")
    soon_end = (datetime.now() + timedelta(days=due_soon_days)).replace(
        hour=23, minute=59, second=59).isoformat(sep=" ")
    nowts = now()
    con = connect()
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    open_tasks = q("SELECT * FROM tasks WHERE status IN ('todo','doing') "
                   "ORDER BY due_at IS NULL, due_at, priority DESC")
    overdue = [r for r in open_tasks if r["due_at"] and r["due_at"] < nowts]
    due_today = [r for r in open_tasks
                 if r["due_at"] and nowts <= r["due_at"] <= today_end]
    due_soon = [r for r in open_tasks
                if r["due_at"] and today_end < r["due_at"] <= soon_end]
    no_due = [r for r in open_tasks if not r["due_at"]]
    done_week = q("SELECT COUNT(*) c FROM tasks WHERE status='done' AND completed_at>=?",
                  (datetime.now() - timedelta(days=7)).isoformat(sep=" "))[0]["c"]
    upcoming_meetings = q("SELECT * FROM meetings WHERE meeting_date>=? "
                          "ORDER BY meeting_date LIMIT 5", nowts)
    con.close()
    return {
        "overdue": overdue, "due_today": due_today, "due_soon": due_soon,
        "no_due": no_due, "open_count": len(open_tasks),
        "done_week": done_week, "upcoming_meetings": upcoming_meetings,
        "high_priority": [r for r in open_tasks if r["priority"] >= 3],
    }
