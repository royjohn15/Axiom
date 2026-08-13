# Axiom

A local, terminal-first workflow manager: tasks and todos, timely desktop
reminders, a daily briefing on your first terminal of the day, meeting notes,
mindmaps, and filterable HTML reports.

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
| `1` `2` `3` `4` | Today · Tasks · Notes · Mindmaps |
| `a` | add (task / note / mindmap node, depending on tab) |
| `e` | edit selected |
| `d` | toggle done (Tasks) |
| `x` | delete selected |
| `r` | generate an HTML report |
| `/` | jump to the search box |
| `A` | add an action item to the selected meeting note |
| `n` / `s` | new mindmap / add sibling node (Mindmaps) |
| `F5` | refresh · `?` help · `q` quit |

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

---

## The daily briefing

On the **first interactive terminal of each day**, Axiom prints your overdue,
due-today and due-soon tasks plus upcoming meetings. It's a guarded snippet in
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
while at least one task or meeting note is in it. Remove the last item using
one and it disappears from the filters on its own.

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
per-tag breakdowns, a created-vs-completed trend, the full task table, meeting
notes with their action items, and mindmaps as nested trees.

It's a **single self-contained HTML file** — no CDN links, no external assets —
so it works offline and prints cleanly (it carries its own print stylesheet;
just Ctrl-P → Save as PDF). Reports land in
`~/Documents/Axiom-Reports/` unless you pass `-o`. The folder is created
automatically the first time you generate one.

---

## Where your data lives

```
~/.local/share/axiom/axiom.db      SQLite database (tasks, notes, mindmaps)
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
