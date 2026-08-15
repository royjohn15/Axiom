"""SQLite storage for Axiom. All data lives locally under XDG data dir."""

from __future__ import annotations

import os
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta, date
from pathlib import Path

PRIORITIES = {0: "none", 1: "low", 2: "med", 3: "high"}
STATUSES = ("todo", "doing", "done", "cancelled")
OPEN_STATUSES = ("todo", "doing")

DAY_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday",
             "saturday", "sunday")
DAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
EVENT_KINDS = ("class", "meeting", "event")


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

-- ------------------------------------------------------------- schedule
-- A repeating thing (a class, a standing meeting) is ONE event with several
-- slots, so "Physiology, Mon 9-10 and Tue 8-9" stays a single row you edit or
-- delete once. A one-off meeting is the same shape with a dated slot.
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'class',
    project    TEXT NOT NULL DEFAULT '',
    location   TEXT NOT NULL DEFAULT '',
    notes      TEXT NOT NULL DEFAULT '',
    starts_on  TEXT,                              -- term start; NULL = always
    ends_on    TEXT,                              -- term end;   NULL = forever
    interval_weeks INTEGER NOT NULL DEFAULT 1,    -- 2 = fortnightly
    remind_min INTEGER NOT NULL DEFAULT 10,       -- -1 = never remind
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_slots (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id   INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    weekday    INTEGER,        -- 0=Mon..6=Sun for a repeating slot
    on_date    TEXT,           -- YYYY-MM-DD for a one-off slot
    start_time TEXT NOT NULL,  -- HH:MM
    end_time   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_slots_event ON event_slots(event_id);

-- a single skipped occurrence: public holiday, cancelled class
CREATE TABLE IF NOT EXISTS event_skips (
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    on_date  TEXT NOT NULL,
    reason   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (event_id, on_date)
);

-- one row per reminder actually delivered, so the daemon never double-fires
CREATE TABLE IF NOT EXISTS reminder_log (
    task_id   INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    remind_at TEXT NOT NULL,
    fired_at  TEXT NOT NULL,
    PRIMARY KEY (task_id, remind_at)
);
CREATE TABLE IF NOT EXISTS event_reminder_log (
    event_id  INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    occurs_at TEXT NOT NULL,
    fired_at  TEXT NOT NULL,
    PRIMARY KEY (event_id, occurs_at)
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

    Projects aren't stored in their own table — they're whatever tasks, meeting
    notes and scheduled events currently say — so they appear and disappear on
    their own. Every table that carries a project has to be in the union, or a
    project used by only one of them would never show up in the filters.
    """
    con = connect()
    rows = con.execute(
        """SELECT project FROM tasks    WHERE project<>''
           UNION
           SELECT project FROM meetings WHERE project<>''
           UNION
           SELECT project FROM events   WHERE project<>''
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


# ------------------------------------------------------------- schedule
#
# Timetables are written, not clicked: "mon 9-10, tue 8-9" is one line and
# survives being typed into a terminal, a dialog, or a script. Everything below
# exists to turn that line into slots and slots back into dated occurrences.

def parse_clock(s: str) -> str:
    """'9' '9am' '9:30' '21:00' '9.30' -> 'HH:MM'."""
    t = str(s).strip().lower().replace(" ", "").replace(".", ":")
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(am|pm)?", t)
    if not m:
        raise ValueError(f"not a time: {s!r} — try 9, 9:30, 14:00 or 2pm")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ValueError(f"not a time: {s!r}")
    return f"{h:02d}:{mi:02d}"


def _mins(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _hhmm(mins: int) -> str:
    mins %= 24 * 60
    return f"{mins // 60:02d}:{mins % 60:02d}"


def parse_span(s: str, default_minutes: int = 60) -> tuple[str, str]:
    """'9-10' -> ('09:00','10:00'). A bare time gets a default length."""
    t = str(s).strip().lower().replace("–", "-").replace("—", "-")
    t = re.sub(r"\bto\b", "-", t)
    if "-" in t:
        a, b = t.split("-", 1)
        start, end = parse_clock(a), parse_clock(b)
        # "9-1" means 09:00-13:00, and "9-10pm" means 21:00-22:00. Written
        # timetables lean on context like this constantly.
        if not re.search(r"(am|pm)", a) and re.search(r"pm", b) \
                and _mins(start) < 12 * 60 and _mins(start) + 12 * 60 < _mins(end):
            start = _hhmm(_mins(start) + 12 * 60)
        if _mins(end) <= _mins(start) and _mins(end) + 12 * 60 < 24 * 60:
            end = _hhmm(_mins(end) + 12 * 60)
        return start, end
    start = parse_clock(t)
    return start, _hhmm(_mins(start) + default_minutes)


def parse_days(tok: str) -> list[int]:
    """'mon', 'mon/wed/fri', 'weekdays' -> [0], [0,2,4], [0,1,2,3,4]."""
    out: list[int] = []
    for part in re.split(r"[/&+]|\band\b", str(tok)):
        p = part.strip().lower().rstrip(".")
        if not p:
            continue
        if p in ("weekday", "weekdays"):
            out += [0, 1, 2, 3, 4]
        elif p in ("weekend", "weekends"):
            out += [5, 6]
        elif p in ("daily", "everyday", "every day", "all", "alldays"):
            out += list(range(7))
        else:
            if len(p) < 3:
                raise ValueError(f"which day is {part.strip()!r}? write at least "
                                 "three letters, e.g. mon")
            hits = [i for i, n in enumerate(DAY_NAMES) if n.startswith(p[:3])]
            if not hits:
                raise ValueError(f"not a day: {part.strip()!r}")
            out += hits
    return sorted(set(out))


def _split_when_time(chunk: str):
    """Cut 'mon 9-10' into its day part and its time part."""
    m = re.match(r"^\s*(\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s+(.+)$", chunk)
    if m:
        return ("date", m.group(1)), m.group(2).strip()
    m = re.match(r"^\s*([^\d]+?)\s+(\d.*)$", chunk)
    if m:
        return ("days", m.group(1).strip()), m.group(2).strip()
    if re.match(r"^\s*\d", chunk):
        return (None, None), chunk.strip()
    return ("days", chunk.strip()), ""


def parse_slots(spec: str, dates: list[str] | None = None) -> list[dict]:
    """Turn a written timetable into slot rows.

        "mon 9-10, tue 8-9"        two weekly slots at different times
        "mon/wed/fri 14:00-15:30"  one time, three days
        "2026-09-01 15:00-16:00"   a one-off
    """
    chunks = [c.strip() for c in re.split(r"[;,·\n]", str(spec or "")) if c.strip()]
    out: list[dict] = []
    pending: list[int] = []
    for chunk in chunks:
        (kind, val), timepart = _split_when_time(chunk)
        if not timepart:
            # bare day names — they share the time of the next chunk, so
            # "mon, wed 9-10" reads the way anyone would expect it to.
            if kind != "days":
                raise ValueError(f"no time given in {chunk!r}")
            pending += parse_days(val)
            continue
        start, end = parse_span(timepart)
        if kind == "date":
            out.append({"weekday": None, "on_date": parse_when(val).date().isoformat(),
                        "start_time": start, "end_time": end})
            pending = []
            continue
        days = pending + (parse_days(val) if kind == "days" else [])
        pending = []
        if not days:
            if dates:
                for d in dates:
                    out.append({"weekday": None,
                                "on_date": parse_when(d).date().isoformat(),
                                "start_time": start, "end_time": end})
                continue
            raise ValueError(f"which day is {chunk!r} on? write e.g. 'mon 9-10', "
                             "or give a date")
        for wd in days:
            out.append({"weekday": wd, "on_date": None,
                        "start_time": start, "end_time": end})
    if pending:
        raise ValueError("day names given with no time after them")
    return out


def fmt_slots(slots, limit: int | None = None) -> str:
    """'Mon 09:00-10:00 · Tue 08:00-09:00' — grouping days that share a time."""
    by_time: dict[tuple, list] = {}
    dated = []
    for s in slots:
        span = f"{s['start_time']}" + (f"-{s['end_time']}" if s["end_time"] else "")
        if s["on_date"]:
            dated.append((s["on_date"], f"{fmt_day(s['on_date'])} {span}"))
        else:
            by_time.setdefault(span, []).append(s["weekday"])
    parts = []
    for span, wds in by_time.items():
        parts.append("/".join(DAY_ABBR[w] for w in sorted(set(wds))) + " " + span)
    parts += [txt for _, txt in sorted(dated)]
    if limit and len(parts) > limit:
        return " · ".join(parts[:limit]) + f" +{len(parts) - limit}"
    return " · ".join(parts)


def slots_spec(slots) -> str:
    """The same slots written the way you'd type them.

    fmt_slots() is for reading; this is for putting back in the edit box, so it
    has to survive a round trip through parse_slots().
    """
    by_time: dict[str, list[int]] = {}
    dated = []
    for s in slots:
        span = f"{s['start_time']}" + (f"-{s['end_time']}" if s["end_time"] else "")
        if s["on_date"]:
            dated.append(f"{s['on_date']} {span}")
        else:
            by_time.setdefault(span, []).append(s["weekday"])
    parts = ["/".join(DAY_ABBR[w].lower() for w in sorted(set(wds))) + " " + span
             for span, wds in by_time.items()]
    return ", ".join(parts + sorted(dated))


def fmt_day(iso: str) -> str:
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return str(iso)
    diff = (d - date.today()).days
    if diff == 0:
        return "today"
    if diff == 1:
        return "tomorrow"
    if diff == -1:
        return "yesterday"
    if 0 < diff < 7:
        return d.strftime("%a %d %b")
    return d.strftime("%d %b %Y") if abs(diff) > 300 else d.strftime("%a %d %b")


def _as_date(v) -> date | None:
    if not v:
        return None
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return parse_when(str(v)).date()


def add_event(title, kind="class", slots=(), project="", location="", notes="",
              starts_on=None, ends_on=None, interval_weeks=1, remind_min=10) -> int:
    con = connect()
    with con:
        cur = con.execute(
            """INSERT INTO events (title, kind, project, location, notes, starts_on,
                                   ends_on, interval_weeks, remind_min,
                                   created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (title, kind, project, location, notes,
             _as_date(starts_on).isoformat() if starts_on else None,
             _as_date(ends_on).isoformat() if ends_on else None,
             max(1, int(interval_weeks)), int(remind_min), now(), now()))
        eid = cur.lastrowid
        _set_slots(con, eid, slots)
    con.close()
    return eid


def _set_slots(con, event_id, slots) -> None:
    con.execute("DELETE FROM event_slots WHERE event_id=?", (event_id,))
    for s in slots:
        con.execute(
            "INSERT INTO event_slots (event_id, weekday, on_date, start_time, end_time) "
            "VALUES (?,?,?,?,?)",
            (event_id, s.get("weekday"), s.get("on_date"),
             s["start_time"], s.get("end_time", "")))


def update_event(event_id: int, slots=None, **fields) -> None:
    for key in ("starts_on", "ends_on"):
        if key in fields:
            d = _as_date(fields[key])
            fields[key] = d.isoformat() if d else None
    con = connect()
    with con:
        if fields:
            fields["updated_at"] = now()
            sets = ", ".join(f"{k}=?" for k in fields)
            con.execute(f"UPDATE events SET {sets} WHERE id=?",
                        (*fields.values(), event_id))
        if slots is not None:
            _set_slots(con, event_id, slots)
            # Moving a class invalidates any reminder already logged for the
            # old time; drop the log so the new time still notifies.
            con.execute("DELETE FROM event_reminder_log WHERE event_id=?", (event_id,))
    con.close()


def delete_event(event_id: int) -> None:
    con = connect()
    with con:
        con.execute("DELETE FROM events WHERE id=?", (event_id,))
    con.close()


def get_event(event_id: int):
    con = connect()
    row = con.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    con.close()
    return row


def event_slots(event_id: int):
    con = connect()
    rows = con.execute(
        "SELECT * FROM event_slots WHERE event_id=? "
        "ORDER BY weekday IS NULL, weekday, on_date, start_time", (event_id,)).fetchall()
    con.close()
    return rows


def events(kind=None, project=None, search=None):
    where, args = [], []
    if kind:
        where.append("kind=?")
        args.append(kind)
    if project:
        where.append("project=?")
        args.append(project)
    if search:
        where.append("(title LIKE ? OR location LIKE ? OR notes LIKE ? OR project LIKE ?)")
        args += [f"%{search}%"] * 4
    sql = "SELECT * FROM events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY kind, title"
    con = connect()
    rows = con.execute(sql, args).fetchall()
    con.close()
    return rows


def skip_occurrence(event_id: int, on_date, reason: str = "") -> None:
    """Cancel one instance without touching the recurring definition."""
    con = connect()
    with con:
        con.execute("INSERT OR REPLACE INTO event_skips (event_id, on_date, reason) "
                    "VALUES (?,?,?)", (event_id, _as_date(on_date).isoformat(), reason))
    con.close()


def unskip_occurrence(event_id: int, on_date) -> None:
    con = connect()
    with con:
        con.execute("DELETE FROM event_skips WHERE event_id=? AND on_date=?",
                    (event_id, _as_date(on_date).isoformat()))
    con.close()


def event_skips(event_id: int | None = None):
    con = connect()
    if event_id is None:
        rows = con.execute("SELECT * FROM event_skips ORDER BY on_date").fetchall()
    else:
        rows = con.execute("SELECT * FROM event_skips WHERE event_id=? ORDER BY on_date",
                           (event_id,)).fetchall()
    con.close()
    return rows


_ANCHOR = date(2000, 1, 3)          # a Monday, for fortnightly counting


def occurrences(day_from, day_to, kind=None, project=None, search=None,
                include_skipped=False) -> list[dict]:
    """Expand the stored slots into concrete, dated sessions.

    Everything that shows a timetable — the TUI, the brief, the report, the
    reminder sweep — goes through here, so they can never disagree about what
    is on when.
    """
    lo, hi = _as_date(day_from), _as_date(day_to)
    if lo is None or hi is None or hi < lo:
        return []
    con = connect()
    evs = con.execute("SELECT * FROM events").fetchall()
    slot_rows = con.execute("SELECT * FROM event_slots").fetchall()
    skips = {(r["event_id"], r["on_date"]): r["reason"]
             for r in con.execute("SELECT * FROM event_skips").fetchall()}
    con.close()

    by_event = defaultdict(list)
    for s in slot_rows:
        by_event[s["event_id"]].append(s)

    needle = (search or "").lower()
    out: list[dict] = []
    for ev in evs:
        if kind and ev["kind"] != kind:
            continue
        if project and ev["project"] != project:
            continue
        if needle and needle not in " ".join(
                (ev["title"], ev["location"], ev["notes"], ev["project"])).lower():
            continue
        slots = by_event.get(ev["id"], [])
        if not slots:
            continue
        starts, ends = _as_date(ev["starts_on"]), _as_date(ev["ends_on"])
        every = max(1, ev["interval_weeks"] or 1)
        anchor = starts - timedelta(days=starts.weekday()) if starts else _ANCHOR
        d = lo
        while d <= hi:
            reason = skips.get((ev["id"], d.isoformat()))
            skipped = reason is not None
            if skipped and not include_skipped:
                d += timedelta(days=1)
                continue
            for s in slots:
                if s["on_date"]:
                    if s["on_date"] != d.isoformat():
                        continue
                else:
                    # the validity window only gates the repeating slots — a
                    # dated one-off is an explicit instruction, not a pattern
                    if s["weekday"] != d.weekday():
                        continue
                    if starts and d < starts:
                        continue
                    if ends and d > ends:
                        continue
                    if every > 1 and ((d - anchor).days // 7) % every:
                        continue
                start_dt = datetime.combine(d, datetime.strptime(
                    s["start_time"], "%H:%M").time())
                end_dt = (datetime.combine(d, datetime.strptime(
                    s["end_time"], "%H:%M").time()) if s["end_time"] else None)
                out.append({
                    "event_id": ev["id"], "slot_id": s["id"], "title": ev["title"],
                    "kind": ev["kind"], "project": ev["project"],
                    "location": ev["location"], "notes": ev["notes"],
                    "remind_min": ev["remind_min"], "date": d,
                    "start": s["start_time"], "end": s["end_time"],
                    "start_dt": start_dt, "end_dt": end_dt,
                    "one_off": bool(s["on_date"]),
                    "skipped": skipped, "skip_reason": reason or "",
                })
            d += timedelta(days=1)
    out.sort(key=lambda o: (o["date"], o["start"], o["title"]))
    return out


def day_schedule(day=None, **kw) -> list[dict]:
    d = _as_date(day) or date.today()
    return occurrences(d, d, **kw)


def week_schedule(any_day=None, **kw) -> list[dict]:
    d = _as_date(any_day) or date.today()
    monday = d - timedelta(days=d.weekday())
    return occurrences(monday, monday + timedelta(days=6), **kw)


def next_occurrence(after: datetime | None = None, horizon_days: int = 60):
    """The next session starting from `after` — None if nothing is scheduled."""
    ref = after or datetime.now()
    for o in occurrences(ref.date(), ref.date() + timedelta(days=horizon_days)):
        if o["start_dt"] >= ref:
            return o
    return None


def fmt_span(o: dict) -> str:
    return o["start"] + (f"–{o['end']}" if o["end"] else "")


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
    today_sched = day_schedule()
    tomorrow_sched = day_schedule(date.today() + timedelta(days=1))
    return {
        "overdue": overdue, "due_today": due_today, "due_soon": due_soon,
        "no_due": no_due, "open_count": len(open_tasks),
        "done_week": done_week, "upcoming_meetings": upcoming_meetings,
        "high_priority": [r for r in open_tasks if r["priority"] >= 3],
        "today_sched": today_sched, "tomorrow_sched": tomorrow_sched,
        "next_session": next((o for o in today_sched
                              if o["start_dt"] >= datetime.now()), None),
    }
