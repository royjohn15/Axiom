"""Modal dialogs: task editor, meeting-note editor, node editor, report builder."""

from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static, TextArea

from .. import db

PRIORITY_OPTIONS = [("None", 0), ("Low", 1), ("Medium", 2), ("High", 3)]
STATUS_OPTIONS = [("To do", "todo"), ("In progress", "doing"),
                  ("Done", "done"), ("Cancelled", "cancelled")]
RECUR_OPTIONS = [("Never", ""), ("Daily", "daily"), ("Weekdays", "weekdays"),
                 ("Weekly", "weekly"), ("Monthly", "monthly")]


class Confirm(ModalScreen[bool]):
    """Yes/no gate for destructive actions."""

    BINDINGS = [("escape", "no", "Cancel"), ("y", "yes", "Yes")]

    def __init__(self, question: str, detail: str = "", yes_label: str = "Delete"):
        super().__init__()
        self.question = question
        self.detail = detail
        self.yes_label = yes_label

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small"):
            yield Label(self.question, classes="dlg-title")
            if self.detail:
                yield Static(self.detail, classes="dlg-detail")
            with Horizontal(classes="btns"):
                yield Button(self.yes_label, variant="error", id="yes")
                yield Button("Keep", id="no")

    @on(Button.Pressed, "#yes")
    def _yes(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#no")
    def _no(self) -> None:
        self.dismiss(False)

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)


class Help(ModalScreen[None]):
    """Grouped key reference — a toast is the wrong shape for this much text."""

    BINDINGS = [("escape", "close", "Close"), ("question_mark", "close", "Close"),
                ("q", "close", "Close")]

    SECTIONS = [
        ("Move around", [
            ("1 … 5", "Today · Tasks · Schedule · Notes · Mindmaps"),
            ("/", "jump to the search box"),
            ("F5", "refresh"),
            ("q", "quit"),
        ]),
        ("Tasks", [
            ("a", "add a task"),
            ("e", "edit the selected task"),
            ("d", "toggle done"),
            ("x", "delete"),
        ]),
        ("Schedule", [
            ("a / e", "add · edit a class or meeting"),
            ("[ ]", "previous · next week (or day)"),
            ("t", "jump back to today"),
            ("w", "switch between day and week"),
            ("c", "cancel just this session (again to undo)"),
            ("x", "delete the whole series"),
        ]),
        ("Meeting notes", [
            ("a", "new note"),
            ("A", "add an action item to this note"),
            ("e / x", "edit · delete"),
        ]),
        ("Mindmaps", [
            ("n", "new mindmap"),
            ("a", "add a child node"),
            ("s", "add a sibling node"),
            ("e / x", "edit · delete node"),
        ]),
        ("Reports & dialogs", [
            ("r", "generate an HTML report"),
            ("Enter", "save / generate"),
            ("Ctrl+S", "save from a multi-line box"),
            ("Esc", "cancel"),
        ]),
    ]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Keyboard reference", classes="dlg-title")
            with VerticalScroll(classes="dlg-body"):
                for heading, rows in self.SECTIONS:
                    yield Static(heading, classes="help-h")
                    for keys, what in rows:
                        yield Static(f"[b]{keys:<10}[/b] [dim]{what}[/dim]",
                                     classes="help-row")
            yield Static("Esc to close", classes="dlg-hint")

    def action_close(self) -> None:
        self.dismiss(None)


