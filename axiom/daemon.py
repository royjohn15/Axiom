"""Reminder delivery via a systemd user timer + notify-send.

A timer firing a one-shot check beats a long-lived process here: it survives
reboots, restarts itself if a run crashes, and `systemctl` gives us honest
start/stop/status for free.
"""

from __future__ import annotations

import html
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import db

SERVICE = "axiom-remind.service"
TIMER = "axiom-remind.timer"
UNIT_DIR = Path.home() / ".config" / "systemd" / "user"

PRI_URGENCY = {3: "critical", 2: "normal", 1: "normal", 0: "low"}


def _bus_env() -> dict:
    """notify-send needs a session bus; systemd units don't always inherit one."""
    env = dict(os.environ)
    if "DBUS_SESSION_BUS_ADDRESS" not in env:
        runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime}/bus"
    env.setdefault("DISPLAY", ":0")
    return env


def notify(title: str, body: str = "", urgency: str = "normal",
           icon: str = "appointment-soon") -> bool:
    exe = shutil.which("notify-send")
    if not exe:
        return False
    try:
        subprocess.run([exe, "-a", "Axiom", "-u", urgency, "-i", icon, title, body],
                       env=_bus_env(), check=False, timeout=10)
        return True
    except Exception:
        return False


MAX_LISTED = 5


def _trim(text: str, limit: int) -> str:
    """Clip to a word boundary rather than mid-word."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return (cut or text[:limit]).rstrip(".,;:–-") + "…"


def compose(rows) -> tuple[str, str, str]:
    """Build ONE notification for the whole sweep.

    Firing a separate popup per task buries the screen when several fall due at
    the same time, which is the normal case for a 09:00 batch. The body is
    markup-escaped because GNOME parses it: an unescaped "Q&A prep" renders
    broken or drops text.
    """
    urgency = PRI_URGENCY[max(r["priority"] for r in rows)]

    if len(rows) == 1:
        r = rows[0]
        bits = []
        if r["due_at"]:
            bits.append(f"Due {db.fmt_when(r['due_at'])}")
        if r["priority"] >= 3:
            bits.append("High priority")
        if r["project"]:
            bits.append(r["project"])
        lines = [" · ".join(bits)] if bits else []
        if r["notes"]:
            lines.append(_trim(r["notes"], 100))
        return r["title"], html.escape("\n".join(lines), quote=False), urgency

    listed = rows[:MAX_LISTED]
    lines = []
    for r in listed:
        when = db.fmt_when(r["due_at"]) if r["due_at"] else ""
        mark = "!" if r["priority"] >= 3 else "•"
        # "·" not "—": task titles frequently contain em dashes themselves.
        lines.append(f"{mark} {_trim(r['title'], 46)}" + (f"  ·  {when}" if when else ""))
    if len(rows) > MAX_LISTED:
        lines.append(f"+{len(rows) - MAX_LISTED} more")
    return (f"{len(rows)} tasks due",
            html.escape("\n".join(lines), quote=False), urgency)


def compose_events(occs) -> tuple[str, str, str]:
    """One notification for the sessions about to start."""
    now_dt = datetime.now()

    def lead(o) -> str:
        mins = round((o["start_dt"] - now_dt).total_seconds() / 60)
        if mins <= 0:
            return "starting now"
        if mins == 1:
            return "in 1 min"
        if mins < 60:
            return f"in {mins} min"
        return f"at {o['start']}"

    if len(occs) == 1:
        o = occs[0]
        bits = [f"{db.fmt_span(o)} · {lead(o)}"]
        if o["location"]:
            bits.append(o["location"])
        if o["project"]:
            bits.append(o["project"])
        lines = [" · ".join(bits)]
        if o["notes"]:
            lines.append(_trim(o["notes"], 100))
        return o["title"], html.escape("\n".join(lines), quote=False), "normal"

    listed = occs[:MAX_LISTED]
    lines = [f"• {_trim(o['title'], 40)}  ·  {o['start']}" for o in listed]
    if len(occs) > MAX_LISTED:
        lines.append(f"+{len(occs) - MAX_LISTED} more")
    return (f"{len(occs)} sessions coming up",
            html.escape("\n".join(lines), quote=False), "normal")


def due_event_reminders(grace_minutes: int = 30):
    """Sessions whose lead time has arrived and were never announced.

    The grace window means a laptop opened an hour into a class doesn't pop a
    reminder for something already half over.
    """
    now_dt = datetime.now()
    today = now_dt.date()
    occs = db.occurrences(today - timedelta(days=1), today + timedelta(days=1))
    con = db.connect()
    logged = {(r["event_id"], r["occurs_at"]) for r in
              con.execute("SELECT event_id, occurs_at FROM event_reminder_log")}
    con.close()
    out = []
    for o in occs:
        if o["remind_min"] is None or o["remind_min"] < 0:
            continue
        fire_at = o["start_dt"] - timedelta(minutes=o["remind_min"])
        if fire_at > now_dt:
            continue
        if o["start_dt"] < now_dt - timedelta(minutes=grace_minutes):
            continue
        if (o["event_id"], o["start_dt"].isoformat(sep=" ")) in logged:
            continue
        out.append(o)
    return out


def mark_event_fired(occ) -> None:
    con = db.connect()
    with con:
        con.execute("INSERT OR IGNORE INTO event_reminder_log "
                    "(event_id, occurs_at, fired_at) VALUES (?,?,?)",
                    (occ["event_id"], occ["start_dt"].isoformat(sep=" "), db.now()))
    con.close()


def due_reminders(grace_minutes: int = 60 * 24):
    """Tasks whose reminder time has arrived and was never delivered.

    `grace_minutes` stops a laptop that was asleep for a week from dumping a
    month of stale popups on wake — anything older than the grace window is
    marked delivered silently.
    """
    nowts = db.now()
    con = db.connect()
    rows = con.execute(
        """SELECT t.* FROM tasks t
           LEFT JOIN reminder_log r ON r.task_id=t.id AND r.remind_at=t.remind_at
           WHERE t.status IN ('todo','doing') AND t.remind_at IS NOT NULL
             AND t.remind_at<=? AND r.task_id IS NULL
           ORDER BY t.remind_at""", (nowts,)).fetchall()
    con.close()
    cutoff = (datetime.now() - timedelta(minutes=grace_minutes)).isoformat(sep=" ")
    fresh = [r for r in rows if r["remind_at"] >= cutoff]
    stale = [r for r in rows if r["remind_at"] < cutoff]
    return fresh, stale


def mark_fired(task_id: int, remind_at: str) -> None:
    con = db.connect()
    with con:
        con.execute("INSERT OR IGNORE INTO reminder_log (task_id, remind_at, fired_at) "
                    "VALUES (?,?,?)", (task_id, remind_at, db.now()))
    con.close()


def _announce(title, body, urgency, verbose, what) -> bool:
    ok = notify(title, body, urgency=urgency, icon="appointment-soon")
    if verbose:
        print(f"{'sent' if ok else 'FAILED'}: 1 notification for {what}")
        print(f"  summary: {title}")
        for line in body.splitlines():
            print(f"  body   : {line}")
    return ok


def check(verbose: bool = False) -> int:
    """One reminder sweep. This is what the systemd timer runs."""
    db.init()
    fresh, stale = due_reminders()
    for r in stale:
        mark_fired(r["id"], r["remind_at"])
    if verbose and stale:
        print(f"suppressed {len(stale)} stale reminder(s)")

    if fresh:
        title, body, urgency = compose(fresh)
        _announce(title, body, urgency, verbose, f"{len(fresh)} task reminder(s)")
        for r in fresh:
            mark_fired(r["id"], r["remind_at"])

    # Classes and meetings get their own popup rather than being mixed into the
    # task list: "in 10 minutes, be somewhere" is a different instruction from
    # "this is due".
    sessions = due_event_reminders()
    if sessions:
        title, body, urgency = compose_events(sessions)
        _announce(title, body, urgency, verbose, f"{len(sessions)} session(s)")
        for o in sessions:
            mark_event_fired(o)

    if verbose and not fresh and not sessions:
        print("no reminders due")
    return len(fresh) + len(sessions)


# ------------------------------------------------------------ unit files

def _axiom_exe() -> str:
    exe = shutil.which("axiom")
    if exe:
        return exe
    return f"{sys.executable} -m axiom"


def write_units() -> None:
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    exe = _axiom_exe()
    (UNIT_DIR / SERVICE).write_text(f"""[Unit]
