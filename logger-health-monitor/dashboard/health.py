"""
Turn one logger's status report into four checks, each good / warning /
critical / unknown:

    Online      - is the heartbeat recent?
    Storing     - is Dewesoft writing data?
    Disk space  - how much is left, and how many days at the current rate?
    Calibration - are any channel calibrations overdue or due soon?

All thresholds live in `Thresholds`, so they are changed in one place.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from calibration import SetupParseResult

GOOD, WARNING, CRITICAL, UNKNOWN = "good", "warning", "critical", "unknown"
# Worst first when sorting. Unknown sits between warning and good: it needs a
# look, but it is not a confirmed fault.
SEVERITY = {CRITICAL: 3, WARNING: 2, UNKNOWN: 1, GOOD: 0}


@dataclass
class Thresholds:
    offline_after_minutes: float = 45  # agent runs every 15 min; allow for sync delay
    disk_warning_pct: float = 20
    disk_critical_pct: float = 10
    disk_warning_days: float = 30  # enough notice to plan a site visit
    disk_critical_days: float = 7
    cal_warning_days: int = 90  # "due within the next 3 months"


@dataclass
class Check:
    level: str
    label: str  # short, e.g. "Online"
    detail: str = ""  # one line of context


@dataclass
class CalRow:
    channel: str
    equipment: str
    due: date
    days_left: int
    level: str


@dataclass
class LoggerHealth:
    logger_id: str
    site: str = ""
    notes: str = ""
    online: Check = None
    storing: Check = None
    disk: Check = None
    calibration: Check = None
    cal_rows: list = field(default_factory=list)
    agent_errors: list = field(default_factory=list)
    last_report: Optional[datetime] = None
    disk_used_fraction: Optional[float] = None
    disk_free_bytes: Optional[int] = None
    disk_days_left: Optional[float] = None
    in_register: bool = True
    info: dict = field(default_factory=dict)  # extra facts for the detail panel

    @property
    def checks(self) -> list:
        return [self.online, self.storing, self.disk, self.calibration]

    @property
    def overall(self) -> str:
        return max((c.level for c in self.checks), key=SEVERITY.get)


# --------------------------------------------------------------------------- formatting helpers


def parse_utc(text: Optional[str]) -> Optional[datetime]:
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def ago(then: datetime, now: datetime) -> str:
    minutes = max(0, (now - then).total_seconds() / 60)
    if minutes < 1.5:
        return "just now"
    if minutes < 90:
        return f"{minutes:.0f} min ago"
    if minutes < 48 * 60:
        return f"{minutes / 60:.0f} h ago"
    return f"{minutes / 1440:.0f} days ago"


def gb(n_bytes: float) -> str:
    value = n_bytes / 1024**3  # GiB, to match what Windows Explorer shows as "GB"
    return f"{value:.1f} GB" if value < 100 else f"{value:.0f} GB"


def local_stamp(when: datetime) -> str:
    return when.astimezone().strftime("%d/%m %H:%M")


# --------------------------------------------------------------------------- the four checks


def check_online(report: Optional[dict], read_error: Optional[str], now: datetime, t: Thresholds):
    if read_error:
        return Check(UNKNOWN, "Unreadable", read_error), None
    if report is None:
        return Check(UNKNOWN, "No report yet", "Agent not installed, or the folder is not syncing"), None
    reported = parse_utc(report.get("reported_at_utc"))
    if reported is None:
        return Check(UNKNOWN, "Unreadable", "Report has no valid timestamp"), None
    if now - reported <= timedelta(minutes=t.offline_after_minutes):
        return Check(GOOD, "Online", f"Reported {ago(reported, now)}"), reported
    return Check(CRITICAL, "Offline", f"Last report {ago(reported, now)} ({local_stamp(reported)})"), reported


def check_storing(report: Optional[dict], online: Check, now: datetime):
    if report is None:
        return Check(UNKNOWN, "Unknown", "")
    s = report.get("storing") or {}
    status = s.get("status", "unknown")
    if online.level != GOOD:
        # A stale "storing" must not show green: we don't know what happened since.
        last_known = {"storing": "storing", "stopped": "not storing"}.get(status, "unknown")
        return Check(UNKNOWN, "Unknown", f"Last known: {last_known}")
    if status == "storing":
        detail = s.get("current_file") or ""
        last = parse_utc(s.get("last_growth_utc"))
        if last:
            detail += f" · data written {ago(last, now)}"
        return Check(GOOD, "Storing", detail.strip(" ·"))
    if status == "stopped":
        return Check(CRITICAL, "Not storing", s.get("reason", ""))
    return Check(WARNING, "Checking", s.get("reason", ""))


def check_disk(report: Optional[dict], online: Check, t: Thresholds):
    """Returns (check, used_fraction, free_bytes, days_left)."""
    d = (report or {}).get("disk") or {}
    total, free = d.get("total_bytes"), d.get("free_bytes")
    if not total or free is None:
        return Check(UNKNOWN, "Unknown", "No disk reading"), None, None, None

    pct_free = 100 * free / total
    rate = d.get("fill_rate_bytes_per_hour")
    days_left = free / rate / 24 if rate else None

    if pct_free < t.disk_critical_pct or (days_left is not None and days_left < t.disk_critical_days):
        level = CRITICAL
    elif pct_free < t.disk_warning_pct or (days_left is not None and days_left < t.disk_warning_days):
        level = WARNING
    else:
        level = GOOD

    if days_left is not None:
        runway = f"~{days_left:.1f} days left" if days_left < 10 else f"~{days_left:.0f} days left"
    elif rate == 0:
        runway = "not filling"
    else:
        runway = "fill rate: measuring"
    detail = f"{pct_free:.0f}% free of {gb(total)} · {runway}"
    if online.level != GOOD and report is not None:
        detail += " (last known)"
    return Check(level, f"{gb(free)} free", detail), 1 - free / total, free, days_left


def check_calibration(report: Optional[dict], setup: Optional[SetupParseResult], today: date, t: Thresholds):
    """Returns (check, rows)."""
    if setup is None:
        detail = "Agent is not copying the Dewesoft setup file - set setup_file in agent_config.json"
        return Check(UNKNOWN, "No setup file", detail if report else ""), []
    if not setup.items:
        return Check(UNKNOWN, "No dates found", setup.note or "Use 'Equipment _ DD/MM/YY' in channel descriptions"), []

    rows = []
    for item in sorted(setup.items, key=lambda i: (i.due, i.channel)):
        days_left = (item.due - today).days
        level = CRITICAL if days_left < 0 else WARNING if days_left <= t.cal_warning_days else GOOD
        rows.append(CalRow(item.channel, item.equipment, item.due, days_left, level))

    overdue = [r for r in rows if r.level == CRITICAL]
    due_soon = [r for r in rows if r.level == WARNING]
    n = len(rows)
    first = rows[0]
    if overdue:
        r = overdue[0]
        return Check(CRITICAL, f"{len(overdue)} of {n} overdue", f"{r.equipment} was due {r.due:%d/%m/%y}"), rows
    if due_soon:
        detail = f"Next: {first.equipment} {first.due:%d/%m/%y} ({first.days_left} days)"
        return Check(WARNING, f"{len(due_soon)} of {n} due ≤ {t.cal_warning_days} days", detail), rows
    return Check(GOOD, "In date", f"{n} channels · next due {first.due:%d/%m/%y}"), rows


# --------------------------------------------------------------------------- one logger


def assess(
    logger_id: str,
    register_row: Optional[dict],
    report: Optional[dict],
    read_error: Optional[str],
    setup: Optional[SetupParseResult],
    now: datetime,
    t: Thresholds,
) -> LoggerHealth:
    online, last_report = check_online(report, read_error, now, t)
    storing = check_storing(report, online, now)
    disk, used_fraction, free, days_left = check_disk(report, online, t)
    calibration, cal_rows = check_calibration(report, setup, now.astimezone().date(), t)
    row = register_row or {}
    rep = report or {}
    method = {"xml": "channel descriptions (XML)", "text": "description text scan"}.get(getattr(setup, "method", ""), "")
    info = {
        "Last report": local_stamp(last_report) if last_report else "",
        "PC name": rep.get("hostname") or "",
        "Data file": (rep.get("storing") or {}).get("current_file") or "",
        "Setup file": (rep.get("setup") or {}).get("source") or "",
        "Calibration read from": method or (setup.note if setup else ""),
        "Agent version": rep.get("agent_version") or "",
    }
    return LoggerHealth(
        logger_id=logger_id,
        site=row.get("site", ""),
        notes=row.get("notes", ""),
        online=online,
        storing=storing,
        disk=disk,
        calibration=calibration,
        cal_rows=cal_rows,
        agent_errors=list((report or {}).get("errors") or []),
        last_report=last_report,
        disk_used_fraction=used_fraction,
        disk_free_bytes=free,
        disk_days_left=days_left,
        in_register=register_row is not None,
        info={k: v for k, v in info.items() if v},
    )