class TaskEdit(ModalScreen[bool]):
    """Create or edit a task. Dismisses True when something was saved."""

    BINDINGS = [("escape", "cancel", "Cancel"), ("ctrl+s", "save", "Save")]

    def __init__(self, task_id: int | None = None, meeting_id: int | None = None,
                 default_project: str = ""):
        super().__init__()
        self.task_id = task_id
        self.meeting_id = meeting_id
        self.row = db.get_task(task_id) if task_id else None
        self.default_project = default_project

    def compose(self) -> ComposeResult:
        r = self.row
        with Vertical(classes="dialog"):
            yield Label("Edit task" if r else "New task", classes="dlg-title")
            with VerticalScroll(classes="dlg-body"):
                yield Label("Title")
                yield Input(value=r["title"] if r else "",
                            placeholder="What needs doing?", id="title")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("Project")
                        yield Input(value=(r["project"] if r else self.default_project),
                                    placeholder="optional", id="project")
                    with Vertical():
                        yield Label("Tags")
                        yield Input(
                            value=", ".join(db.task_tags(self.task_id)) if r else "",
                            placeholder="teaching, urgent", id="tags")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("Due")
                        yield Input(value=(r["due_at"] or "") if r else "",
                                    placeholder="tomorrow, +3d, 2026-09-01 14:30",
                                    id="due")
                    with Vertical():
                        yield Label("Remind at")
                        yield Input(value=(r["remind_at"] or "") if r else "",
                                    placeholder="defaults to the due time", id="remind")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("Priority")
                        yield Select(PRIORITY_OPTIONS, value=r["priority"] if r else 0,
                                     allow_blank=False, id="priority")
                    with Vertical():
                        yield Label("Status")
                        yield Select(STATUS_OPTIONS, value=r["status"] if r else "todo",
                                     allow_blank=False, id="status")
                    with Vertical():
                        yield Label("Repeat")
                        yield Select(RECUR_OPTIONS, value=(r["recur"] or "") if r else "",
                                     allow_blank=False, id="recur")
                yield Label("Notes")
                yield TextArea(r["notes"] if r else "", id="notes", classes="ta-small")
            yield Static("", id="err", classes="err")
            yield Static("Enter save · Esc cancel · Tab next field",
                         classes="dlg-hint")
            with Horizontal(classes="btns"):
                yield Button("Save", variant="primary", id="save")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#title", Input).focus()

    def _fail(self, msg: str) -> None:
        self.query_one("#err", Static).update(msg)

    @on(Input.Submitted)
    @on(Button.Pressed, "#save")
    def action_save(self) -> None:
        title = self.query_one("#title", Input).value.strip()
        if not title:
            self._fail("A title is required.")
            return
        due = self.query_one("#due", Input).value.strip()
        remind = self.query_one("#remind", Input).value.strip()
        for label, val in (("Due", due), ("Remind", remind)):
            if val:
                try:
                    db.parse_when(val)
                except ValueError as exc:
                    self._fail(f"{label}: {exc}")
                    return
        tags = [t for t in self.query_one("#tags", Input).value.replace(",", " ").split()]
        fields = dict(
            title=title,
            notes=self.query_one("#notes", TextArea).text,
            project=self.query_one("#project", Input).value.strip(),
            priority=int(self.query_one("#priority", Select).value),
            recur=str(self.query_one("#recur", Select).value or ""),
        )
        status = str(self.query_one("#status", Select).value)
        if self.task_id:
            db.update_task(self.task_id, status=status, due=due or None,
                           remind=remind or None, tags=tags, **fields)
        else:
            db.add_task(fields["title"], notes=fields["notes"], project=fields["project"],
                        priority=fields["priority"], due=due or None,
                        remind=remind or None, tags=tags, recur=fields["recur"],
                        meeting_id=self.meeting_id)
        self.dismiss(True)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(False)


class NoteEdit(ModalScreen[bool]):
    """Create or edit a meeting note."""

    BINDINGS = [("escape", "cancel", "Cancel"), ("ctrl+s", "save", "Save")]

    def __init__(self, meeting_id: int | None = None):
        super().__init__()
        self.meeting_id = meeting_id
        self.row = db.get_meeting(meeting_id) if meeting_id else None

    def compose(self) -> ComposeResult:
        r = self.row
        with Vertical(classes="dialog wide"):
            yield Label("Edit meeting note" if r else "New meeting note",
                        classes="dlg-title")
            with VerticalScroll(classes="dlg-body"):
                yield Label("Title")
                yield Input(value=r["title"] if r else "",
                            placeholder="Curriculum committee", id="title")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("Date")
                        yield Input(value=(r["meeting_date"] if r else "today"),
                                    placeholder="today, 2026-09-01 15:00", id="date")
                    with Vertical():
                        yield Label("Project")
                        yield Input(value=r["project"] if r else "", id="project")
                yield Label("Attendees")
                yield Input(value=r["attendees"] if r else "",
                            placeholder="Roy John", id="attendees")
                yield Label("Notes")
                yield TextArea(r["body"] if r else "", id="body", classes="ta-big")
            yield Static("", id="err", classes="err")
            yield Static("Enter save · Ctrl+S save from the notes box · Esc cancel",
                         classes="dlg-hint")
            with Horizontal(classes="btns"):
                yield Button("Save", variant="primary", id="save")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#title", Input).focus()

    @on(Input.Submitted)
    @on(Button.Pressed, "#save")
    def action_save(self) -> None:
        title = self.query_one("#title", Input).value.strip()
        if not title:
            self.query_one("#err", Static).update("A title is required.")
            return
        when = self.query_one("#date", Input).value.strip() or "today"
        try:
            db.parse_when(when)
        except ValueError as exc:
            self.query_one("#err", Static).update(str(exc))
            return
        body = self.query_one("#body", TextArea).text
        attendees = self.query_one("#attendees", Input).value.strip()
        project = self.query_one("#project", Input).value.strip()
        if self.meeting_id:
            db.update_meeting(self.meeting_id, title=title, meeting_date=when,
                              attendees=attendees, body=body, project=project)
        else:
            db.add_meeting(title, meeting_date=when, attendees=attendees,
                           body=body, project=project)
        self.dismiss(True)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(False)


