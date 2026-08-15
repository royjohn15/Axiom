"""Self-contained HTML report generator — no network assets, prints cleanly."""

from __future__ import annotations

import html
import os
import webbrowser
from collections import Counter, defaultdict
from datetime import datetime, timedelta, date
from pathlib import Path

from . import db

# Reference categorical palette, slots 1-4 in documented order (adjacent-safe).
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]
SERIES_DARK = ["#3987e5", "#d95926", "#199e70", "#c98500"]
STATUS_SLOT = {"todo": 0, "doing": 1, "done": 2, "cancelled": 3}
STATUS_LABEL = {"todo": "To do", "doing": "In progress",
                "done": "Done", "cancelled": "Cancelled"}
PRI_LABEL = {0: "None", 1: "Low", 2: "Medium", 3: "High"}


def reports_dir() -> Path:
    """Where reports land by default: ~/Documents/Axiom-Reports."""
    d = Path.home() / "Documents" / "Axiom-Reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def e(s) -> str:
    return html.escape(str(s if s is not None else ""))


def _dt(s):
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------- selection

def gather(date_from=None, date_to=None, date_field="activity", status=None,
           project=None, tag=None, priority=None, search=None) -> dict:
    """Apply non-date filters in SQL, then the date window in Python.

    date_field='activity' keeps a task if it was created, due, or completed
    inside the window — the "what happened in this period" reading.
    """
    rows = db.tasks(status=status, project=project, tag=tag,
                    priority=priority, search=search, order="due")

    # A bound written without a clock time means the whole day: "from" opens at
    # midnight, "to" closes at 23:59:59. Relative words like "today" resolve to a
    # working hour, so testing the parsed time is not enough — check the input.
    def bound(raw, end: bool):
        if not raw:
            return None
        d = db.parse_when(raw)
        if ":" not in str(raw):
            d = (d.replace(hour=23, minute=59, second=59) if end
                 else d.replace(hour=0, minute=0, second=0))
        return d.isoformat(sep=" ")

    lo = bound(date_from, end=False)
    hi = bound(date_to, end=True)

    def in_window(t) -> bool:
        if not lo and not hi:
            return True
        fields = {"due": [t["due_at"]], "created": [t["created_at"]],
                  "completed": [t["completed_at"]],
                  "activity": [t["due_at"], t["created_at"], t["completed_at"]]}
        vals = [v for v in fields.get(date_field, fields["activity"]) if v]
        if not vals:
            # Undated tasks can't fall in or out of a window; keep them only
            # when the window is open-ended on the past side.
            return date_field == "activity" and not lo
        return any((not lo or v >= lo) and (not hi or v <= hi) for v in vals)

    tasks = [t for t in rows if in_window(t)]
    meets = [m for m in db.meetings(search=search, project=project)
             if (not lo or m["meeting_date"] >= lo) and (not hi or m["meeting_date"] <= hi)]
    mm = [m for m in db.maps(search=search)
          if (not lo or m["updated_at"] >= lo) and (not hi or m["updated_at"] <= hi)]

    # A recurring class has no end, so "all data" can't mean "every occurrence
    # ever". With no range the sessions list shows the fortnight ahead; the
    # weekly timetable below it is the range-independent picture.
    evs = db.events(project=project, search=search)
    if lo or hi:
        s_from = date.fromisoformat(lo[:10]) if lo else date.today()
        s_to = date.fromisoformat(hi[:10]) if hi else date.today() + timedelta(days=13)
        sess_note = "in the selected range"
    else:
        s_from, s_to = date.today(), date.today() + timedelta(days=13)
        sess_note = "next 14 days"
    if (s_to - s_from).days > 400:            # keep the expansion bounded
        s_to = s_from + timedelta(days=400)
    sessions = db.occurrences(s_from, s_to, project=project, search=search)

    return {"tasks": tasks, "meetings": meets, "maps": mm,
            "events": evs, "sessions": sessions, "sess_note": sess_note,
            "sess_from": s_from, "sess_to": s_to,
            "lo": lo, "hi": hi, "date_field": date_field}


