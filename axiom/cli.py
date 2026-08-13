"""Command-line surface. Bare `axiom` opens the TUI; subcommands are for speed."""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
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