KIND_OPTIONS = [("Class", "class"), ("Meeting", "meeting"), ("Other", "event")]
EVERY_OPTIONS = [("Every week", 1), ("Every 2 weeks", 2), ("Every 3 weeks", 3),
                 ("Every 4 weeks", 4)]
REMIND_OPTIONS = [("No reminder", -1), ("At the start", 0), ("5 min before", 5),
                  ("10 min before", 10), ("15 min before", 15),
                  ("30 min before", 30), ("1 hour before", 60)]


class ScheduleEdit(ModalScreen[bool]):
    """Create or edit a class / recurring meeting / one-off.

    The whole timetable is one text field on purpose: "mon 9-10, tue 8-9" is
    faster to type than any grid of day checkboxes, and it's the same syntax the
    CLI takes, so there's only one thing to learn.
    """

    BINDINGS = [("escape", "cancel", "Cancel"), ("ctrl+s", "save", "Save")]

    def __init__(self, event_id: int | None = None, kind: str = "class"):
        super().__init__()
        self.event_id = event_id
        self.row = db.get_event(event_id) if event_id else None
        self.kind0 = self.row["kind"] if self.row else kind

    def compose(self) -> ComposeResult:
        r = self.row
        spec = db.slots_spec(db.event_slots(self.event_id)) if r else ""
        with Vertical(classes="dialog"):
            yield Label("Edit schedule entry" if r else "New schedule entry",
                        classes="dlg-title")
            with VerticalScroll(classes="dlg-body"):
                yield Label("Title")
                yield Input(value=r["title"] if r else "",
                            placeholder="Physiology", id="title")
                yield Label("When")
                yield Input(value=spec, id="when",
                            placeholder="mon 9-10, tue 8-9")
                yield Static("Group days: mon/wed 9-10 · One-off: 2026-09-01 15:00-16:00",
                             classes="dlg-hint")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("Kind")
                        yield Select(KIND_OPTIONS, value=self.kind0,
                                     allow_blank=False, id="kind")
                    with Vertical():
                        yield Label("Where")
                        yield Input(value=r["location"] if r else "",
                                    placeholder="LT 2", id="where")
                    with Vertical():
                        yield Label("Project")
                        yield Input(value=r["project"] if r else "",
                                    placeholder="optional", id="project")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("Runs from")
                        yield Input(value=(r["starts_on"] or "") if r else "",
                                    placeholder="term start", id="starts")
                    with Vertical():
                        yield Label("Runs until")
                        yield Input(value=(r["ends_on"] or "") if r else "",
                                    placeholder="term end", id="ends")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("Repeat")
                        yield Select(EVERY_OPTIONS,
                                     value=(r["interval_weeks"] or 1) if r else 1,
                                     allow_blank=False, id="every")
                    with Vertical():
                        yield Label("Remind me")
                        yield Select(REMIND_OPTIONS,
                                     value=self._remind_value(r), allow_blank=False,
                                     id="remind")
                yield Label("Notes")
                yield TextArea(r["notes"] if r else "", id="notes", classes="ta-small")
            yield Static("", id="err", classes="err")
            yield Static("Enter save · Esc cancel · Tab next field", classes="dlg-hint")
            with Horizontal(classes="btns"):
                yield Button("Save", variant="primary", id="save")
                yield Button("Cancel", id="cancel")

    @staticmethod
    def _remind_value(r) -> int:
        if not r:
            return 10
        allowed = [v for _, v in REMIND_OPTIONS]
        return r["remind_min"] if r["remind_min"] in allowed else 10

    def on_mount(self) -> None:
        self.query_one("#title", Input).focus()

    def _fail(self, msg: str) -> None:
        self.query_one("#err", Static).update(msg)

    @on(Input.Submitted)
    @on(Button.Pressed, "#save")
    def action_save(self) -> None:
        title = self.query_one("#title", Input).value.strip()
        if not title:
            self._fail("A title is required.")
            return
        try:
            slots = db.parse_slots(self.query_one("#when", Input).value)
        except ValueError as exc:
            self._fail(f"When: {exc}")
            return
        if not slots:
            self._fail("When: say what days and times, e.g. mon 9-10, tue 8-9")
            return
        starts = self.query_one("#starts", Input).value.strip()
        ends = self.query_one("#ends", Input).value.strip()
        for label, val in (("Runs from", starts), ("Runs until", ends)):
            if val:
                try:
                    db.parse_when(val)
                except ValueError as exc:
                    self._fail(f"{label}: {exc}")
                    return
        fields = dict(
            title=title, kind=str(self.query_one("#kind", Select).value),
            location=self.query_one("#where", Input).value.strip(),
            project=self.query_one("#project", Input).value.strip(),
            notes=self.query_one("#notes", TextArea).text,
            starts_on=starts or None, ends_on=ends or None,
            interval_weeks=int(self.query_one("#every", Select).value),
            remind_min=int(self.query_one("#remind", Select).value))
        if self.event_id:
            db.update_event(self.event_id, slots=slots, **fields)
        else:
            db.add_event(slots=slots, **fields)
        self.dismiss(True)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(False)