def summarize(tasks) -> dict:
    nowts = db.now()
    by_status = Counter(t["status"] for t in tasks)
    done = by_status.get("done", 0)
    total = len(tasks)
    open_rows = [t for t in tasks if t["status"] in db.OPEN_STATUSES]
    overdue = [t for t in open_rows if t["due_at"] and t["due_at"] < nowts]
    by_project = Counter(t["project"] or "(no project)" for t in tasks)
    by_priority = Counter(t["priority"] for t in tasks)
    tags = Counter()
    for t in tasks:
        for g in db.task_tags(t["id"]):
            tags[g] += 1
    # completion lead time, for tasks that had a due date and got done
    leads = []
    for t in tasks:
        if t["status"] == "done" and t["completed_at"] and t["due_at"]:
            c_, d_ = _dt(t["completed_at"]), _dt(t["due_at"])
            if c_ and d_:
                leads.append((c_ - d_).total_seconds() / 86400)
    return {
        "total": total, "done": done, "open": len(open_rows),
        "overdue": len(overdue), "overdue_rows": overdue,
        "rate": (done / total * 100) if total else 0.0,
        "by_status": by_status, "by_project": by_project,
        "by_priority": by_priority, "by_tag": tags,
        "on_time": sum(1 for x in leads if x <= 0), "late": sum(1 for x in leads if x > 0),
        "avg_lead": (sum(leads) / len(leads)) if leads else None,
    }


# ---------------------------------------------------------------- charts

def stacked_status_bar(by_status: Counter, total: int) -> str:
    """One composition bar: 2px surface gaps, direct labels under each segment."""
    if not total:
        return "<p class='empty'>No tasks in range.</p>"
    order = [s for s in ("todo", "doing", "done", "cancelled") if by_status.get(s)]
    W, H = 720, 34
    gap = 2
    segs, x = [], 0.0
    usable = W - gap * max(0, len(order) - 1)
    for s in order:
        w = usable * by_status[s] / total
        segs.append((s, x, w))
        x += w + gap
    parts = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" '
             f'aria-label="Task status composition" preserveAspectRatio="none">']
    for s, x0, w in segs:
        pct = by_status[s] / total * 100
        parts.append(
            f'<rect x="{x0:.1f}" y="0" width="{max(w,1):.1f}" height="{H}" rx="4" '
            f'class="seg s{STATUS_SLOT[s]}"><title>{e(STATUS_LABEL[s])}: '
            f'{by_status[s]} ({pct:.0f}%)</title></rect>')
    parts.append("</svg>")
    legend = ['<ul class="legend">']
    for s, _, _ in segs:
        pct = by_status[s] / total * 100
        legend.append(f'<li><span class="dot s{STATUS_SLOT[s]}"></span>'
                      f'{e(STATUS_LABEL[s])} <b>{by_status[s]}</b> '
                      f'<span class="muted">{pct:.0f}%</span></li>')
    legend.append("</ul>")
    return "".join(parts) + "".join(legend)


def hbars(counts, slot=0, limit=10, unit="task") -> str:
    """Horizontal magnitude bars — one series, so no legend; values direct-labeled."""
    items = counts.most_common(limit)
    if not items:
        return "<p class='empty'>Nothing to show.</p>"
    mx = max(v for _, v in items)
    rows = []
    for label, v in items:
        pct = v / mx * 100
        rows.append(
            f'<div class="bar-row"><span class="bar-label" title="{e(label)}">{e(label)}</span>'
            f'<span class="bar-track"><span class="bar-fill s{slot}" '
            f'style="width:{pct:.1f}%"></span></span>'
            f'<span class="bar-val">{v}</span></div>')
    return f'<div class="bars">{"".join(rows)}</div>'


