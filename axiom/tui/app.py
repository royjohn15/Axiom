"""The Axiom TUI — Today / Tasks / Notes / Mindmaps."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (DataTable, Footer, Header, Input, Label, ListItem,
                             ListView, Select, Static, TabbedContent, TabPane, Tree)

from .. import db
from .modals import (Confirm, Help, NodeEdit, NoteEdit, ReportDialog, ScheduleEdit,
                     TaskEdit, TextPrompt)

PRI_STYLE = {3: "bold red", 2: "yellow", 1: "blue", 0: "dim"}
PRI_TEXT = {3: "high", 2: "med", 1: "low", 0: "—"}
STATUS_TEXT = {"todo": "○ to do", "doing": "▸ doing",
               "done": "✓ done", "cancelled": "✗ cancelled"}


# ------------------------------------------------------------------ Today

class TodayPane(VerticalScroll):
    def compose(self) -> ComposeResult:
        yield Static(id="today-body")

    def on_mount(self) -> None:
        self.reload()

    def reload(self) -> None:
        ov = db.overview()
        now = datetime.now()
        greeting = ("Good morning" if now.hour < 12
                    else "Good afternoon" if now.hour < 17 else "Good evening")
        t = Text()
        t.append(f"{greeting}, Roy", style="bold")
        t.append(f"   {now:%A %d %B %Y}\n\n", style="dim")

        chips = []
        if ov["overdue"]:
            chips.append((f"{len(ov['overdue'])} overdue", "bold red"))
        if ov["due_today"]:
            chips.append((f"{len(ov['due_today'])} due today", "yellow"))
        if ov["due_soon"]:
            chips.append((f"{len(ov['due_soon'])} due soon", "blue"))
        if ov["today_sched"]:
            chips.append((f"{len(ov['today_sched'])} scheduled", "magenta"))
        chips.append((f"{ov['open_count']} open", "dim"))
        chips.append((f"{ov['done_week']} done this week", "green"))
        for i, (txt, style) in enumerate(chips):
            if i:
                t.append("  ·  ", style="dim")
            t.append(txt, style=style)
        t.append("\n")

        # The timetable goes first: it's the part of the day you can't move.
        if ov["today_sched"]:
            t.append("\nTODAY'S SCHEDULE\n", style="bold magenta")
            for o in ov["today_sched"]:
                done_ = o["end_dt"] and o["end_dt"] < now
                t.append("  ")
                t.append(f"{db.fmt_span(o):<13}", style="dim" if done_ else "cyan")
                t.append(o["title"], style="dim" if done_ else "")
                if o["location"]:
                    t.append(f"  {o['location']}", style="dim")
                if o is ov["next_session"]:
                    t.append("  ← next", style="cyan")
                t.append("\n")
        elif ov["next_session"] is None:
            nxt = db.next_occurrence()
            if nxt:
                t.append("\nNEXT SESSION\n", style="bold magenta")
                t.append(f"  {db.fmt_day(nxt['date'].isoformat())} "
                         f"{db.fmt_span(nxt)}  {nxt['title']}\n", style="dim")

        def section(title, rows, style, limit=None):
            if not rows:
                return
            t.append(f"\n{title}\n", style=style)
            for r in (rows[:limit] if limit else rows):
                t.append("  ")
                t.append("!" * r["priority"] or " ", style=PRI_STYLE[r["priority"]])
                t.append(f"  #{r['id']} ", style="dim")
                t.append(r["title"])
                if r["project"]:
                    t.append(f"  [{r['project']}]", style="dim")
                if r["due_at"]:
                    t.append(f"  · {db.fmt_when(r['due_at'])}", style="dim")
                if r["status"] == "doing":
                    t.append("  ~doing", style="cyan")
                t.append("\n")
            if limit and len(rows) > limit:
                t.append(f"    +{len(rows) - limit} more\n", style="dim")

        section("OVERDUE", ov["overdue"], "bold red")
        section("DUE TODAY", ov["due_today"], "bold yellow")
        section("NEXT 3 DAYS", ov["due_soon"], "bold blue", limit=8)
        section("UNSCHEDULED (high priority)",
                [r for r in ov["no_due"] if r["priority"] >= 2], "bold cyan", limit=5)

        if ov["upcoming_meetings"]:
            t.append("\nMEETINGS AHEAD\n", style="bold magenta")
            for m in ov["upcoming_meetings"]:
                t.append(f"  #{m['id']} ", style="dim")
                t.append(m["title"])
                t.append(f"  · {db.fmt_when(m['meeting_date'])}\n", style="dim")

        if not ov["open_count"]:
            t.append("\nNothing pending. Inbox zero.\n", style="green")

        t.append("\n\na", style="bold")
        t.append(" add task   ", style="dim")
        t.append("2", style="bold")
        t.append(" tasks   ", style="dim")
        t.append("3", style="bold")
        t.append(" schedule   ", style="dim")
        t.append("r", style="bold")
        t.append(" report   ", style="dim")
        t.append("?", style="bold")
        t.append(" help", style="dim")
        self.query_one("#today-body", Static).update(t)


# ------------------------------------------------------------------ Tasks

class TasksPane(Vertical):
    _loading = False
    _applied: tuple = ()

    def compose(self) -> ComposeResult:
        with Horizontal(id="filters"):
            yield Input(placeholder="search…", id="f-search")
            yield Select([("Open", "open"), ("All", "all"), ("To do", "todo"),
                          ("In progress", "doing"), ("Done", "done")],
                         value="open", allow_blank=False, id="f-status")
            yield Select([("Any project", "")], value="", allow_blank=False,
                         id="f-project")
            yield Select([("Any tag", "")], value="", allow_blank=False, id="f-tag")
        yield DataTable(id="task-table", cursor_type="row", zebra_stripes=True)
        yield Static("", id="task-detail")

    def on_mount(self) -> None:
        t = self.query_one(DataTable)
        t.add_columns("", "#", "Task", "Project", "Due", "Pri", "Status")
        self.row_ids: list[int] = []
        self._loading = False
        self.reload()

    def _filter_state(self) -> tuple:
        """The user-visible filter selection, used to ignore echoed events."""
        return (str(self.query_one("#f-status", Select).value),
                str(self.query_one("#f-project", Select).value or ""),
                str(self.query_one("#f-tag", Select).value or ""),
                self.query_one("#f-search", Input).value.strip())

    def _refresh_filter_options(self) -> None:
        """Rebuild the project/tag dropdowns, but only when they really changed.

        Select.set_options() documents that it "will reset the selection", which
        posts Select.Changed. Reloading in response to that posts another one,
        and so on — one dropdown pick spiralled into hundreds of reloads and
        froze the app. Rebuilding only on a genuine change keeps the steady
        state event-free; _filters() ignores whatever echoes still get through.
        """
        for wid, opts in (
            ("#f-project", [("Any project", "")] + [(p, p) for p in db.projects()]),
            ("#f-tag", [("Any tag", "")] + [(g, g) for g in db.all_tags()]),
        ):
            w = self.query_one(wid, Select)
            if getattr(w, "_axiom_opts", None) == opts:
                continue
            cur = w.value
            w.set_options(opts)
            # set_options wipes the selection; put the user's choice back.
            w.value = cur if any(v == cur for _, v in opts) else ""
            w._axiom_opts = opts

    def reload(self) -> None:
        # Textual delivers Select.Changed as a posted message, so a plain
        # re-entrancy flag would already be cleared by the time it arrives —
        # the real defence is _filter_state() in _filters().
        if self._loading:
            return
        self._loading = True
        try:
            self._reload()
        finally:
            self._loading = False
            self._applied = self._filter_state()

    def _reload(self) -> None:
        self._refresh_filter_options()
        table = self.query_one(DataTable)
        keep = table.cursor_row
        table.clear()
        self.row_ids = []

        sel = str(self.query_one("#f-status", Select).value)
        status = (list(db.OPEN_STATUSES) if sel == "open"
                  else None if sel == "all" else sel)
        rows = db.tasks(
            status=status,
            project=str(self.query_one("#f-project", Select).value or "") or None,
            tag=str(self.query_one("#f-tag", Select).value or "") or None,
            search=self.query_one("#f-search", Input).value.strip() or None)
        nowts = db.now()
        for r in rows:
            overdue = r["status"] in db.OPEN_STATUSES and r["due_at"] and r["due_at"] < nowts
            mark = {"done": "✓", "cancelled": "✗", "doing": "▸"}.get(r["status"], "○")
            due = Text(db.fmt_when(r["due_at"]) or "—",
                       style="bold red" if overdue else "")
            title = Text(r["title"])
            if r["status"] in ("done", "cancelled"):
                title.stylize("dim strike")
            table.add_row(
                Text(mark, style="green" if r["status"] == "done" else "cyan"),
                Text(str(r["id"]), style="dim"), title,
                Text(r["project"] or "", style="dim"), due,
                Text(PRI_TEXT[r["priority"]], style=PRI_STYLE[r["priority"]]),
                Text(STATUS_TEXT[r["status"]], style="dim"))
            self.row_ids.append(r["id"])
        if self.row_ids:
            table.move_cursor(row=min(keep, len(self.row_ids) - 1))
        self._show_detail()

    def current_id(self) -> int | None:
        t = self.query_one(DataTable)
        if not self.row_ids or t.cursor_row is None:
            return None
        if 0 <= t.cursor_row < len(self.row_ids):
            return self.row_ids[t.cursor_row]
        return None

    def _show_detail(self) -> None:
        tid = self.current_id()
        d = self.query_one("#task-detail", Static)
        if not tid:
            d.update(Text("No task selected.", style="dim"))
            return
        r = db.get_task(tid)
        if not r:
            d.update("")
            return
        t = Text()
        t.append(r["title"], style="bold")
        tags = db.task_tags(tid)
        if tags:
            t.append("   " + " ".join(f"#{g}" for g in tags), style="magenta")
        t.append("\n")
        meta = []
        if r["due_at"]:
            meta.append(f"due {db.fmt_when(r['due_at'])}")
        if r["remind_at"]:
            meta.append(f"remind {db.fmt_when(r['remind_at'])}")
        if r["recur"]:
            meta.append(f"repeats {r['recur']}")
        if r["completed_at"]:
            meta.append(f"completed {db.fmt_when(r['completed_at'])}")
        if meta:
            t.append(" · ".join(meta) + "\n", style="dim")
        if r["notes"]:
            t.append(r["notes"], style="italic")
        d.update(t)

    @on(DataTable.RowHighlighted)
    def _hl(self) -> None:
        self._show_detail()

    @on(Input.Changed, "#f-search")
    @on(Select.Changed)
    def _filters(self) -> None:
        # Ignore events that don't actually change the filter selection —
        # notably the ones set_options() emits while rebuilding the dropdowns.
        if self._filter_state() == self._applied:
            return
        self.reload()


# --------------------------------------------------------------- Schedule

class SchedulePane(Vertical):
    """Week or day view of classes and meetings, expanded from their slots."""

    def compose(self) -> ComposeResult:
        yield Static(id="sched-head")
        yield DataTable(id="sched-table", cursor_type="row", zebra_stripes=True)
        yield Static("", id="sched-detail")

    def on_mount(self) -> None:
        self.anchor: date = date.today()
        self.mode = "week"           # a timetable is a week-shaped thing
        self.occs: list[dict] = []
        t = self.query_one(DataTable)
        t.add_columns("Day", "Time", "What", "Where", "Kind")
        self._fit()
        self.reload()

    # ------------------------------------------------------------ range

    def _range(self) -> tuple[date, date]:
        if self.mode == "week":
            mon = self.anchor - timedelta(days=self.anchor.weekday())
            return mon, mon + timedelta(days=6)
        return self.anchor, self.anchor

    def shift(self, n: int) -> None:
        self.anchor += timedelta(days=7 * n if self.mode == "week" else n)
        self.reload()

    def go_today(self) -> None:
        self.anchor = date.today()
        self.reload()

    def toggle_mode(self) -> None:
        self.mode = "day" if self.mode == "week" else "week"
        self.reload()

    # ----------------------------------------------------------- render

    def reload(self) -> None:
        lo, hi = self._range()
        table = self.query_one(DataTable)
        keep = table.cursor_row
        table.clear()
        # Cancelled sessions stay visible (struck through) — hiding them makes a
        # missing class look like data loss, and you need them to undo a cancel.
        self.occs = db.occurrences(lo, hi, include_skipped=True)

        head = Text()
        if self.mode == "week":
            head.append(f"Week of {lo:%a %d %b} – {hi:%a %d %b %Y}", style="bold")
            rel = (lo - (date.today() - timedelta(days=date.today().weekday()))).days // 7
            label = {0: "  this week", 1: "  next week", -1: "  last week"}.get(rel, "")
        else:
            head.append(f"{lo:%A %d %B %Y}", style="bold")
            label = {0: "  today", 1: "  tomorrow", -1: "  yesterday"}.get(
                (lo - date.today()).days, "")
        head.append(label, style="cyan")
        head.append(f"   {len(self.occs)} session(s)\n", style="dim")
        head.append("[ ] ", style="bold")
        head.append("prev/next  ", style="dim")
        head.append("t ", style="bold")
        head.append("today  ", style="dim")
        head.append("w ", style="bold")
        head.append("day/week  ", style="dim")
        head.append("a ", style="bold")
        head.append("add  ", style="dim")
        head.append("e ", style="bold")
        head.append("edit  ", style="dim")
        head.append("c ", style="bold")
        head.append("cancel one  ", style="dim")
        head.append("x ", style="bold")
        head.append("delete", style="dim")
        self.query_one("#sched-head", Static).update(head)

        now = datetime.now()
        nxt = next((o for o in self.occs
                    if not o["skipped"] and o["start_dt"] >= now), None)
        last_day = None
        for o in self.occs:
            day = ""
            if o["date"] != last_day:
                day = f"{o['date']:%a %d %b}"
                last_day = o["date"]
            is_today = o["date"] == date.today()
            past = o["end_dt"] and o["end_dt"] < now
            base = "dim" if (past or o["skipped"]) else ""
            title = Text(o["title"], style="strike dim" if o["skipped"] else base)
            if o is nxt:
                title.stylize("bold")
                title.append("  ← next", style="cyan")
            if o["skipped"]:
                title.append(f"  cancelled{': ' + o['skip_reason'] if o['skip_reason'] else ''}",
                             style="red")
            table.add_row(
                Text(day, style="bold cyan" if is_today else "bold"),
                Text(db.fmt_span(o), style=base or ("cyan" if is_today else "")),
                title,
                Text(o["location"], style="dim"),
                Text("one-off" if o["one_off"] else o["kind"], style="dim"))
        if self.occs:
            table.move_cursor(row=min(max(keep, 0), len(self.occs) - 1))
        self._show_detail()

    def on_resize(self) -> None:
        self._fit()

    def _fit(self) -> None:
        """Give the sessions the space when the terminal is short.

        The list is the point of this tab; the detail panel is a luxury. Below
        ~18 rows it has to go, or it starves the table down to its header.
        """
        h = self.size.height
        self.set_class(h < 22, "compact")
        self.query_one("#sched-detail", Static).display = h >= 14

    def current(self) -> dict | None:
        t = self.query_one(DataTable)
        if not self.occs or t.cursor_row is None:
            return None
        if 0 <= t.cursor_row < len(self.occs):
            return self.occs[t.cursor_row]
        return None

    def _show_detail(self) -> None:
        d = self.query_one("#sched-detail", Static)
        o = self.current()
        if not o:
            d.update(Text("Nothing scheduled here. Press a to add a class or meeting.",
                          style="dim"))
            return
        ev = db.get_event(o["event_id"])
        t = Text()
        t.append(o["title"], style="bold")
        t.append(f"   #{o['event_id']}\n", style="dim")
        meta = [f"{o['date']:%a %d %b}", db.fmt_span(o)]
        if o["location"]:
            meta.append(o["location"])
        if o["project"]:
            meta.append(f"[{o['project']}]")
        t.append(" · ".join(meta) + "\n", style="dim")
        if ev:
            rep = db.fmt_slots(db.event_slots(ev["id"]), limit=4)
            if ev["interval_weeks"] > 1:
                rep += f"  (every {ev['interval_weeks']} weeks)"
            if ev["starts_on"] or ev["ends_on"]:
                rep += f"  {ev['starts_on'] or '…'} → {ev['ends_on'] or '…'}"
            t.append("Repeats: " + rep + "\n", style="dim")
            if ev["remind_min"] >= 0:
                t.append(f"Reminder: {ev['remind_min']} min before\n", style="dim")
        if o["notes"]:
            t.append(o["notes"], style="italic")
        d.update(t)

    @on(DataTable.RowHighlighted)
    def _hl(self) -> None:
        self._show_detail()


# ------------------------------------------------------------------ Notes

class NotesPane(Horizontal):
    def compose(self) -> ComposeResult:
        with Vertical(id="note-list-col"):
            yield Input(placeholder="search notes…", id="n-search")
            yield ListView(id="note-list")
        yield VerticalScroll(Static(id="note-detail"), id="note-detail-col")

    def on_mount(self) -> None:
        self.ids: list[int] = []
        self.reload()

    def reload(self) -> None:
        lv = self.query_one("#note-list", ListView)
        idx = lv.index or 0
        lv.clear()
        self.ids = []
        rows = db.meetings(search=self.query_one("#n-search", Input).value.strip() or None)
        for m in rows:
            t = Text()
            t.append(m["title"] + "\n", style="bold")
            t.append(db.fmt_when(m["meeting_date"]), style="dim")
            if m["project"]:
                t.append(f" · {m['project']}", style="dim")
            lv.append(ListItem(Static(t)))
            self.ids.append(m["id"])
        if self.ids:
            lv.index = min(idx, len(self.ids) - 1)
        self._show()

    def current_id(self) -> int | None:
        lv = self.query_one("#note-list", ListView)
        if not self.ids or lv.index is None:
            return None
        if 0 <= lv.index < len(self.ids):
            return self.ids[lv.index]
        return None

    def _show(self) -> None:
        d = self.query_one("#note-detail", Static)
        mid = self.current_id()
        if not mid:
            d.update(Text("No meeting notes yet. Press a to add one.", style="dim"))
            return
        m = db.get_meeting(mid)
        if not m:
            d.update("")
            return
        t = Text()
        t.append(m["title"] + "\n", style="bold")
        t.append(db.fmt_when(m["meeting_date"]), style="dim")
        if m["project"]:
            t.append(f" · {m['project']}", style="dim")
        t.append("\n")
        if m["attendees"]:
            t.append("Attendees: ", style="bold")
            t.append(m["attendees"] + "\n", style="")
        t.append("\n")
        t.append(m["body"] or "(no notes)")
        acts = db.meeting_actions(mid)
        if acts:
            t.append("\n\nACTION ITEMS\n", style="bold cyan")
            for a in acts:
                done = a["status"] == "done"
                t.append("  " + ("✓ " if done else "○ "),
                         style="green" if done else "cyan")
                t.append(a["title"] + ("\n" if not a["due_at"] else ""),
                         style="dim strike" if done else "")
                if a["due_at"]:
                    t.append(f"  · due {db.fmt_when(a['due_at'])}\n", style="dim")
        t.append("\n\na new note · e edit · A add action item · x delete", style="dim")
        d.update(t)

    @on(ListView.Highlighted)
    def _hl(self) -> None:
        self._show()

    @on(Input.Changed, "#n-search")
    def _search(self) -> None:
        self.reload()


# --------------------------------------------------------------- Mindmaps

class MapsPane(Horizontal):
    def compose(self) -> ComposeResult:
        with Vertical(id="map-list-col"):
            yield Label("Mindmaps", classes="col-title")
            yield ListView(id="map-list")
        with Vertical(id="map-tree-col"):
            yield Tree("—", id="map-tree")
            yield Static("", id="map-help")

    def on_mount(self) -> None:
        self.ids: list[int] = []
        self.query_one("#map-help", Static).update(
            Text("n new map · a add child · s add sibling · e edit · x delete",
                 style="dim"))
        self.reload()

    def reload(self, keep_map: int | None = None) -> None:
        lv = self.query_one("#map-list", ListView)
        idx = lv.index or 0
        lv.clear()
        self.ids = []
        for m in db.maps():
            lv.append(ListItem(Static(Text(m["title"]))))
            self.ids.append(m["id"])
        if self.ids:
            if keep_map in self.ids:
                lv.index = self.ids.index(keep_map)
            else:
                lv.index = min(idx, len(self.ids) - 1)
        self.reload_tree()

    def current_map(self) -> int | None:
        lv = self.query_one("#map-list", ListView)
        if not self.ids or lv.index is None:
            return None
        if 0 <= lv.index < len(self.ids):
            return self.ids[lv.index]
        return None

    def reload_tree(self) -> None:
        tree = self.query_one("#map-tree", Tree)
        tree.clear()
        mid = self.current_map()
        if not mid:
            tree.root.label = "No mindmaps — press n to create one"
            tree.root.data = None
            return
        root, kids = db.map_tree(mid)
        if not root:
            return
        tree.root.label = Text(root["text"], style="bold")
        tree.root.data = root["id"]

        def add(parent_widget, node):
            for k in kids.get(node["id"], []):
                label = Text(k["text"])
                if k["note"]:
                    label.append(f"  {k['note']}", style="dim italic")
                has_kids = bool(kids.get(k["id"]))
                w = parent_widget.add(label, data=k["id"], expand=True,
                                      allow_expand=has_kids)
                add(w, k)

        add(tree.root, root)
        tree.root.expand_all()

    def current_node(self) -> int | None:
        tree = self.query_one("#map-tree", Tree)
        n = tree.cursor_node
        return n.data if n is not None else None

    @on(ListView.Highlighted, "#map-list")
    def _hl(self) -> None:
        self.reload_tree()


# -------------------------------------------------------------------- App

class AxiomApp(App):
    TITLE = "Axiom"
    SUB_TITLE = "tasks · schedule · notes · mindmaps"

    CSS = """
    Screen { background: $surface; }
    #today-body { padding: 1 2; }
    TodayPane { padding: 0; }

    /* Proportional, not fixed: three 22-wide Selects left the search box ~11
       columns on an 80-column terminal, showing just "sea". */
    #filters { height: 3; padding: 0 1; }
    #filters Input { width: 1fr; }
    #filters Select { width: 1fr; margin-left: 1; }
    #task-table { height: 1fr; }
    #task-detail { height: auto; max-height: 8; padding: 1 2;
                   border-top: solid $panel-lighten-2; background: $panel; }

    #sched-head { height: auto; padding: 1 2 1 2; background: $panel; }
    /* min-height matters: the detail panel below always has 4-5 lines to show,
       and without a floor here it took the whole pane on a short terminal,
       leaving a header row and no sessions — which reads as "nothing saved". */
    #sched-table { height: 1fr; min-height: 4; }
    #sched-detail { height: auto; max-height: 7; padding: 1 2;
                    border-top: solid $panel-lighten-2; background: $panel; }
    SchedulePane.compact #sched-detail { max-height: 3; padding: 0 2; }

    #note-list-col { width: 38; border-right: solid $panel-lighten-2; }
    #note-list { height: 1fr; }
    #note-detail-col { width: 1fr; }
    #note-detail { padding: 1 2; }

    #map-list-col { width: 32; border-right: solid $panel-lighten-2; }
    #map-list { height: 1fr; }
    #map-tree-col { width: 1fr; }
    #map-tree { height: 1fr; padding: 1 1; }
    #map-help { height: 1; padding: 0 2; }
    .col-title { padding: 1 1 0 1; text-style: bold; }

    /* Dialogs must fit the smallest sane terminal (80x24). Width is relative
       with a cap, and the body is the only part allowed to flex, so the button
       row can never be pushed off the bottom of the screen. */
    .dialog { background: $panel; border: thick $primary; padding: 0 1;
              width: 90%; max-width: 78; height: 90%; max-height: 32; }
    .dialog.small { width: 80%; max-width: 62; height: auto; max-height: 90%; }
    .dialog.wide { max-width: 96; }
    /* height in Textual is the OUTER box: a height of 1 plus any padding
       leaves the content zero rows and the text renders as nothing. So the
       title reserves 2 rows (text + blank) instead of 1 row + padding. */
    .dialog .dlg-title { text-style: bold; color: $text; height: 2; padding: 0; }
    .dialog .dlg-detail { color: $text-muted; height: auto; padding-bottom: 1; }
    .dlg-body { height: 1fr; }
    .dialog.small .dlg-body { height: auto; max-height: 16; }
    .dialog .dlg-body Label { color: $text-muted; height: 1; }
    .dialog .row { height: auto; }
    .dialog .row Vertical { width: 1fr; height: auto; }
    .ta-small { height: 5; }
    .ta-big { height: 8; }
    .btns { height: auto; min-height: 3; align-horizontal: right; }
    .btns Button { margin-left: 2; min-width: 10; }
    .err { color: $error; height: auto; }
    .dlg-hint { color: $text-muted; height: 1; }
    .help-h { text-style: bold; color: $accent; height: 2; padding: 1 0 0 0; }
    .help-row { height: 1; padding-left: 2; }
    ModalScreen { align: center middle; }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("1", "tab('today')", "Today"),
        Binding("2", "tab('tasks')", "Tasks"),
        Binding("3", "tab('sched')", "Schedule"),
        Binding("4", "tab('notes')", "Notes"),
        Binding("5", "tab('maps')", "Maps"),
        Binding("a", "add", "Add"),
        Binding("e", "edit", "Edit"),
        Binding("d", "toggle_done", "Done"),
        Binding("x", "delete", "Delete"),
        Binding("r", "report", "Report"),
        Binding("A", "add_action", "Action item", show=False),
        Binding("s", "add_sibling", "Sibling", show=False),
        Binding("n", "new_map", "New map", show=False),
        Binding("left_square_bracket", "sched_shift(-1)", "Previous", show=False),
        Binding("right_square_bracket", "sched_shift(1)", "Next", show=False),
        Binding("t", "sched_today", "Today", show=False),
        Binding("w", "sched_toggle", "Day/week", show=False),
        Binding("c", "sched_cancel", "Cancel session", show=False),
        Binding("slash", "focus_search", "Search", show=False),
        Binding("f5", "reload", "Refresh", show=False),
        Binding("question_mark", "help", "Help", show=False),
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with TabbedContent(initial="today", id="tabs"):
            with TabPane("Today", id="today"):
                yield TodayPane()
            with TabPane("Tasks", id="tasks"):
                yield TasksPane()
            with TabPane("Schedule", id="sched"):
                yield SchedulePane()
            with TabPane("Notes", id="notes"):
                yield NotesPane()
            with TabPane("Mindmaps", id="maps"):
                yield MapsPane()
        yield Footer()

    # ---------------------------------------------------------- helpers

    @property
    def active_tab(self) -> str:
        return self.query_one("#tabs", TabbedContent).active

    def action_tab(self, name: str) -> None:
        self.query_one("#tabs", TabbedContent).active = name

    def action_reload(self) -> None:
        self.query_one(TodayPane).reload()
        self.query_one(TasksPane).reload()
        self.query_one(SchedulePane).reload()
        self.query_one(NotesPane).reload()
        self.query_one(MapsPane).reload(keep_map=self.query_one(MapsPane).current_map())

    def _after_change(self, changed: bool = True) -> None:
        if changed:
            self.action_reload()

    @on(TabbedContent.TabActivated)
    def _tab_changed(self) -> None:
        if self.active_tab == "today":
            self.query_one(TodayPane).reload()
        elif self.active_tab == "sched":
            self.query_one(SchedulePane).reload()

    # ----------------------------------------------------------- actions

    def action_add(self) -> None:
        tab = self.active_tab
        if tab == "sched":
            self.push_screen(ScheduleEdit(), self._after_change)
        elif tab == "notes":
            self.push_screen(NoteEdit(), self._after_change)
        elif tab == "maps":
            pane = self.query_one(MapsPane)
            mid, parent = pane.current_map(), pane.current_node()
            if not mid:
                self.action_new_map()
                return

            def done(res):
                if res:
                    db.add_node(mid, parent, res[0], res[1])
                    pane.reload_tree()
                    self.query_one(TodayPane).reload()
            self.push_screen(NodeEdit("New child node"), done)
        else:
            self.push_screen(TaskEdit(), self._after_change)

    def action_add_action(self) -> None:
        """Add a task attached to the selected meeting note."""
        if self.active_tab != "notes":
            return
        mid = self.query_one(NotesPane).current_id()
        if mid:
            m = db.get_meeting(mid)
            self.push_screen(TaskEdit(meeting_id=mid,
                                      default_project=m["project"] if m else ""),
                             self._after_change)

    def action_add_sibling(self) -> None:
        if self.active_tab != "maps":
            return
        pane = self.query_one(MapsPane)
        mid, node = pane.current_map(), pane.current_node()
        if not mid or node is None:
            return
        con = db.connect()
        row = con.execute("SELECT parent_id FROM mind_nodes WHERE id=?", (node,)).fetchone()
        con.close()
        parent = row["parent_id"] if row else None

        def done(res):
            if res:
                db.add_node(mid, parent, res[0], res[1])
                pane.reload_tree()
        self.push_screen(NodeEdit("New sibling node"), done)

    def action_new_map(self) -> None:
        def done(title):
            if title:
                mid = db.add_map(title)
                self.query_one(MapsPane).reload(keep_map=mid)
                self.action_tab("maps")
        self.push_screen(TextPrompt("New mindmap", "Cardiac cycle"), done)

    def action_edit(self) -> None:
        tab = self.active_tab
        if tab == "tasks":
            tid = self.query_one(TasksPane).current_id()
            if tid:
                self.push_screen(TaskEdit(tid), self._after_change)
        elif tab == "sched":
            o = self.query_one(SchedulePane).current()
            if o:
                self.push_screen(ScheduleEdit(o["event_id"]), self._after_change)
        elif tab == "notes":
            mid = self.query_one(NotesPane).current_id()
            if mid:
                self.push_screen(NoteEdit(mid), self._after_change)
        elif tab == "maps":
            pane = self.query_one(MapsPane)
            node = pane.current_node()
            if node is None:
                return
            con = db.connect()
            row = con.execute("SELECT text, note FROM mind_nodes WHERE id=?",
                              (node,)).fetchone()
            con.close()
            if not row:
                return

            def done(res):
                if res:
                    db.update_node(node, text=res[0], note=res[1])
                    pane.reload_tree()
                    pane.reload(keep_map=pane.current_map())
            self.push_screen(NodeEdit("Edit node", row["text"], row["note"]), done)

    def action_toggle_done(self) -> None:
        if self.active_tab != "tasks":
            return
        pane = self.query_one(TasksPane)
        tid = pane.current_id()
        if not tid:
            return
        r = db.get_task(tid)
        if r["status"] == "done":
            db.update_task(tid, status="todo")
        else:
            db.complete_task(tid)
        self.action_reload()

    # ------------------------------------------------------ schedule keys

    def _sched(self) -> SchedulePane | None:
        return self.query_one(SchedulePane) if self.active_tab == "sched" else None

    def action_sched_shift(self, n: int) -> None:
        pane = self._sched()
        if pane:
            pane.shift(n)

    def action_sched_today(self) -> None:
        pane = self._sched()
        if pane:
            pane.go_today()

    def action_sched_toggle(self) -> None:
        pane = self._sched()
        if pane:
            pane.toggle_mode()

    def action_sched_cancel(self) -> None:
        """Cancel (or un-cancel) the single selected session."""
        pane = self._sched()
        if not pane:
            return
        o = pane.current()
        if not o:
            return
        if o["skipped"]:
            db.unskip_occurrence(o["event_id"], o["date"])
            pane.reload()
            self.notify(f"{o['title']} is back on "
                        f"{o['date']:%a %d %b}", title="Restored")
            return

        def done(ok):
            if ok:
                db.skip_occurrence(o["event_id"], o["date"])
                pane.reload()
                self.query_one(TodayPane).reload()
        self.push_screen(
            Confirm("Cancel just this session?",
                    f"{o['title']} · {o['date']:%a %d %b} {db.fmt_span(o)}\n"
                    "The rest of the series stays. Press c again to undo.",
                    yes_label="Cancel it"), done)

    def action_delete(self) -> None:
        tab = self.active_tab
        if tab == "sched":
            pane = self.query_one(SchedulePane)
            o = pane.current()
            if not o:
                return
            ev = db.get_event(o["event_id"])

            def done(ok):
                if ok:
                    db.delete_event(o["event_id"])
                    self.action_reload()
            self.push_screen(
                Confirm("Delete this from the schedule?",
                        f"{ev['title']} · {db.fmt_slots(db.event_slots(ev['id']), limit=3)}\n"
                        "Every occurrence goes. To drop one day only, press c."), done)
        elif tab == "tasks":
            tid = self.query_one(TasksPane).current_id()
            if not tid:
                return
            r = db.get_task(tid)

            def done(ok):
                if ok:
                    db.delete_task(tid)
                    self.action_reload()
            self.push_screen(Confirm("Delete this task?", r["title"]), done)
        elif tab == "notes":
            mid = self.query_one(NotesPane).current_id()
            if not mid:
                return
            m = db.get_meeting(mid)

            def done(ok):
                if ok:
                    db.delete_meeting(mid)
                    self.action_reload()
            self.push_screen(Confirm("Delete this meeting note?", m["title"]), done)
        elif tab == "maps":
            pane = self.query_one(MapsPane)
            mid, node = pane.current_map(), pane.current_node()
            if node is None or mid is None:
                return
            root = db.root_node_id(mid)

            def done(ok):
                if not ok:
                    return
                if node == root:
                    db.delete_map(mid)
                    pane.reload()
                else:
                    db.delete_node(node)
                    pane.reload_tree()
            if node == root:
                m = [x for x in db.maps() if x["id"] == mid]
                self.push_screen(
                    Confirm("Delete the whole mindmap?",
                            m[0]["title"] if m else ""), done)
            else:
                self.push_screen(
                    Confirm("Delete this node and its children?"), done)

    def action_report(self) -> None:
        def done(path):
            if path:
                from pathlib import Path
                p = Path(path)
                # The full absolute path overflows a toast; the folder is fixed
                # and known, so the file name is the useful part.
                self.notify(f"{p.name}\nin {p.parent.name}", title="Report saved",
                            timeout=6)
        self.push_screen(ReportDialog(), done)

    def action_focus_search(self) -> None:
        try:
            if self.active_tab == "tasks":
                self.query_one("#f-search", Input).focus()
            elif self.active_tab == "notes":
                self.query_one("#n-search", Input).focus()
        except Exception:
            pass

    def action_help(self) -> None:
        self.push_screen(Help())


def run() -> int:
    db.init()
    AxiomApp().run()
    return 0
