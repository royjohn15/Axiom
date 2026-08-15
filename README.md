# Axiom

A local, terminal-first workflow manager: tasks and todos, a class and meeting
schedule, timely desktop reminders, a daily briefing on your first terminal of
the day, meeting notes, mindmaps, and filterable HTML reports.

Everything is stored locally in SQLite. Nothing leaves the machine, and the app
makes no network calls at runtime.

---

## Install

```bash
cd ~/Desktop/Projects/Axiom
./install.sh
```

That does four things, once:

1. creates a private venv at `~/.local/share/axiom/venv`
2. installs the dependency (Textual) into it
3. links `~/.local/bin/axiom` → the venv's console script
4. installs the daily-brief shell hook and starts the reminder service

The launcher's shebang points straight at the venv's Python, so **you never
activate a venv and never install anything at runtime** — `axiom` just works
from any directory, in any shell.

Re-run `./install.sh` after changing the source. Flags: `--no-daemon`,
`--no-shell`.

---

## Running it

```bash
axiom            # open the TUI
```

### Keys

| Key | Action |
|-----|--------|
| `1` … `5` | Today · Tasks · Schedule · Notes · Mindmaps |
| `a` | add (task / class / note / mindmap node, depending on tab) |
| `e` | edit selected |
| `d` | toggle done (Tasks) |
| `x` | delete selected |
| `r` | generate an HTML report |
| `/` | jump to the search box |
| `A` | add an action item to the selected meeting note |
| `n` / `s` | new mindmap / add sibling node (Mindmaps) |
| `F5` | refresh · `?` help · `q` quit |

On the **Schedule** tab: `[` and `]` step back and forward, `t` jumps to today,
`w` switches between the day and the week, `c` cancels just the selected session
(press it again to bring it back), and `x` deletes the whole series.

### Inside a dialog

| Key | Action |
|-----|--------|
| `Enter` | save / generate |
| `Ctrl+S` | save from anywhere in the form (use this from the multi-line Notes box, where Enter inserts a newline) |
| `Tab` / `Shift+Tab` | next / previous field |
| `Esc` | cancel |

Dialogs scroll if your terminal is short — the buttons stay pinned at the
bottom. Every dialog fits an 80×24 terminal.

---

## The schedule

A class that meets at different times on different days is **one entry**, not
one per slot — so you edit or delete it once:

```bash
axiom class "Physiology" --at "mon 9-10, tue 8-9, thu 11-12" --room "LT 2" -P "MBBS Y1"
axiom class "Anatomy"    --at "mon/wed 11-12:30" --room "Dissection hall"
axiom class "Biochem"    --at "wed 9-10, fri 2pm-3:30pm" --until 2026-12-15
```

### Writing the times

`--at` takes a comma-separated list of `<days> <time>`:

| You write | You get |
|-----------|---------|
| `mon 9-10` | Mondays, 09:00–10:00 |
| `mon 9-10, tue 8-9` | the same subject at a different hour on Tuesday |
| `mon/wed/fri 14:00-15:30` | one time, three days |
| `mon, wed 9-10` | bare days borrow the next time given |
| `weekdays 8-9` | Monday to Friday (`weekend`, `daily` also work) |
| `thu 4-5pm` | 16:00–17:00 |
| `fri 9` | 09:00, an hour long by default |
| `2026-09-01 15:00-16:00` | a one-off on that date |

Days need three letters (`mon`, `tues`, `thurs`). Times take `9`, `9:30`,
`9.30`, `14:00` or `2pm`. A missing end time means one hour.

### The rest of the flags

```bash
axiom sched add "Journal club" --kind meeting --at "thu 16-17" --every 2 --remind 30
axiom sched add "Viva with HOD" --kind meeting --at "2026-09-01 14:00-15:00" --room "HOD office"
```

`--kind` is `class`, `meeting` or `event` · `--room` where · `-P` project ·
`--every N` repeats every N weeks · `--remind M` notifies M minutes before
(`-1` for never) · `--from` / `--until` bound it to a term.

### Looking at it and changing it

```bash
axiom sched                       # today
axiom sched --week                # this week
axiom sched --week -d "+7d"       # next week
axiom sched --days 3 -k class     # the next three days, classes only
axiom sched list                  # the definitions, with their slots
axiom sched edit 3 --at "wed 9-10, fri 15:00-16:30" --room "LT 1"
axiom sched cancel 1 --on 2026-08-17 -r "holiday"    # just that day
axiom sched restore 1 --on 2026-08-17
axiom sched rm 3                  # the whole series
```

Cancelling one occurrence leaves the series alone; the session stays visible in
the TUI struck through, so a missing class never looks like lost data.

---

## The reminder service

Reminders are delivered as GNOME desktop notifications by a **systemd user
timer** that sweeps every 60 seconds. It starts on login and survives reboots.

