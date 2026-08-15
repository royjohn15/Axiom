"""The daily briefing — plain ANSI output, printed on first terminal of the day."""

from __future__ import annotations

import os
import sys
from datetime import date, datetime

from . import db

C = {
    "reset": "\033[0m", "dim": "\033[2m", "bold": "\033[1m",
    "red": "\033[31m", "yellow": "\033[33m", "green": "\033[32m",
    "blue": "\033[34m", "cyan": "\033[36m", "magenta": "\033[35m",
}


def _color_enabled() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()


def c(text: str, *styles: str) -> str:
    if not _color_enabled():
        return text
    return "".join(C[s] for s in styles) + text + C["reset"]


PRI_MARK = {3: ("!!!", "red"), 2: ("!! ", "yellow"), 1: ("!  ", "blue"), 0: ("   ", "dim")}


def _line(task) -> str:
    mark, col = PRI_MARK[task["priority"]]
    due = db.fmt_when(task["due_at"])
    proj = f" {c('[' + task['project'] + ']', 'dim')}" if task["project"] else ""
    doing = c(" ~doing", "cyan") if task["status"] == "doing" else ""
    due_s = f" {c('· ' + due, 'dim')}" if due else ""
    return f"  {c(mark, col)} {c('#' + str(task['id']), 'dim')} {task['title']}{proj}{due_s}{doing}"


def render(due_soon_days: int = 3) -> str:
    ov = db.overview(due_soon_days)
    out: list[str] = []
    today = datetime.now()

    greeting = ("Good morning" if today.hour < 12
                else "Good afternoon" if today.hour < 17 else "Good evening")
    out.append("")
    out.append(f" {c('◆ AXIOM', 'bold', 'magenta')}  {c(greeting + ', Roy', 'bold')}"
               f"  {c(today.strftime('%A %d %B %Y'), 'dim')}")

    # What's fixed in the day comes before what you can move around it.
    if ov["today_sched"]:
        out.append("")
        out.append(f"  {c('TODAY', 'magenta', 'bold')}")
        for o in ov["today_sched"]:
            past = o["end_dt"] and o["end_dt"] < today
            span = db.fmt_span(o)
            line = f"{span:<13} {o['title']}"
            if o["location"]:
                line += f"  {o['location']}"
            if o is ov["next_session"]:
                line += "  ← next"
            out.append(f"    {c(line, 'dim') if past else line}")
    else:
        # Nothing today doesn't mean nothing scheduled — say so, or a day off
        # looks identical to an empty timetable.
        nxt = db.next_occurrence()
        if nxt:
            out.append("")
            out.append(f"  {c('NEXT SESSION', 'magenta', 'bold')}")
            where = f"  {nxt['location']}" if nxt["location"] else ""
            out.append(f"    {db.fmt_day(nxt['date'].isoformat())} "
                       f"{db.fmt_span(nxt)}  {nxt['title']}{where}")

    if not ov["open_count"]:
        out.append("")
        out.append(f"  {c('Nothing pending. Inbox zero.', 'green')}")
        out.append("")
        return "\n".join(out)

    bits = []
    if ov["overdue"]:
        bits.append(c(f"{len(ov['overdue'])} overdue", "red", "bold"))
    if ov["due_today"]:
        bits.append(c(f"{len(ov['due_today'])} due today", "yellow"))
    if ov["due_soon"]:
        bits.append(c(f"{len(ov['due_soon'])} due soon", "blue"))
    bits.append(c(f"{ov['open_count']} open", "dim"))
    out.append(f"   {' · '.join(bits)}")

    def section(title, rows, style, limit=None):
        if not rows:
            return
        out.append("")
        extra = ""
        if limit and len(rows) > limit:
            extra = c(f"  (+{len(rows) - limit} more)", "dim")
        out.append(f"  {c(title, *style)}{extra}")
        for t in rows[:limit] if limit else rows:
            out.append(_line(t))

    section("OVERDUE", ov["overdue"], ("red", "bold"))
    section("DUE TODAY", ov["due_today"], ("yellow", "bold"))
    section(f"NEXT {due_soon_days} DAYS", ov["due_soon"], ("blue", "bold"), limit=6)

    unscheduled = [t for t in ov["no_due"] if t["priority"] >= 2]
    section("UNSCHEDULED (high priority)", unscheduled, ("cyan", "bold"), limit=4)

    if ov["upcoming_meetings"]:
        out.append("")
        out.append(f"  {c('MEETINGS AHEAD', 'magenta', 'bold')}")
        for m in ov["upcoming_meetings"][:4]:
            out.append(f"    {c('#' + str(m['id']), 'dim')} {m['title']}"
                       f" {c('· ' + db.fmt_when(m['meeting_date']), 'dim')}")

    if ov["done_week"]:
        out.append("")
        msg = f"✓ {ov['done_week']} completed in the last 7 days"
        out.append(f"  {c(msg, 'green')}")

    out.append("")
    out.append(f"  {c('axiom', 'dim')}{c(' to open · ', 'dim')}"
               f"{c('axiom add \"task\" --due tomorrow', 'dim')}"
               f"{c(' · axiom report', 'dim')}")
    out.append("")
    return "\n".join(out)


def should_run_today() -> bool:
    """True at most once per calendar day — the shell hook calls this."""
    return db.kv_get("last_brief_date") != date.today().isoformat()


def mark_ran() -> None:
    db.kv_set("last_brief_date", date.today().isoformat())


def main(once_per_day: bool = False, due_soon_days: int = 3) -> int:
    db.init()
    if once_per_day and not should_run_today():
        return 0
    print(render(due_soon_days))
    mark_ran()
    return 0
