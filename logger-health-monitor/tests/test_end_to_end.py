"""Demo loggers -> real agent code -> dashboard. Checks every scenario lands where expected."""

import csv

import build_dashboard
import make_demo_data
from health import CRITICAL, GOOD, UNKNOWN, WARNING, Thresholds

EXPECTED = {
    "DL21": (GOOD, GOOD, GOOD, GOOD),  # healthy
    "DL22": (GOOD, GOOD, GOOD, WARNING),  # calibration due in 40 days
    "DL23": (CRITICAL, UNKNOWN, WARNING, WARNING),  # offline for 5 h
    "DL24": (GOOD, CRITICAL, GOOD, GOOD),  # Dewesoft running, file stalled
    "DL25": (GOOD, GOOD, CRITICAL, GOOD),  # disk nearly full
    "DL26": (GOOD, GOOD, GOOD, CRITICAL),  # calibration overdue
    "DL27": (UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN),  # never reported
    "DL28": (GOOD, CRITICAL, WARNING, UNKNOWN),  # Dewesoft closed, no cal dates in descriptions
}


def test_demo_scenarios(tmp_path):
    status = make_demo_data.main(tmp_path)
    register = make_demo_data.DEMO / "loggers.csv"
    loggers = build_dashboard.build(status, register, Thresholds())

    got = {h.logger_id: tuple(c.level for c in h.checks) for h in loggers}
    assert got == EXPECTED
    # worst first
    assert [h.overall for h in loggers][:5] == [CRITICAL] * 5
    assert loggers[-1].logger_id == "DL21"


def test_cli_writes_html_and_csv(tmp_path):
    status = make_demo_data.main(tmp_path)
    out = tmp_path / "dash.html"
    code = build_dashboard.main(
        ["--status-folder", str(status), "--register", str(make_demo_data.DEMO / "loggers.csv"), "--out", str(out)]
    )
    assert code == 0
    html = out.read_text(encoding="utf-8")
    assert "Dewesoft is running but the data file has not grown" in html
    assert "<script" not in html  # self-contained, no JavaScript
    rows = list(csv.DictReader((tmp_path / "logger_status.csv").open(encoding="utf-8")))
    assert {r["logger_id"] for r in rows} == set(EXPECTED)


def test_unreadable_status_file_is_shown_not_fatal(tmp_path):
    (tmp_path / "DL50.status.json").write_text("{ half written")
    (h,) = build_dashboard.build(tmp_path, None, Thresholds())
    assert h.online.label == "Unreadable" and h.overall == UNKNOWN


def test_setup_path_cannot_escape_status_folder(tmp_path):
    secret = tmp_path / "secret.dxs"
    secret.write_text("<S><C Name='x' Description='VT _ 01/01/27'/></S>")
    status = tmp_path / "status"
    status.mkdir()
    (status / "DL51.status.json").write_text(
        '{"logger_id": "DL51", "reported_at_utc": "2026-01-01T00:00:00Z", "setup": {"copied_as": "../secret.dxs"}}'
    )
    (h,) = build_dashboard.build(status, None, Thresholds())
    assert h.calibration.label == "No dates found"  # looked only inside the status folder


def test_html_escapes_text_from_logger_files(tmp_path):
    (tmp_path / "DL52.status.json").write_text(
        '{"logger_id": "DL52", "reported_at_utc": "2026-01-01T00:00:00Z", "errors": ["<script>alert(1)</script>"]}'
    )
    loggers = build_dashboard.build(tmp_path, None, Thresholds())
    from render_html import render
    from datetime import datetime, timezone

    html = render(loggers, datetime.now(timezone.utc), Thresholds())
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
