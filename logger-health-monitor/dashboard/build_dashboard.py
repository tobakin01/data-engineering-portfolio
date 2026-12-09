"""
Build the logger health dashboard from the shared status folder.

    python build_dashboard.py --status-folder "C:/Users/me/OneDrive - Company/LoggerStatus"

Reads   <status folder>/*.status.json   (written by each logger's agent)
        <status folder>/*.setup.*       (Dewesoft setup copies, for calibration dates)
        loggers.csv                     (your register: which loggers should exist)
Writes  dashboard.html                  (open in any browser)
        logger_status.csv               (same data as a table, for reports / Power BI)

Add --watch 300 to rebuild every 5 minutes and leave the page open.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from calibration import SetupParseResult, parse_setup_file
from health import SEVERITY, LoggerHealth, Thresholds, assess
from render_html import render

HERE = Path(__file__).resolve().parent


# --------------------------------------------------------------------------- inputs


def read_register(path: Optional[Path]) -> dict:
    """loggers.csv -> {logger_id: row}. Copes with Excel's UTF-8 BOM or ANSI saves."""
    if path is None or not path.exists():
        return {}
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    rows = {}
    for row in csv.DictReader(text.splitlines()):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        if row.get("logger_id"):
            rows[row["logger_id"]] = row
    return rows


def read_status_folder(folder: Path) -> dict:
    """{logger_id: (report or None, read_error or None)} for every *.status.json."""
    found = {}
    for path in sorted(folder.glob("*.status.json")):
        logger_id = path.name[: -len(".status.json")]
        try:
            report = json.loads(path.read_text(encoding="utf-8-sig"))
            found[report.get("logger_id") or logger_id] = (report, None)
        except (OSError, ValueError) as exc:
            # e.g. the sync client is mid-way through writing it - show, don't crash
            found[logger_id] = (None, f"Could not read {path.name}: {exc}")
    return found


def read_setup(folder: Path, report: Optional[dict]) -> Optional[SetupParseResult]:
    name = ((report or {}).get("setup") or {}).get("copied_as")
    if not name:
        return None
    path = folder / Path(name).name  # never follow a path outside the status folder
    if not path.is_file():
        return SetupParseResult([], "none", f"Setup copy {path.name} not found in the status folder")
    try:
        return parse_setup_file(path)
    except OSError as exc:
        return SetupParseResult([], "none", f"Could not read {path.name}: {exc}")


# --------------------------------------------------------------------------- outputs


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def to_csv(loggers: list, generated: datetime) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "generated_utc", "logger_id", "site", "overall",
            "online", "online_detail", "storing", "storing_detail",
            "disk_level", "disk_free_gb", "disk_used_pct", "disk_days_left",
            "calibration", "calibration_detail", "next_cal_equipment", "next_cal_due", "last_report_utc",
        ]
    )
    for h in loggers:
        first = h.cal_rows[0] if h.cal_rows else None
        w.writerow(
            [
                generated.strftime("%Y-%m-%dT%H:%M:%SZ"), h.logger_id, h.site, h.overall,
                h.online.label, h.online.detail, h.storing.label, h.storing.detail,
                h.disk.level,
                f"{h.disk_free_bytes / 1024**3:.1f}" if h.disk_free_bytes is not None else "",
                f"{h.disk_used_fraction * 100:.1f}" if h.disk_used_fraction is not None else "",
                f"{h.disk_days_left:.1f}" if h.disk_days_left is not None else "",
                h.calibration.label, h.calibration.detail,
                first.equipment if first else "", first.due.isoformat() if first else "",
                h.last_report.strftime("%Y-%m-%dT%H:%M:%SZ") if h.last_report else "",
            ]
        )
    return buf.getvalue()


# --------------------------------------------------------------------------- main


def build(status_folder: Path, register_path: Optional[Path], t: Thresholds, now: Optional[datetime] = None) -> list:
    now = now or datetime.now(timezone.utc)
    register = read_register(register_path)
    reports = read_status_folder(status_folder) if status_folder.is_dir() else {}

    loggers = []
    for logger_id in sorted(set(register) | set(reports)):
        report, error = reports.get(logger_id, (None, None))
        setup = read_setup(status_folder, report)
        loggers.append(assess(logger_id, register.get(logger_id), report, error, setup, now, t))

    # Worst first, then by logger ID.
    loggers.sort(key=lambda h: (-SEVERITY[h.overall], h.logger_id))
    return loggers


def print_summary(loggers: list) -> None:
    for h in loggers:
        flags = " | ".join(f"{c.label}" for c in h.checks)
        print(f"{h.overall.upper():8} {h.logger_id:10} {flags}")


def main(argv: Optional[list] = None) -> int:
    p = argparse.ArgumentParser(description="Build the data logger health dashboard")
    p.add_argument("--status-folder", type=Path, required=True, help="shared folder the agents write to")
    p.add_argument("--register", type=Path, default=HERE / "loggers.csv", help="CSV list of loggers (default: loggers.csv)")
    p.add_argument("--out", type=Path, default=HERE / "dashboard.html")
    p.add_argument("--csv", type=Path, default=None, help="CSV output (default: logger_status.csv next to --out)")
    p.add_argument("--watch", type=int, default=0, metavar="SECONDS", help="rebuild every N seconds")
    p.add_argument("--offline-minutes", type=float, default=Thresholds.offline_after_minutes)
    p.add_argument("--cal-warning-days", type=int, default=Thresholds.cal_warning_days)
    p.add_argument("--note", default="", help="extra line under the title, e.g. 'Demo data'")
    args = p.parse_args(argv)

    t = Thresholds(offline_after_minutes=args.offline_minutes, cal_warning_days=args.cal_warning_days)
    csv_path = args.csv or args.out.with_name("logger_status.csv")
    if not args.status_folder.is_dir():
        print(f"Status folder not found: {args.status_folder}", file=sys.stderr)
        return 1

    while True:
        now = datetime.now(timezone.utc)
        loggers = build(args.status_folder, args.register, t, now)
        write_text_atomic(args.out, render(loggers, now, t, refresh_seconds=args.watch or None, note=args.note))
        write_text_atomic(csv_path, to_csv(loggers, now))
        print(f"\n{now.astimezone():%H:%M:%S}  {len(loggers)} loggers  ->  {args.out}")
        print_summary(loggers)
        if not args.watch:
            return 0
        time.sleep(args.watch)


if __name__ == "__main__":
    sys.exit(main())
