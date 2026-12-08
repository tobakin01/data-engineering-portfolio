"""
Render the logger health table as one self-contained HTML page.

No JavaScript and no internet needed: the file can be opened from a laptop,
a SharePoint folder or an email attachment. Every status is shown as
icon + word + colour, so it still reads in black-and-white print and for
colour-blind readers.
"""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Optional

from health import CRITICAL, GOOD, UNKNOWN, WARNING, LoggerHealth, Thresholds

ICON = {GOOD: "✓", WARNING: "!", CRITICAL: "✕", UNKNOWN: "?"}
WORD = {GOOD: "OK", WARNING: "Warning", CRITICAL: "Action needed", UNKNOWN: "Unknown"}

CSS = """
.viz-root {
  color-scheme: light;
  --page: #f9f9f9; --surface: #ffffff; --ink: #191919; --ink-2: #666666;
  --hairline: #e7e7e7; --border: rgba(11,11,11,0.10);
  --good: #0aac23; --warning: #fbb315; --critical: #dc3c3d; --unknown: #8a8a8a;
  --on-good: #ffffff; --on-warning: #0b0b0b; --on-critical: #ffffff; --on-unknown: #ffffff;
}
@media (prefers-color-scheme: dark) {
  .viz-root {
    color-scheme: dark;
    --page: #0b0b0b; --surface: #191919; --ink: #efefef; --ink-2: #9c9c9c;
    --hairline: #303030; --border: rgba(255,255,255,0.10); --unknown: #6f6f6f;
  }
}
* { box-sizing: border-box; }
body { margin: 0; }
.viz-root {
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  background: var(--page); color: var(--ink); min-height: 100vh;
  padding: 24px clamp(12px, 3vw, 32px) 40px; font-size: 14px; line-height: 1.4;
}
h1 { font-size: 22px; font-weight: 600; margin: 0 0 4px; }
.sub { color: var(--ink-2); margin: 0 0 20px; }

/* stat tiles */
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin-bottom: 20px; }
.tile { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
.tile .label { color: var(--ink-2); display: flex; gap: 6px; align-items: center; }
.tile .value { font-size: 32px; font-weight: 600; margin-top: 2px; }
.tile .note { color: var(--ink-2); font-size: 12px; }

/* status icon + label */
.ic { display: inline-flex; align-items: center; justify-content: center; flex: none;
      width: 18px; height: 18px; border-radius: 50%; font-size: 11px; font-weight: 700; line-height: 1; }
.ic.good { background: var(--good); color: var(--on-good); }
.ic.warning { background: var(--warning); color: var(--on-warning); }
.ic.critical { background: var(--critical); color: var(--on-critical); }
.ic.unknown { background: var(--unknown); color: var(--on-unknown); }
.status { display: flex; gap: 6px; align-items: center; font-weight: 600; }
.detail { color: var(--ink-2); font-size: 12.5px; margin-top: 2px; overflow-wrap: anywhere; }

/* table */
.table-wrap { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
table.loggers { width: 100%; border-collapse: collapse; }
table.loggers > thead > tr > th { text-align: left; font-weight: 600; color: var(--ink-2); font-size: 12px;
                   padding: 10px 12px; border-bottom: 1px solid var(--hairline); }
table.loggers > tbody > tr > td { vertical-align: top; padding: 12px; border-bottom: 1px solid var(--hairline); }
table.loggers > tbody > tr:last-child > td { border-bottom: 0; }
table.loggers > tbody > tr > td:first-child { border-left: 4px solid transparent; }
table.loggers > tbody > tr.lvl-critical > td:first-child { border-left-color: var(--critical); }
table.loggers > tbody > tr.lvl-warning > td:first-child { border-left-color: var(--warning); }
table.loggers > tbody > tr.lvl-unknown > td:first-child { border-left-color: var(--unknown); }
.id { font-weight: 700; font-size: 15px; }
.tag { display: inline-block; font-size: 11px; color: var(--ink-2); border: 1px solid var(--border);
       border-radius: 4px; padding: 0 4px; margin-left: 4px; font-weight: 400; }

/* disk meter: fill = used space, track = lighter step of the same colour */
.meter { height: 8px; border-radius: 4px; margin: 6px 0 2px; max-width: 220px; }
.meter > span { display: block; height: 100%; border-radius: 4px; }
.meter.good { background: color-mix(in srgb, var(--good) 22%, var(--surface)); }
.meter.good > span { background: var(--good); }
.meter.warning { background: color-mix(in srgb, var(--warning) 25%, var(--surface)); }
.meter.warning > span { background: var(--warning); }
.meter.critical { background: color-mix(in srgb, var(--critical) 22%, var(--surface)); }
.meter.critical > span { background: var(--critical); }
.meter.unknown { background: var(--hairline); }

details { margin-top: 6px; }
summary { cursor: pointer; color: var(--ink-2); font-size: 12.5px; }
table.cal { border-collapse: collapse; margin-top: 6px; font-size: 12.5px; font-variant-numeric: tabular-nums; }
table.cal th, table.cal td { padding: 3px 10px 3px 0; text-align: left; border: 0; white-space: nowrap; }
table.cal th { color: var(--ink-2); font-weight: 600; }
.errors { color: var(--ink-2); font-size: 12px; margin: 6px 0 0; padding-left: 16px; }
footer { color: var(--ink-2); font-size: 12px; margin-top: 16px; }

/* phones: each logger becomes a card */
@media (max-width: 860px) {
  table.loggers > thead { display: none; }
  table.loggers, table.loggers > tbody, table.loggers > tbody > tr, table.loggers > tbody > tr > td { display: block; width: 100%; }
  table.loggers > tbody > tr { border-bottom: 1px solid var(--hairline); border-left: 4px solid transparent; }
  tr.lvl-critical { border-left-color: var(--critical) !important; }
  tr.lvl-warning { border-left-color: var(--warning) !important; }
  tr.lvl-unknown { border-left-color: var(--unknown) !important; }
  table.loggers > tbody > tr > td { border: 0 !important; padding: 6px 12px; }
  table.loggers > tbody > tr > td[data-label]::before { content: attr(data-label); display: block; font-size: 11px; color: var(--ink-2); }
}
@media print { .viz-root { background: #fff; } details { display: none; } }
"""


