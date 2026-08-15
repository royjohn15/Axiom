"""Command-line surface. Bare `axiom` opens the TUI; subcommands are for speed."""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import db

BASHRC = Path.home() / ".bashrc"
HOOK_START = "# >>> axiom daily brief >>>"
HOOK_END = "# <<< axiom daily brief <<<"
HOOK = f"""{HOOK_START}
# Prints your pending/due-soon overview on the first interactive shell each day.
# Remove with:  axiom uninstall-shell
case $- in *i*)
  if [ -x "$HOME/.local/bin/axiom" ]; then
    "$HOME/.local/bin/axiom" brief --once-per-day
  fi
esac
{HOOK_END}
"""


def _tags(s):
    return [t.strip() for t in (s or "").replace(",", " ").split() if t.strip()]


# ----------------------------------------------------------- shell hook

def install_shell(_args=None) -> int:
    text = BASHRC.read_text(encoding="utf-8") if BASHRC.exists() else ""
    if HOOK_START in text:
        print("Daily brief hook already installed in ~/.bashrc")
        return 0
    if BASHRC.exists():
        backup = BASHRC.with_suffix(f".bak-axiom-{datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(BASHRC, backup)
        print(f"Backed up ~/.bashrc -> {backup.name}")
    with BASHRC.open("a", encoding="utf-8") as fh:
        fh.write("\n" + HOOK)
    print("Installed daily brief hook in ~/.bashrc")
    print("It runs once per day, on your first terminal.")
    return 0


def uninstall_shell(_args=None) -> int:
    if not BASHRC.exists():
        print("No ~/.bashrc found.")
        return 0
    text = BASHRC.read_text(encoding="utf-8")
    if HOOK_START not in text:
        print("No axiom hook found in ~/.bashrc")
        return 0
    before, _, rest = text.partition(HOOK_START)
    _, _, after = rest.partition(HOOK_END)
    BASHRC.write_text(before.rstrip("\n") + "\n" + after.lstrip("\n"), encoding="utf-8")
    print("Removed the axiom hook from ~/.bashrc")
    return 0


# -------------------------------------------------------------- commands

def cmd_add(a) -> int:
    db.init()
    tid = db.add_task(a.title, notes=a.notes or "", project=a.project or "",
                      priority=a.priority, due=a.due, remind=a.remind,
                      tags=_tags(a.tag), recur=a.recur or "")
    t = db.get_task(tid)
    extra = f" · due {db.fmt_when(t['due_at'])}" if t["due_at"] else ""
    print(f"Added #{tid}: {a.title}{extra}")
    return 0


def cmd_ls(a) -> int:
    db.init()
    status = None if a.all else db.OPEN_STATUSES
    rows = db.tasks(status=status, project=a.project, tag=a.tag,
                    priority=a.priority, search=a.search, order=a.sort)
    if not rows:
        print("No matching tasks.")
        return 0
    nowts = db.now()
    for t in rows:
        flag = "!" * t["priority"] or " "
        overdue = t["status"] in db.OPEN_STATUSES and t["due_at"] and t["due_at"] < nowts
        mark = {"done": "✓", "cancelled": "✗", "doing": "▸"}.get(t["status"], "○")
        due = db.fmt_when(t["due_at"])
        due_s = f"  {'⚠ ' if overdue else ''}{due}" if due else ""
        proj = f"  [{t['project']}]" if t["project"] else ""
        print(f"{mark} #{t['id']:<4} {flag:<3} {t['title'][:52]:<54}{proj}{due_s}")
    print(f"\n{len(rows)} task(s)")
    return 0


def cmd_done(a) -> int:
    db.init()
    for tid in a.ids:
        t = db.get_task(tid)
        if not t:
            print(f"No task #{tid}", file=sys.stderr)
            continue
        db.complete_task(tid)
        print(f"✓ #{tid} {t['title']}")
    return 0


def cmd_rm(a) -> int:
    db.init()
    for tid in a.ids:
        t = db.get_task(tid)
        if not t:
            print(f"No task #{tid}", file=sys.stderr)
            continue
        db.delete_task(tid)
        print(f"Deleted #{tid} {t['title']}")
    return 0


def cmd_note(a) -> int:
    db.init()
    if a.list:
        rows = db.meetings(search=a.search)
        for m in rows:
            print(f"#{m['id']:<4} {db.fmt_when(m['meeting_date']):<16} {m['title']}")
        print(f"\n{len(rows)} note(s)")
        return 0
    if not a.title:
        print("Give a title, or use --list", file=sys.stderr)
        return 2
    mid = db.add_meeting(a.title, meeting_date=a.date, attendees=a.attendees or "",
                         body=a.body or "", project=a.project or "")
    print(f"Added meeting note #{mid}: {a.title}")
    return 0


def cmd_map(a) -> int:
    db.init()
    if a.list or not a.title:
        rows = db.maps()
        for m in rows:
            print(f"#{m['id']:<4} {m['title']}")
        print(f"\n{len(rows)} mindmap(s)")
        return 0
    mid = db.add_map(a.title)
    print(f"Created mindmap #{mid}: {a.title}  (open `axiom` to edit it)")
    return 0


# ------------------------------------------------------------- schedule

def _slots_from_args(a):
    """Build slot rows from --at, honouring any --on dates for one-offs."""
    if not a.at:
        raise ValueError("say when with --at, e.g. --at 'mon 9-10, tue 8-9'")
    return db.parse_slots(a.at, dates=a.on or None)


def _print_agenda(occs, empty="Nothing scheduled.") -> None:
    if not occs:
        print(empty)
        nxt = db.next_occurrence()
        if nxt:
            print(f"  Next up: {nxt['title']} · {db.fmt_day(nxt['date'].isoformat())} "
                  f"{db.fmt_span(nxt)}")
        return
    last = None
    nowdt = datetime.now()
    for o in occs:
        if o["date"] != last:
            last = o["date"]
            label = db.fmt_day(o["date"].isoformat())
            print(f"\n{o['date']:%a %d %b}" + (f"  ({label})" if label in
                  ("today", "tomorrow", "yesterday") else ""))
        past = "·" if o["end_dt"] and o["end_dt"] < nowdt else " "
        where = f"  {o['location']}" if o["location"] else ""
        proj = f"  [{o['project']}]" if o["project"] else ""
        print(f" {past} {db.fmt_span(o):<13} {o['title'][:34]:<36}"
              f"#{o['event_id']}{where}{proj}")
    print(f"\n{len(occs)} session(s)")


def cmd_sched(a) -> int:
    db.init()
    action = getattr(a, "action", None)

    if action == "add":
        try:
            slots = _slots_from_args(a)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        eid = db.add_event(a.title, kind=a.kind, slots=slots, project=a.project or "",
                           location=a.room or "", notes=a.notes or "",
                           starts_on=a.starts_on, ends_on=a.ends_on,
                           interval_weeks=a.every, remind_min=a.remind)
        print(f"Added {a.kind} #{eid}: {a.title}")
        print(f"  {db.fmt_slots(db.event_slots(eid))}")
        return 0

    if action == "edit":
        ev = db.get_event(a.id)
        if not ev:
            print(f"No event #{a.id}", file=sys.stderr)
            return 1
        fields, slots = {}, None
        if a.on and not a.at:
            print("--on needs --at as well, so I know what time to use",
                  file=sys.stderr)
            return 2
        if a.at:
            try:
                slots = _slots_from_args(a)
            except ValueError as exc:
                print(exc, file=sys.stderr)
                return 2
        for arg, col in (("title", "title"), ("kind", "kind"), ("project", "project"),
                         ("room", "location"), ("notes", "notes"),
                         ("starts_on", "starts_on"), ("ends_on", "ends_on"),
                         ("every", "interval_weeks"), ("remind", "remind_min")):
            v = getattr(a, arg, None)
            if v is not None:
                fields[col] = v
        db.update_event(a.id, slots=slots, **fields)
        ev = db.get_event(a.id)
        print(f"Updated #{a.id}: {ev['title']}")
        print(f"  {db.fmt_slots(db.event_slots(a.id))}")
        return 0

    if action == "rm":
        for eid in a.ids:
            ev = db.get_event(eid)
            if not ev:
                print(f"No event #{eid}", file=sys.stderr)
                continue
            db.delete_event(eid)
            print(f"Deleted #{eid} {ev['title']}")
        return 0

    if action in ("cancel", "restore"):
        ev = db.get_event(a.id)
        if not ev:
            print(f"No event #{a.id}", file=sys.stderr)
            return 1
        when = db.parse_when(a.on).date()
        if action == "cancel":
            db.skip_occurrence(a.id, when, reason=a.reason or "")
            print(f"Cancelled {ev['title']} on {when:%a %d %b %Y}")
        else:
            db.unskip_occurrence(a.id, when)
            print(f"Restored {ev['title']} on {when:%a %d %b %Y}")
        return 0

    if action == "list":
        rows = db.events(kind=a.kind, project=a.project, search=a.search)
        if not rows:
            print("Nothing in the schedule yet. Add one with:\n"
                  "  axiom class \"Physiology\" --at \"mon 9-10, tue 8-9\"")
            return 0
        for ev in rows:
            window = ""
            if ev["starts_on"] or ev["ends_on"]:
                window = f"  ({ev['starts_on'] or '…'} → {ev['ends_on'] or '…'})"
            every = f"  every {ev['interval_weeks']}w" if ev["interval_weeks"] > 1 else ""
            print(f"#{ev['id']:<4} {ev['kind']:<8} {ev['title'][:30]:<32}"
                  f"{db.fmt_slots(db.event_slots(ev['id']), limit=3)}{every}{window}")
            skips = db.event_skips(ev["id"])
            future = [s for s in skips if s["on_date"] >= datetime.now().date().isoformat()]
            if future:
                print("      cancelled: " + ", ".join(s["on_date"] for s in future[:5]))
        print(f"\n{len(rows)} scheduled item(s)")
        return 0

    # no action -> show the agenda
    start = db.parse_when(a.date).date() if a.date else datetime.now().date()
    if a.week:
        start -= timedelta(days=start.weekday())
        span = 6
    else:
        span = max(0, a.days - 1)
    occs = db.occurrences(start, start + timedelta(days=span),
                          kind=a.kind, project=a.project, search=a.search)
    head = (f"{start:%a %d %b}" if span == 0
            else f"{start:%a %d %b} → {start + timedelta(days=span):%a %d %b}")
    print(f"Schedule · {head}")
    _print_agenda(occs)
    return 0


def cmd_class(a) -> int:
    """`axiom class` is `axiom sched add --kind class`, because it's the common one."""
    a.action = "add"
    a.kind = "class"
    return cmd_sched(a)


def cmd_brief(a) -> int:
    from . import brief
    return brief.main(once_per_day=a.once_per_day, due_soon_days=a.days)


def cmd_report(a) -> int:
    from . import report
    status = None
    if a.status:
        status = a.status
    elif a.open_only:
        status = list(db.OPEN_STATUSES)
    path = report.generate(
        out=a.out, open_after=a.open, title=a.title,
        date_from=a.date_from, date_to=a.date_to, date_field=a.date_field,
        status=status, project=a.project, tag=a.tag,
        priority=a.priority, search=a.search)
    print(f"Report written to {path}")
    if not a.open:
        print(f"  open it with:  xdg-open {path}")
    return 0


def cmd_daemon(a) -> int:
    from . import daemon
    return {"start": daemon.start, "stop": daemon.stop, "status": daemon.status}[a.action]()


def cmd_remind_check(a) -> int:
    from . import daemon
    daemon.check(verbose=a.verbose)
    return 0


def cmd_tui(_a) -> int:
    from .tui.app import run
    return run()


def cmd_where(_a) -> int:
    from .report import reports_dir
    db.init()
    print(f"database : {db.db_path()}")
    print(f"data dir : {db.data_dir()}")
    print(f"reports  : {reports_dir()}")
    return 0


# ---------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axiom", description="Axiom — local task, notes and mindmap manager.")
    sub = p.add_subparsers(dest="cmd")

    a = sub.add_parser("add", help="add a task")
    a.add_argument("title")
    a.add_argument("--due", "-d", help="today, tomorrow, +3d, friday, 2026-09-01, 14:30")
    a.add_argument("--remind", "-r", help="when to notify (defaults to the due time)")
    a.add_argument("--priority", "-p", type=int, choices=[0, 1, 2, 3], default=0)
    a.add_argument("--project", "-P")
    a.add_argument("--tag", "-t", help="comma or space separated")
    a.add_argument("--notes", "-n")
    a.add_argument("--recur", choices=["daily", "weekdays", "weekly", "monthly"])
    a.set_defaults(func=cmd_add)

    l = sub.add_parser("ls", help="list tasks")
    l.add_argument("--all", "-a", action="store_true", help="include done/cancelled")
    l.add_argument("--project", "-P")
    l.add_argument("--tag", "-t")
    l.add_argument("--priority", "-p", type=int)
    l.add_argument("--search", "-s")
    l.add_argument("--sort", choices=["due", "priority", "created"], default="due")
    l.set_defaults(func=cmd_ls)

    d = sub.add_parser("done", help="complete task(s)")
    d.add_argument("ids", nargs="+", type=int)
    d.set_defaults(func=cmd_done)

    r = sub.add_parser("rm", help="delete task(s)")
    r.add_argument("ids", nargs="+", type=int)
    r.set_defaults(func=cmd_rm)

    n = sub.add_parser("note", help="meeting notes")
    n.add_argument("title", nargs="?")
    n.add_argument("--date", "-d")
    n.add_argument("--attendees", "-A")
    n.add_argument("--body", "-b")
    n.add_argument("--project", "-P")
    n.add_argument("--list", "-l", action="store_true")
    n.add_argument("--search", "-s")
    n.set_defaults(func=cmd_note)

    m = sub.add_parser("map", help="mindmaps")
    m.add_argument("title", nargs="?")
    m.add_argument("--list", "-l", action="store_true")
    m.set_defaults(func=cmd_map)

    # --------------------------------------------------------- schedule
    AT_HELP = ("when it meets: \"mon 9-10, tue 8-9\". Group days with a slash "
               "(\"mon/wed/fri 14:00-15:30\"), give a date for a one-off "
               "(\"2026-09-01 15:00-16:00\")")

    def sched_fields(sp, required_title=True):
        """The flags shared by `sched add`, `sched edit` and `class`."""
        if required_title:
            sp.add_argument("title")
        sp.add_argument("--at", help=AT_HELP)
        sp.add_argument("--on", action="append",
                        help="a specific date for a one-off (repeatable)")
        sp.add_argument("--room", "-w", help="where it happens")
        sp.add_argument("--project", "-P")
        sp.add_argument("--notes", "-n")
        sp.add_argument("--from", dest="starts_on", help="first date it runs (term start)")
        sp.add_argument("--until", dest="ends_on", help="last date it runs (term end)")
        sp.add_argument("--every", type=int, default=1,
                        help="repeat every N weeks (2 = fortnightly)")
        sp.add_argument("--remind", type=int, default=10,
                        help="minutes before it starts (-1 for no reminder)")
        return sp

    sc = sub.add_parser("sched", help="classes, recurring and one-off meetings")
    sc.add_argument("--week", "-w", action="store_true", help="show the whole week")
    sc.add_argument("--days", type=int, default=1, help="how many days to show")
    sc.add_argument("--date", "-d", help="start from this day (default: today)")
    sc.add_argument("--kind", "-k", choices=list(db.EVENT_KINDS))
    sc.add_argument("--project", "-P")
    sc.add_argument("--search", "-s")
    sc.set_defaults(func=cmd_sched, action=None)
    scs = sc.add_subparsers(dest="action")

    sa = sched_fields(scs.add_parser("add", help="add a class or meeting"))
    sa.add_argument("--kind", "-k", choices=list(db.EVENT_KINDS), default="class")
    sa.set_defaults(func=cmd_sched)

    se = scs.add_parser("edit", help="change a scheduled item")
    se.add_argument("id", type=int)
    se.add_argument("--title")
    sched_fields(se, required_title=False)
    se.add_argument("--kind", "-k", choices=list(db.EVENT_KINDS))
    # Defaults must be None here or every edit would silently reset these.
    se.set_defaults(func=cmd_sched, every=None, remind=None)

    sl = scs.add_parser("list", help="list the schedule definitions")
    sl.add_argument("--kind", "-k", choices=list(db.EVENT_KINDS))
    sl.add_argument("--project", "-P")
    sl.add_argument("--search", "-s")
    sl.set_defaults(func=cmd_sched)

    sr = scs.add_parser("rm", help="delete scheduled item(s)")
    sr.add_argument("ids", nargs="+", type=int)
    sr.set_defaults(func=cmd_sched)

    sx = scs.add_parser("cancel", help="cancel one occurrence (holiday, etc.)")
    sx.add_argument("id", type=int)
    sx.add_argument("--on", required=True, help="which day to cancel")
    sx.add_argument("--reason", "-r")
    sx.set_defaults(func=cmd_sched)

    st = scs.add_parser("restore", help="undo a cancelled occurrence")
    st.add_argument("id", type=int)
    st.add_argument("--on", required=True)
    st.set_defaults(func=cmd_sched)

    cl = sched_fields(sub.add_parser("class", help="shorthand for `sched add --kind class`"))
    cl.set_defaults(func=cmd_class)

    b = sub.add_parser("brief", help="print the daily overview")
    b.add_argument("--once-per-day", action="store_true",
                   help="print only if it hasn't run today (used by the shell hook)")
    b.add_argument("--days", type=int, default=3, help="due-soon horizon")
    b.set_defaults(func=cmd_brief)

    rp = sub.add_parser("report", help="generate a self-contained HTML report")
    rp.add_argument("--from", dest="date_from", help="start of range")
    rp.add_argument("--to", dest="date_to", help="end of range")
    rp.add_argument("--date-field", choices=["activity", "due", "created", "completed"],
                    default="activity",
                    help="which date the range filters on (default: activity)")
    rp.add_argument("--status", nargs="+", choices=list(db.STATUSES))
    rp.add_argument("--open", dest="open", action="store_true",
                    help="open the report in your browser")
    rp.add_argument("--open-only", action="store_true", help="only unfinished tasks")
    rp.add_argument("--project", "-P")
    rp.add_argument("--tag", "-t")
    rp.add_argument("--priority", "-p", type=int)
    rp.add_argument("--search", "-s")
    rp.add_argument("--title", default="Axiom Report")
    rp.add_argument("--out", "-o", help="output path (default: ~/.local/share/axiom/reports)")
    rp.set_defaults(func=cmd_report)

    dm = sub.add_parser("daemon", help="reminder service control")
    dm.add_argument("action", choices=["start", "stop", "status"])
    dm.set_defaults(func=cmd_daemon)

    rc = sub.add_parser("remind-check", help="run one reminder sweep (used by the timer)")
    rc.add_argument("--verbose", "-v", action="store_true")
    rc.set_defaults(func=cmd_remind_check)

    sub.add_parser("install-shell", help="add the daily brief to ~/.bashrc"
                   ).set_defaults(func=lambda a: install_shell(a))
    sub.add_parser("uninstall-shell", help="remove the daily brief from ~/.bashrc"
                   ).set_defaults(func=lambda a: uninstall_shell(a))
    sub.add_parser("where", help="show where data is stored").set_defaults(func=cmd_where)
    return p


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    if not argv:
        return cmd_tui(None)
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        return cmd_tui(None)
    return args.func(args)