def trend_chart(tasks, lo, hi) -> str:
    """Created vs completed per day over the window — 2 series, legend + labels."""
    created = defaultdict(int)
    completed = defaultdict(int)
    for t in tasks:
        c = _dt(t["created_at"])
        if c:
            created[c.date()] += 1
        if t["completed_at"]:
            d = _dt(t["completed_at"])
            if d:
                completed[d.date()] += 1
    days = sorted(set(created) | set(completed))
    if not days:
        return "<p class='empty'>No dated activity in range.</p>"
    start, end = days[0], days[-1]
    if (end - start).days > 120:      # collapse long ranges to weeks
        bucket = lambda d: d - timedelta(days=d.weekday())
        unit = "week"
    else:
        bucket = lambda d: d
        unit = "day"
    cb, db_ = Counter(), Counter()
    for d, n in created.items():
        cb[bucket(d)] += n
    for d, n in completed.items():
        db_[bucket(d)] += n
    keys = sorted(set(cb) | set(db_))
    mx = max(max(cb.values(), default=0), max(db_.values(), default=0)) or 1

    W, H, pad = 720, 180, 26
    n = len(keys)
    slot_w = (W - pad * 2) / max(n, 1)
    bw = min(14, max(3, slot_w / 2 - 2))
    parts = [f'<svg viewBox="0 0 {W} {H}" class="chart trend" role="img" '
             f'aria-label="Tasks created and completed per {unit}">']
    for gy in range(0, 5):
        y = pad + (H - pad * 2) * gy / 4
        parts.append(f'<line x1="{pad}" y1="{y:.1f}" x2="{W-pad}" y2="{y:.1f}" class="grid"/>')
        parts.append(f'<text x="{pad-6}" y="{y+4:.1f}" class="axis" text-anchor="end">'
                     f'{int(mx - mx*gy/4)}</text>')
    base = H - pad
    for i, k in enumerate(keys):
        cx = pad + slot_w * (i + 0.5)
        for j, (src, off) in enumerate(((cb, -bw / 2 - 1), (db_, bw / 2 + 1))):
            v = src.get(k, 0)
            if not v:
                continue
            h = (base - pad) * v / mx
            parts.append(
                f'<rect x="{cx+off-bw/2:.1f}" y="{base-h:.1f}" width="{bw:.1f}" '
                f'height="{h:.1f}" rx="4" class="seg s{0 if j==0 else 2}">'
                f'<title>{k:%d %b %Y}: {v} {"created" if j==0 else "completed"}</title></rect>')
    step = max(1, n // 8)
    for i, k in enumerate(keys):
        if i % step == 0 or i == n - 1:
            cx = pad + slot_w * (i + 0.5)
            parts.append(f'<text x="{cx:.1f}" y="{H-6}" class="axis" '
                         f'text-anchor="middle">{k:%d %b}</text>')
    parts.append("</svg>")
    legend = ('<ul class="legend">'
              '<li><span class="dot s0"></span>Created</li>'
              '<li><span class="dot s2"></span>Completed</li></ul>')
    return "".join(parts) + legend


# ----------------------------------------------------------------- pieces

def stat_tiles(s: dict) -> str:
    tiles = [
        ("Total tasks", s["total"], ""),
        ("Open", s["open"], ""),
        ("Completed", s["done"], f"{s['rate']:.0f}% of total"),
        ("Overdue", s["overdue"], "needs attention" if s["overdue"] else "all clear"),
    ]
    out = []
    for label, val, sub in tiles:
        cls = " alert" if label == "Overdue" and val else ""
        out.append(f'<div class="tile{cls}"><div class="tile-n">{val}</div>'
                   f'<div class="tile-l">{e(label)}</div>'
                   f'<div class="tile-s">{e(sub)}</div></div>')
    return f'<div class="tiles">{"".join(out)}</div>'


def task_table(tasks) -> str:
    if not tasks:
        return "<p class='empty'>No tasks match these filters.</p>"
    nowts = db.now()
    rows = []
    for t in tasks:
        tags = db.task_tags(t["id"])
        overdue = (t["status"] in db.OPEN_STATUSES and t["due_at"] and t["due_at"] < nowts)
        rows.append(
            "<tr>"
            f'<td class="num">{t["id"]}</td>'
            f'<td><span class="t-title">{e(t["title"])}</span>'
            + (f'<div class="t-notes">{e(t["notes"])}</div>' if t["notes"] else "")
            + (f'<div class="tags">' +
               "".join(f'<span class="tag">#{e(g)}</span>' for g in tags) + "</div>"
               if tags else "")
            + "</td>"
            f'<td>{e(t["project"])}</td>'
            f'<td><span class="pill p{t["priority"]}">{PRI_LABEL[t["priority"]]}</span></td>'
            f'<td><span class="pill st s{STATUS_SLOT[t["status"]]}">'
            f'{STATUS_LABEL[t["status"]]}</span></td>'
            f'<td class="{"overdue" if overdue else ""}">'
            f'{e(db.fmt_when(t["due_at"]))}{" ⚠" if overdue else ""}</td>'
            f'<td class="muted">{e(db.fmt_when(t["completed_at"]))}</td>'
            "</tr>")
    return (
        '<div class="tbl-wrap"><table class="tbl">'
        "<thead><tr><th>#</th><th>Task</th><th>Project</th><th>Priority</th>"
        "<th>Status</th><th>Due</th><th>Completed</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table></div>')


def meetings_section(meets) -> str:
    if not meets:
        return "<p class='empty'>No meeting notes in range.</p>"
    out = []
    for m in meets:
        actions = db.meeting_actions(m["id"])
        act_html = ""
        if actions:
            lis = "".join(
                f'<li class="{"done" if a["status"]=="done" else ""}">'
                f'{"✓" if a["status"]=="done" else "○"} {e(a["title"])}'
                + (f' <span class="muted">· due {e(db.fmt_when(a["due_at"]))}</span>'
                   if a["due_at"] else "") + "</li>"
                for a in actions)
            act_html = f'<div class="actions"><h4>Action items</h4><ul>{lis}</ul></div>'
        body = e(m["body"]).replace("\n", "<br>")
        out.append(
            f'<article class="note"><header><h3>{e(m["title"])}</h3>'
            f'<span class="meta">{e(db.fmt_when(m["meeting_date"]))}'
            + (f' · {e(m["project"])}' if m["project"] else "") + "</span></header>"
            + (f'<p class="attendees"><b>Attendees:</b> {e(m["attendees"])}</p>'
               if m["attendees"] else "")
            + (f'<div class="body">{body}</div>' if m["body"] else "")
            + act_html + "</article>")
    return "".join(out)


KIND_SLOT = {"class": 0, "meeting": 2, "event": 3}


def timetable_section(evs) -> str:
    """The repeating week — the thing you'd pin above a desk."""
    cols: dict[int, list] = {i: [] for i in range(7)}
    any_weekly = False
    for ev in evs:
        for s in db.event_slots(ev["id"]):
            if s["weekday"] is None:
                continue
            any_weekly = True
            cols[s["weekday"]].append((s["start_time"], s["end_time"], ev))
    if not any_weekly:
        return ""
    out = ['<div class="tt">']
    for wd in range(7):
        items = sorted(cols[wd], key=lambda x: x[0])
        cells = "".join(
            f'<li class="tt-item k{KIND_SLOT.get(ev["kind"], 3)}">'
            f'<span class="tt-time">{e(st)}{"–" + e(en) if en else ""}</span>'
            f'<span class="tt-name">{e(ev["title"])}</span>'
            + (f'<span class="tt-where">{e(ev["location"])}</span>'
               if ev["location"] else "")
            + "</li>"
            for st, en, ev in items) or '<li class="tt-free">—</li>'
        out.append(f'<div class="tt-col"><h4>{db.DAY_ABBR[wd]}</h4>'
                   f'<ul class="tt-list">{cells}</ul></div>')
    out.append("</div>")
    return "".join(out)


def sessions_section(sessions, note: str, limit: int = 300) -> str:
    if not sessions:
        return f"<p class='empty'>No sessions {e(note)}.</p>"
    rows = []
    for o in sessions[:limit]:
        rows.append(
            "<tr>"
            f'<td>{o["date"]:%a %d %b %Y}</td>'
            f'<td class="num">{e(db.fmt_span(o))}</td>'
            f'<td><span class="t-title">{e(o["title"])}</span></td>'
            f'<td>{e(o["location"])}</td>'
            f'<td>{e(o["project"])}</td>'
            f'<td><span class="pill st s{KIND_SLOT.get(o["kind"], 3)}">'
            f'{e("One-off" if o["one_off"] else o["kind"].title())}</span></td>'
            "</tr>")
    more = (f'<p class="muted">Showing the first {limit} of {len(sessions)}.</p>'
            if len(sessions) > limit else "")
    return ('<div class="tbl-wrap"><table class="tbl">'
            "<thead><tr><th>Date</th><th>Time</th><th>What</th><th>Where</th>"
            "<th>Project</th><th>Kind</th></tr></thead>"
            f'<tbody>{"".join(rows)}</tbody></table></div>{more}')


def maps_section(maps) -> str:
    if not maps:
        return "<p class='empty'>No mindmaps in range.</p>"
    out = []
    for m in maps:
        root, kids = db.map_tree(m["id"])
        if not root:
            continue

        def walk(node, depth=0):
            children = kids.get(node["id"], [])
            if not children:
                return ""
            items = []
            for k in children:
                note = (f'<span class="n-note">{e(k["note"])}</span>'
                        if k["note"] else "")
                items.append(f'<li><span class="n-text">{e(k["text"])}</span>{note}'
                             f"{walk(k, depth+1)}</li>")
            return f'<ul class="mm-branch">{"".join(items)}</ul>'

        branches = walk(root)
        # The root node normally carries the map's own name — no point echoing it.
        root_chip = ("" if root["text"].strip() == m["title"].strip()
                     else f'<div class="mm-root">{e(root["text"])}</div>')
        body = branches or '<p class="empty">No branches yet.</p>'
        out.append(
            f'<article class="mindmap"><header><h3>{e(m["title"])}</h3>'
            f'<span class="meta">updated {e(db.fmt_when(m["updated_at"]))}</span></header>'
            f'{root_chip}{body}</article>')
    return "".join(out)


# ------------------------------------------------------------------ CSS

CSS = """
*{box-sizing:border-box}
:root{
  color-scheme:light;
  --bg:#faf9f7; --surface:#fcfcfb; --surface-2:#f2f1ee;
  --ink:#0b0b0b; --ink-2:#52514e; --ink-3:#87857f;
  --line:#e3e1dc; --accent:#4a3aa7;
  --s0:#2a78d6; --s1:#eb6834; --s2:#1baf7a; --s3:#eda100;
  --good:#0ca30c; --warn:#fab219; --crit:#d03b3b;
}
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){
    color-scheme:dark;
    --bg:#141413; --surface:#1a1a19; --surface-2:#232322;
    --ink:#fff; --ink-2:#c3c2b7; --ink-3:#8d8b82;
    --line:#33332f; --accent:#9085e9;
    --s0:#3987e5; --s1:#d95926; --s2:#199e70; --s3:#c98500;
  }
}
:root[data-theme="dark"]{
  color-scheme:dark;
  --bg:#141413; --surface:#1a1a19; --surface-2:#232322;
  --ink:#fff; --ink-2:#c3c2b7; --ink-3:#8d8b82;
  --line:#33332f; --accent:#9085e9;
  --s0:#3987e5; --s1:#d95926; --s2:#199e70; --s3:#c98500;
}
body{margin:0;background:var(--bg);color:var(--ink);
  font:15px/1.55 ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  -webkit-font-smoothing:antialiased}
.wrap{max-width:1040px;margin:0 auto;padding:40px 24px 80px}
header.top{border-bottom:2px solid var(--ink);padding-bottom:18px;margin-bottom:28px}
.brand{font-size:12px;letter-spacing:.18em;text-transform:uppercase;
  color:var(--accent);font-weight:700}
h1{font-size:30px;margin:8px 0 6px;letter-spacing:-.02em;font-weight:650}
.sub{color:var(--ink-2);font-size:14px}
.chips{margin-top:12px;display:flex;flex-wrap:wrap;gap:6px}
.chip{background:var(--surface-2);border:1px solid var(--line);border-radius:999px;
  padding:3px 10px;font-size:12px;color:var(--ink-2)}
.chip b{color:var(--ink)}
h2{font-size:13px;letter-spacing:.14em;text-transform:uppercase;color:var(--ink-3);
  margin:38px 0 14px;font-weight:700}
section{margin-bottom:8px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.tile{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:16px}
.tile.alert{border-color:var(--crit)}
.tile-n{font-size:34px;font-weight:680;letter-spacing:-.03em;
  font-variant-numeric:tabular-nums;line-height:1}
.tile.alert .tile-n{color:var(--crit)}
.tile-l{font-size:13px;color:var(--ink-2);margin-top:6px}
.tile-s{font-size:12px;color:var(--ink-3);margin-top:2px;min-height:1em}
.card{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:18px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.chart{width:100%;height:34px;display:block;overflow:visible}
.chart.trend{height:180px}
.seg{transition:opacity .12s}
.chart:hover .seg{opacity:.55}
.chart .seg:hover{opacity:1}
.s0{fill:var(--s0);background:var(--s0)} .s1{fill:var(--s1);background:var(--s1)}
.s2{fill:var(--s2);background:var(--s2)} .s3{fill:var(--s3);background:var(--s3)}
.grid{stroke:var(--line);stroke-width:1}
.axis{fill:var(--ink-3);font-size:10px}
.legend{list-style:none;display:flex;flex-wrap:wrap;gap:14px;padding:0;margin:12px 0 0;
  font-size:13px;color:var(--ink-2)}
.legend b{color:var(--ink)}
.dot{width:10px;height:10px;border-radius:3px;display:inline-block;margin-right:6px;
  vertical-align:-1px}
.bars{display:flex;flex-direction:column;gap:9px}
.bar-row{display:grid;grid-template-columns:minmax(90px,150px) 1fr 34px;
  align-items:center;gap:10px;font-size:13px}
.bar-label{color:var(--ink-2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bar-track{background:var(--surface-2);border-radius:4px;height:14px;overflow:hidden}
.bar-fill{display:block;height:100%;border-radius:4px;min-width:3px}
.bar-val{text-align:right;font-variant-numeric:tabular-nums;color:var(--ink)}
.tbl-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:12px;
  background:var(--surface)}
.tbl{border-collapse:collapse;width:100%;font-size:13px;min-width:720px}
.tbl th{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);
  color:var(--ink-3);font-size:11px;letter-spacing:.08em;text-transform:uppercase}
.tbl td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
.tbl tr:last-child td{border-bottom:none}
.tbl tbody tr:hover{background:var(--surface-2)}
.num{color:var(--ink-3);font-variant-numeric:tabular-nums}
.t-title{font-weight:550}
.t-notes{color:var(--ink-3);font-size:12px;margin-top:3px;max-width:42ch}
.tags{margin-top:4px;display:flex;gap:4px;flex-wrap:wrap}
.tag{font-size:11px;color:var(--accent);background:var(--surface-2);
  border-radius:4px;padding:1px 5px}
.pill{font-size:11px;padding:2px 8px;border-radius:999px;white-space:nowrap;
  border:1px solid var(--line);color:var(--ink-2)}
.pill.p3{color:var(--crit);border-color:var(--crit)}
.pill.p2{color:var(--ink);border-color:var(--ink-3)}
.pill.st{color:#fff;border:none}
.overdue{color:var(--crit);font-weight:600}
.muted,.tile-s{color:var(--ink-3)}
.empty{color:var(--ink-3);font-style:italic;padding:10px 0}
.note,.mindmap{background:var(--surface);border:1px solid var(--line);
  border-radius:12px;padding:18px;margin-bottom:14px;break-inside:avoid}
.note header,.mindmap header{display:flex;justify-content:space-between;
  align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:8px}
.note h3,.mindmap h3{margin:0;font-size:17px;font-weight:620}
.meta{color:var(--ink-3);font-size:12px}
.attendees{font-size:13px;color:var(--ink-2);margin:6px 0}
.note .body{font-size:14px;color:var(--ink-2);margin:10px 0}
.actions{margin-top:12px;border-top:1px solid var(--line);padding-top:10px}
.actions h4{margin:0 0 6px;font-size:11px;letter-spacing:.1em;text-transform:uppercase;
  color:var(--ink-3)}
.actions ul{list-style:none;padding:0;margin:0;font-size:13px}
.actions li{padding:2px 0}
.actions li.done{color:var(--ink-3);text-decoration:line-through}
.tt{display:grid;grid-template-columns:repeat(7,1fr);gap:8px}
.tt-col{background:var(--surface);border:1px solid var(--line);border-radius:10px;
  padding:10px 8px;min-width:0}
.tt-col h4{margin:0 0 8px;font-size:11px;letter-spacing:.1em;text-transform:uppercase;
  color:var(--ink-3);text-align:center}
.tt-list{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:6px}
.tt-item{border-left:3px solid var(--line);padding:4px 0 4px 7px;font-size:12px;
  display:flex;flex-direction:column;gap:1px;min-width:0}
.tt-item.k0{border-left-color:var(--s0)} .tt-item.k2{border-left-color:var(--s2)}
.tt-item.k3{border-left-color:var(--s3)}
.tt-time{color:var(--ink-3);font-variant-numeric:tabular-nums;font-size:11px}
.tt-name{font-weight:560;overflow-wrap:anywhere}
.tt-where{color:var(--ink-3);font-size:11px;overflow-wrap:anywhere}
.tt-free{color:var(--line);text-align:center;font-size:12px}
@media (max-width:820px){.tt{grid-template-columns:repeat(2,1fr)}}
.mm-root{font-weight:640;font-size:15px;padding:6px 12px;border-radius:8px;
  background:var(--surface-2);display:inline-block;margin-bottom:8px}
.mm-branch{list-style:none;margin:0;padding-left:18px;border-left:2px solid var(--line)}
.mm-branch li{position:relative;padding:3px 0 3px 12px}
.mm-branch li::before{content:"";position:absolute;left:-2px;top:15px;width:10px;
  height:2px;background:var(--line)}
.n-text{font-size:14px}
.n-note{color:var(--ink-3);font-size:12px;margin-left:8px}
footer{margin-top:46px;padding-top:16px;border-top:1px solid var(--line);
  color:var(--ink-3);font-size:12px;display:flex;justify-content:space-between;gap:12px}
@media (max-width:720px){.grid2{grid-template-columns:1fr}}
@media print{
  :root{--bg:#fff;--surface:#fff;--surface-2:#f4f4f2;--ink:#000;--ink-2:#333;
        --ink-3:#666;--line:#ccc}
  body{background:#fff;font-size:11pt}
  .wrap{max-width:none;padding:0}
  @page{margin:14mm 12mm}
  h2{margin-top:20px;page-break-after:avoid}
  .tile,.note,.mindmap,.card,.bar-row,tr,.tt,.tt-col{break-inside:avoid;
    page-break-inside:avoid}
  .tt{gap:4px}
  .tt-col{padding:6px 5px}
  .tbl-wrap{overflow:visible;border:1px solid #ccc}
  .tbl{min-width:0;font-size:9pt}
  .tbl tbody tr:hover{background:none}
  .t-notes{max-width:none}
  section{page-break-inside:auto}
  footer{position:static}
}
"""


def build_html(sel: dict, filters_desc: list[str], title="Axiom Report") -> str:
    tasks, meets, maps_ = sel["tasks"], sel["meetings"], sel["maps"]
    evs, sessions = sel.get("events", []), sel.get("sessions", [])
    s = summarize(tasks)
    gen = datetime.now()

    timetable = timetable_section(evs)
    sched_html = ""
    if evs:
        sched_html = (
            (f'<section><h2>Weekly timetable</h2>{timetable}</section>'
             if timetable else "")
            + f'<section><h2>Sessions <span class="muted">'
              f'({len(sessions)} · {e(sel.get("sess_note", ""))})</span></h2>'
              f'{sessions_section(sessions, sel.get("sess_note", "in this range"))}'
              f'</section>')

    if sel["lo"] or sel["hi"]:
        rng = (f"{db.fmt_when(sel['lo']) if sel['lo'] else 'the beginning'}"
               f" → {db.fmt_when(sel['hi']) if sel['hi'] else 'now'}")
        rng = f"{rng} · matched on {sel['date_field']} date"
    else:
        rng = "All data — no date range applied"

    chips = "".join(f'<span class="chip">{c}</span>' for c in filters_desc) or \
            '<span class="chip">No filters — <b>entire dataset</b></span>'

    extra = []
    if s["avg_lead"] is not None:
        word = "early" if s["avg_lead"] <= 0 else "late"
        extra.append(f'<span class="chip">Avg completion <b>{abs(s["avg_lead"]):.1f}d '
                     f'{word}</b></span>')
    if s["on_time"] or s["late"]:
        extra.append(f'<span class="chip">On time <b>{s["on_time"]}</b> · '
                     f'Late <b>{s["late"]}</b></span>')

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title>
<style>{CSS}</style></head>
<body><div class="wrap">
<header class="top">
  <div class="brand">◆ Axiom</div>
  <h1>{e(title)}</h1>
  <div class="sub">{e(rng)}</div>
  <div class="chips">{chips}{"".join(extra)}</div>
</header>

<section><h2>Summary</h2>{stat_tiles(s)}</section>

<section><h2>Status composition</h2>
  <div class="card">{stacked_status_bar(s["by_status"], s["total"])}</div></section>

<section><h2>Breakdown</h2><div class="grid2">
  <div class="card"><h3 style="margin:0 0 12px;font-size:14px">By project</h3>
    {hbars(s["by_project"], slot=0)}</div>
  <div class="card"><h3 style="margin:0 0 12px;font-size:14px">By tag</h3>
    {hbars(s["by_tag"], slot=2)}</div>
</div></section>

<section><h2>Activity over time</h2>
  <div class="card">{trend_chart(tasks, sel["lo"], sel["hi"])}</div></section>

<section><h2>Tasks <span class="muted">({len(tasks)})</span></h2>
  {task_table(tasks)}</section>

{sched_html}

<section><h2>Meeting notes <span class="muted">({len(meets)})</span></h2>
  {meetings_section(meets)}</section>

<section><h2>Mindmaps <span class="muted">({len(maps_)})</span></h2>
  {maps_section(maps_)}</section>

<footer><span>Generated by Axiom · {gen:%d %B %Y, %H:%M}</span>
<span>{len(tasks)} tasks · {len(evs)} scheduled · {len(meets)} notes ·
{len(maps_)} mindmaps</span></footer>
</div></body></html>"""


def generate(out=None, open_after=False, title="Axiom Report", **kw) -> Path:
    db.init()
    desc = []
    if kw.get("date_from"):
        desc.append(f"From <b>{e(kw['date_from'])}</b>")
    if kw.get("date_to"):
        desc.append(f"To <b>{e(kw['date_to'])}</b>")
    if kw.get("status"):
        v = kw["status"]
        desc.append("Status <b>" + e(v if isinstance(v, str) else ", ".join(v)) + "</b>")
    for key, label in (("project", "Project"), ("tag", "Tag"), ("search", "Search")):
        if kw.get(key):
            desc.append(f"{label} <b>{e(kw[key])}</b>")
    if kw.get("priority") is not None:
        desc.append(f"Priority <b>≥ {PRI_LABEL[int(kw['priority'])]}</b>")

    sel = gather(**kw)
    htm = build_html(sel, desc, title=title)

    if out:
        path = Path(out).expanduser()
    else:
        path = reports_dir() / f"axiom-report-{datetime.now():%Y%m%d-%H%M%S}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(htm, encoding="utf-8")
    if open_after:
        webbrowser.open(path.resolve().as_uri())
    return path