def _icon(level: str) -> str:
    return f'<span class="ic {level}" role="img" aria-label="{WORD[level]}">{ICON[level]}</span>'


def _status(check) -> str:
    detail = f'<div class="detail">{escape(check.detail)}</div>' if check.detail else ""
    return f'<div class="status">{_icon(check.level)}<span>{escape(check.label)}</span></div>{detail}'


def _tile(label: str, value: int, level: Optional[str], note: str = "") -> str:
    icon = _icon(level) if level else ""
    note_html = f'<div class="note">{escape(note)}</div>' if note else ""
    return (
        f'<div class="tile"><div class="label">{icon}<span>{escape(label)}</span></div>'
        f'<div class="value">{value}</div>{note_html}</div>'
    )


def _logger_cell(h: LoggerHealth) -> str:
    parts = [f'<div class="id">{escape(h.logger_id)}']
    if not h.in_register:
        parts.append('<span class="tag">not in register</span>')
    parts.append("</div>")
    if h.site:
        parts.append(f"<div>{escape(h.site)}</div>")
    if h.notes:
        parts.append(f'<div class="detail">{escape(h.notes)}</div>')
    if h.agent_errors:
        items = "".join(f"<li>{escape(e)}</li>" for e in h.agent_errors)
        parts.append(f'<details><summary>Agent reported {len(h.agent_errors)} problem(s)</summary><ul class="errors">{items}</ul></details>')
    return "".join(parts)


def _disk_cell(h: LoggerHealth) -> str:
    html = _status(h.disk)
    if h.disk_used_fraction is not None:
        pct = max(0.0, min(1.0, h.disk_used_fraction)) * 100
        label = f"{pct:.0f}% of disk used"
        meter = f'<div class="meter {h.disk.level}" role="img" aria-label="{label}"><span style="width:{pct:.1f}%"></span></div>'
        # put the meter between the label and the detail line
        head, _, tail = html.partition('<div class="detail">')
        html = head + meter + ('<div class="detail">' + tail if tail else "")
    return html