Description=Axiom reminder sweep
After=graphical-session.target

[Service]
Type=oneshot
ExecStart={exe} remind-check
""", encoding="utf-8")
    (UNIT_DIR / TIMER).write_text("""[Unit]
Description=Run the Axiom reminder sweep every minute

[Timer]
# A calendar schedule always has a deterministic next elapse. OnUnitActiveSec
# leaves the timer "elapsed" with Trigger: n/a after a stop/start, which
# silently kills it. Persistent=true catches up a sweep missed while asleep.
OnCalendar=*:*:00
AccuracySec=10s
Persistent=true
Unit=axiom-remind.service

[Install]
WantedBy=timers.target
""", encoding="utf-8")


def _sysctl(*args, capture=False):
    cmd = ["systemctl", "--user", *args]
    if capture:
        return subprocess.run(cmd, capture_output=True, text=True)
    return subprocess.run(cmd)


def start() -> int:
    write_units()
    _sysctl("daemon-reload")
    r = _sysctl("enable", "--now", TIMER, capture=True)
    if r.returncode:
        print(r.stderr.strip() or "failed to start timer", file=sys.stderr)
        return 1
    print("Axiom reminders started (systemd user timer, every 60s).")
    print("  It will keep running across reboots.")
    return 0


def stop() -> int:
    r = _sysctl("disable", "--now", TIMER, capture=True)
    if r.returncode and "not loaded" not in (r.stderr or ""):
        print(r.stderr.strip() or "failed to stop timer", file=sys.stderr)
        return 1
    print("Axiom reminders stopped and disabled.")
    return 0


def status() -> int:
    active = _sysctl("is-active", TIMER, capture=True).stdout.strip()
    enabled = _sysctl("is-enabled", TIMER, capture=True).stdout.strip()
    print(f"timer   : {active or 'inactive'} ({enabled or 'disabled'})")
    r = _sysctl("list-timers", TIMER, "--no-pager", capture=True)
    for line in (r.stdout or "").splitlines()[:3]:
        if line.strip():
            print("  " + line.strip())
    db.init()
    fresh, _ = due_reminders()
    con = db.connect()
    pend = con.execute(
        """SELECT COUNT(*) c FROM tasks t
           LEFT JOIN reminder_log r ON r.task_id=t.id AND r.remind_at=t.remind_at
           WHERE t.status IN ('todo','doing') AND t.remind_at IS NOT NULL
             AND t.remind_at>? AND r.task_id IS NULL""", (db.now(),)).fetchone()["c"]
    con.close()
    print(f"due now : {len(fresh)}")
    print(f"upcoming: {pend} scheduled reminder(s)")
    nxt = db.next_occurrence()
    if nxt:
        print(f"next up : {nxt['title']} · {db.fmt_day(nxt['date'].isoformat())} "
              f"{db.fmt_span(nxt)}")
    return 0 if active == "active" else 1