class NodeEdit(ModalScreen[tuple[str, str] | None]):
    """Edit a mindmap node's text plus an optional annotation."""

    BINDINGS = [("escape", "cancel", "Cancel"), ("ctrl+s", "save", "Save")]

    def __init__(self, title: str, text: str = "", note: str = ""):
        super().__init__()
        self.dlg_title = title
        self.text0 = text
        self.note0 = note

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small"):
            yield Label(self.dlg_title, classes="dlg-title")
            with VerticalScroll(classes="dlg-body"):
                yield Label("Text")
                yield Input(value=self.text0, placeholder="Idea", id="text")
                yield Label("Note (optional)")
                yield Input(value=self.note0, placeholder="detail", id="note")
            with Horizontal(classes="btns"):
                yield Button("Save", variant="primary", id="save")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#text", Input).focus()

    @on(Input.Submitted)
    @on(Button.Pressed, "#save")
    def action_save(self) -> None:
        text = self.query_one("#text", Input).value.strip()
        if not text:
            self.dismiss(None)
            return
        self.dismiss((text, self.query_one("#note", Input).value.strip()))

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)


class TextPrompt(ModalScreen[str | None]):
    """Single-line prompt (new mindmap title, search, ...)."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, title: str, placeholder: str = "", value: str = ""):
        super().__init__()
        self.dlg_title = title
        self.placeholder = placeholder
        self.value0 = value

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small"):
            yield Label(self.dlg_title, classes="dlg-title")
            yield Input(value=self.value0, placeholder=self.placeholder, id="v")
            with Horizontal(classes="btns"):
                yield Button("OK", variant="primary", id="ok")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#v", Input).focus()

    @on(Input.Submitted)
    @on(Button.Pressed, "#ok")
    def _ok(self) -> None:
        v = self.query_one("#v", Input).value.strip()
        self.dismiss(v or None)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)


class ReportDialog(ModalScreen[str | None]):
    """Build a filtered, date-ranged HTML report. Returns the written path."""

    BINDINGS = [("escape", "cancel", "Cancel"), ("ctrl+s", "generate_now", "Generate")]

    def action_generate_now(self) -> None:
        self._generate(False)

    RANGE_PRESETS = [("Everything", ""), ("Last 7 days", "7"), ("Last 30 days", "30"),
                     ("Last 90 days", "90"), ("Custom", "custom")]

    def compose(self) -> ComposeResult:
        projects = [("Any project", "")] + [(p, p) for p in db.projects()]
        tags = [("Any tag", "")] + [(t, t) for t in db.all_tags()]
        with Vertical(classes="dialog"):
            yield Label("Generate HTML report", classes="dlg-title")
            with VerticalScroll(classes="dlg-body"):
                yield Label("Date range")
                yield Select(self.RANGE_PRESETS, value="", allow_blank=False, id="preset")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("From")
                        yield Input(placeholder="2026-01-01 or -30d", id="from")
                    with Vertical():
                        yield Label("To")
                        yield Input(placeholder="today", id="to")
                yield Label("Range matches on")
                yield Select([("Any activity", "activity"), ("Due date", "due"),
                              ("Created date", "created"),
                              ("Completed date", "completed")],
                             value="activity", allow_blank=False, id="field")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("Project")
                        yield Select(projects, value="", allow_blank=False, id="project")
                    with Vertical():
                        yield Label("Tag")
                        yield Select(tags, value="", allow_blank=False, id="tag")
                with Horizontal(classes="row"):
                    with Vertical():
                        yield Label("Status")
                        yield Select([("All", ""), ("Open only", "open"),
                                      ("Done only", "done")],
                                     value="", allow_blank=False, id="status")
                    with Vertical():
                        yield Label("Min priority")
                        yield Select([("Any", -1)] + PRIORITY_OPTIONS, value=-1,
                                     allow_blank=False, id="priority")
                yield Label("Search text")
                yield Input(placeholder="optional keyword", id="search")
                yield Label("Report title")
                yield Input(value="Axiom Report", id="title")
            yield Static("", id="err", classes="err")
            yield Static("Enter generate · Esc cancel · Tab next field",
                         classes="dlg-hint")
            with Horizontal(classes="btns"):
                yield Button("Generate", variant="primary", id="gen")
                yield Button("Open", id="genopen")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        # Focus a text input, not the preset Select: Enter on a Select toggles
        # its dropdown, so the dialog would swallow the submit key.
        self.query_one("#from", Input).focus()

    @on(Input.Submitted)
    def _submit(self) -> None:
        self._generate(False)

    @on(Select.Changed, "#preset")
    def _preset(self, ev: Select.Changed) -> None:
        v = str(ev.value or "")
        f, t = self.query_one("#from", Input), self.query_one("#to", Input)
        if v in ("", "custom"):
            if v == "":
                f.value, t.value = "", ""
            return
        f.value, t.value = f"-{v}d", "today"

    def _generate(self, open_after: bool) -> None:
        from .. import report
        f = self.query_one("#from", Input).value.strip()
        t = self.query_one("#to", Input).value.strip()
        for label, val in (("From", f), ("To", t)):
            if val:
                try:
                    _parse_rel(val)
                except ValueError as exc:
                    self.query_one("#err", Static).update(f"{label}: {exc}")
                    return
        status_sel = str(self.query_one("#status", Select).value or "")
        status = (list(db.OPEN_STATUSES) if status_sel == "open"
                  else ["done"] if status_sel == "done" else None)
        pri = int(self.query_one("#priority", Select).value)
        try:
            path = report.generate(
                open_after=open_after,
                title=self.query_one("#title", Input).value.strip() or "Axiom Report",
                date_from=_norm(f), date_to=_norm(t),
                date_field=str(self.query_one("#field", Select).value),
                status=status,
                project=str(self.query_one("#project", Select).value or "") or None,
                tag=str(self.query_one("#tag", Select).value or "") or None,
                priority=None if pri < 0 else pri,
                search=self.query_one("#search", Input).value.strip() or None)
        except Exception as exc:                      # surface, never crash the TUI
            self.query_one("#err", Static).update(f"Report failed: {exc}")
            return
        self.dismiss(str(path))

    @on(Button.Pressed, "#gen")
    def _gen(self) -> None:
        self._generate(False)

    @on(Button.Pressed, "#genopen")
    def _genopen(self) -> None:
        self._generate(True)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)


def _parse_rel(v: str):
    """Allow -30d style look-backs in the report range inputs."""
    v = v.strip()
    if v.startswith("-") and v[1:].rstrip("dwm").isdigit():
        return db.parse_when("+" + v[1:])          # validity check only
    return db.parse_when(v)


def _norm(v: str) -> str | None:
    """Translate a -30d look-back into an absolute date string for the report."""
    from datetime import datetime, timedelta
    v = (v or "").strip()
    if not v:
        return None
    if v.startswith("-") and v[1:].rstrip("dwm").isdigit():
        n = int(v[1:].rstrip("dwm"))
        unit = v[-1]
        delta = {"d": timedelta(days=n), "w": timedelta(weeks=n),
                 "m": timedelta(days=30 * n)}.get(unit, timedelta(days=n))
        return (datetime.now() - delta).strftime("%Y-%m-%d")
    return v