def _cal_cell(h: LoggerHealth) -> str:
    html = _status(h.calibration)
    if h.cal_rows:
        rows = "".join(
            f"<tr><td>{_icon(r.level)}</td><td>{escape(r.channel or '-')}</td><td>{escape(r.equipment)}</td>"
            f"<td>{r.due:%d/%m/%y}</td><td>{str(-r.days_left) + ' overdue' if r.days_left < 0 else r.days_left}</td></tr>"
            for r in h.cal_rows
        )
        html += (
            f"<details><summary>Show {len(h.cal_rows)} channels</summary>"
            '<table class="cal"><thead><tr><th></th><th>Channel</th><th>Equipment</th><th>Due</th><th>Days</th></tr></thead>'
            f"<tbody>{rows}</tbody></table></details>"
        )
    return html


def render(loggers: list, generated: datetime, t: Thresholds, refresh_seconds: Optional[int] = None) -> str:
    n = len(loggers)
    offline = sum(h.online.level == CRITICAL for h in loggers)
    no_report = sum(h.online.level == UNKNOWN for h in loggers)
    not_storing = sum(h.storing.level == CRITICAL for h in loggers)
    low_disk = sum(h.disk.level in (WARNING, CRITICAL) for h in loggers)
    disk_critical = sum(h.disk.level == CRITICAL for h in loggers)
    cal_due = sum(h.calibration.level in (WARNING, CRITICAL) for h in loggers)
    cal_overdue = sum(h.calibration.level == CRITICAL for h in loggers)

    def lvl(count: int, bad: str = CRITICAL) -> str:
        return bad if count else GOOD

    tiles = "".join(
        [
            _tile("Loggers", n, None, f"{no_report} not reporting yet" if no_report else "all reporting"),
            _tile("Offline", offline, lvl(offline)),
            _tile("Not storing", not_storing, lvl(not_storing)),
            _tile("Low disk space", low_disk, lvl(low_disk, CRITICAL if disk_critical else WARNING),
                  f"{disk_critical} critical" if disk_critical else ""),
            _tile(f"Calibration due ≤ {t.cal_warning_days} days", cal_due, lvl(cal_due, CRITICAL if cal_overdue else WARNING),
                  f"{cal_overdue} logger(s) overdue" if cal_overdue else ""),
        ]
    )

    rows = []
    for h in loggers:
        rows.append(
            f'<tr class="lvl-{h.overall}">'
            f"<td>{_logger_cell(h)}</td>"
            f'<td data-label="Online">{_status(h.online)}</td>'
            f'<td data-label="Dewesoft storing">{_status(h.storing)}</td>'
            f'<td data-label="Disk space">{_disk_cell(h)}</td>'
            f'<td data-label="Calibration">{_cal_cell(h)}</td>'
            "</tr>"
        )
    body_rows = "".join(rows) or '<tr><td colspan="5">No loggers found. Check the status folder and loggers.csv.</td></tr>'

    refresh = f'<meta http-equiv="refresh" content="{int(refresh_seconds)}">' if refresh_seconds else ""
    refresh_note = f" · page refreshes every {int(refresh_seconds) // 60} min" if refresh_seconds else ""
    stamp = generated.astimezone().strftime("%a %d %b %Y %H:%M")

    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{refresh}
<title>Data logger health</title>
<style>{CSS}</style>
</head>
<body>
<main class="viz-root">
<h1>Data logger health</h1>
<p class="sub">Generated {stamp}{refresh_note}</p>
<section class="tiles" aria-label="Summary">{tiles}</section>
<div class="table-wrap">
<table class="loggers">
<thead><tr><th>Logger</th><th>Online</th><th>Dewesoft storing</th><th>Disk space</th><th>Calibration</th></tr></thead>
<tbody>{body_rows}</tbody>
</table>
</div>
<footer>
Online = report received in the last {t.offline_after_minutes:.0f} min.
Storing = Dewesoft running and its data file grew recently.
Disk: warning below {t.disk_warning_pct:.0f}% or {t.disk_warning_days:.0f} days left, action below {t.disk_critical_pct:.0f}% or {t.disk_critical_days:.0f} days.
Calibration dates are read from channel descriptions written as "Equipment _ DD/MM/YY".
</footer>
</main>
</body>
</html>
"""