```bash
axiom daemon start     # enable + start it
axiom daemon stop      # stop + disable it
axiom daemon status    # is it running, what's queued
```

`axiom daemon status` exits non-zero when the timer isn't active, so it's safe
to use in scripts. A single sweep can be run by hand:

```bash
axiom remind-check -v
```

A task's reminder defaults to its due time; set a different one with
`--remind`. Each reminder fires exactly once — delivery is recorded, so a
missed sweep never double-notifies. Reminders more than 24 h stale (laptop
asleep, say) are marked delivered silently instead of dumping a backlog of
popups on wake.

Scheduled sessions notify too, 10 minutes before by default (`--remind M` per
entry, `-1` to switch it off). They arrive as their own popup rather than mixed
in with the tasks, and everything due in the same sweep is coalesced into one
notification. A session that already started more than half an hour ago is
skipped rather than announced late.

---

## The daily briefing

On the **first interactive terminal of each day**, Axiom prints today's classes
and meetings, then your overdue, due-today and due-soon tasks. It's a guarded snippet in
`~/.bashrc` (your original was backed up to `~/.bashrc.bak-axiom-*`).

```bash
axiom brief                  # print it now
axiom brief --days 7         # widen the due-soon horizon
axiom install-shell          # add the hook
axiom uninstall-shell        # remove it
```

The same overview is the TUI's Today tab.

---

## Command line

Quick capture without opening the TUI:

```bash
axiom add "Finalise mock paper 4" --due tomorrow -p 3 -P NEET-PG -t teaching,urgent
axiom add "Journal club prep" --due friday --recur weekly
axiom ls                      # open tasks
axiom ls --all -P Admin       # everything in one project
axiom done 12                 # complete (recurring tasks respawn)
axiom rm 12
axiom class "Physiology" --at "mon 9-10, tue 8-9"   # see The schedule, below
axiom sched --week
axiom note "Curriculum committee" -A "Roy John" -d today
axiom note --list
axiom map "Cardiac cycle"
axiom where                   # where the data lives
```

**Dates** accept `today`, `tomorrow`, `friday`, `+3d`, `+2h`, `14:30`,
`2026-09-01`, `2026-09-01 15:00`, `01/09/2026`.

**Priorities** are `0` none, `1` low, `2` medium, `3` high.

**Tags and projects clean themselves up.** Neither is a thing you create or
delete — a tag exists while at least one task carries it, and a project exists
while at least one task, meeting note or scheduled class is in it. Remove the
last item using one and it disappears from the filters on its own.

---

## HTML reports

```bash
axiom report                                    # entire dataset
axiom report --open                             # and open it in the browser
axiom report --from 2026-08-01 --to 2026-08-31
axiom report --from -30d --to today -P Teaching
axiom report --open-only -p 2 --tag teaching
axiom report --status done --date-field completed --from -90d
axiom report -o ~/Desktop/august.html --title "August review"
```

Or press `r` in the TUI for the same thing with a form.

Filters: `--project`, `--tag`, `--priority` (minimum), `--status`,
`--open-only`, `--search`. Range: `--from` / `--to`, matched against
`--date-field`:

- `activity` (default) — created, due, **or** completed inside the window
- `due` / `created` / `completed` — that one field only

A bound written without a clock time covers the whole day, so
`--from today --to today` means midnight to 23:59.

The report contains summary tiles, a status composition bar, per-project and
per-tag breakdowns, a created-vs-completed trend, the full task table, your
weekly timetable as a seven-day grid with every session in the range listed
under it, meeting notes with their action items, and mindmaps as nested trees.

Recurring classes have no end date, so "everything" can't mean every occurrence
ever: with no range set, the sessions list covers the next 14 days. The weekly
timetable above it doesn't depend on the range at all.

It's a **single self-contained HTML file** — no CDN links, no external assets —
so it works offline and prints cleanly (it carries its own print stylesheet;
just Ctrl-P → Save as PDF). Reports land in
`~/Documents/Axiom-Reports/` unless you pass `-o`. The folder is created
automatically the first time you generate one.

---

## Where your data lives

```
~/.local/share/axiom/axiom.db      SQLite database (tasks, schedule, notes, mindmaps)
~/Documents/Axiom-Reports/         generated HTML reports
~/.local/share/axiom/venv/         the app's private venv
~/.config/systemd/user/            axiom-remind.{service,timer}
```

Back up by copying `axiom.db`. To move to another machine, copy the file and
run `./install.sh` there.

---

## Uninstall

```bash
axiom daemon stop
axiom uninstall-shell
rm ~/.local/bin/axiom
rm -rf ~/.local/share/axiom          # deletes your data too
rm ~/.config/systemd/user/axiom-remind.*
```
