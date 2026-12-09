import json
import re
from datetime import date, datetime, timedelta, timezone

import build_dashboard
from calibration import CalibrationItem, SetupParseResult
from health import Thresholds, assess
from render_html import headline, planner_items, render

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
TODAY = NOW.astimezone().date()
T = Thresholds()
GiB = 1024**3


def report(logger_id="DTLG21", minutes_ago=5, storing="storing", free_gib=300, rate_gib_h=0.3):
    stamp = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "logger_id": logger_id,
        "reported_at_utc": stamp,
        "storing": {"status": storing, "last_growth_utc": stamp},
        "disk": {"total_bytes": 476 * GiB, "free_bytes": free_gib * GiB, "fill_rate_bytes_per_hour": rate_gib_h * GiB},
        "errors": [],
    }


def setup(*items):
    return SetupParseResult([CalibrationItem(ch, eq, TODAY + timedelta(days=d), "") for ch, eq, d in items], "xml")


def logger(logger_id="DTLG21", rep=None, cal=None):
    rep = rep if rep is not None else report(logger_id)
    return assess(logger_id, {"site": "Site A"}, rep, None, cal, NOW, T)


def embedded_data(html):
    m = re.search(r'<script type="application/json" id="viz-data">(.*?)</script>', html, re.S)
    return json.loads(m.group(1))


# --- headline (the finding shown as the page title) --------------------------


def test_headline_wording():
    healthy = logger(cal=setup(("U1", "VT", 400)))
    due_soon = logger("DTLG22", cal=setup(("U1", "VT", 30)))
    stopped = logger("DTLG23", rep=report("DTLG23", storing="stopped"), cal=setup(("U1", "VT", 400)))
    assert headline([healthy]) == "All 1 logger healthy"
    assert headline([healthy, due_soon]) == "No faults · 1 logger to check soon"
    assert headline([healthy, stopped]) == "1 of 2 loggers needs action"
    assert headline([]) == "No loggers found"


# --- planner -----------------------------------------------------------------


def test_planner_groups_channels_sharing_equipment():
    h = logger(cal=setup(("U_OCL", "VT array", 40), ("U_F1", "VT array", 40), ("I_F1", "CT", 200)))
    items = planner_items(h, TODAY)
    cal = [i for i in items if i["kind"] == "cal"]
    assert [(i["label"], i["days"]) for i in cal] == [("VT array calibration", 40), ("CT calibration", 200)]
    assert cal[0]["detail"] == "Channels: U_F1, U_OCL"  # alphabetical
    assert cal[0]["level"] == "warning"


def test_planner_projects_disk_full_date():
    h = logger(rep=report(free_gib=240, rate_gib_h=1), cal=setup(("U1", "VT", 400)))  # 240 GB / 24 GB a day
    (disk,) = [i for i in planner_items(h, TODAY) if i["kind"] == "disk"]
    assert disk["days"] == 10
    assert disk["date"] == (TODAY + timedelta(days=10)).isoformat()
    assert disk["level"] == "warning"


def test_page_data_matches_loggers():
    loggers = [logger(cal=setup(("U1", "VT", -5)))]
    data = embedded_data(render(loggers, NOW, T))
    assert data["today"] == TODAY.isoformat()
    assert data["warnDays"] == 90
    assert data["loggers"][0]["id"] == "DTLG21"
    assert any(i["days"] == -5 and i["level"] == "critical" for i in data["loggers"][0]["items"])


def test_visit_list_has_overdue_and_soon_items_only():
    h = logger(rep=report(free_gib=300, rate_gib_h=0.3), cal=setup(("U1", "VT", -3), ("I1", "CT", 200)))
    html = render([h], NOW, T)
    table = html[html.index('id="visits"'):html.index('id="visits-empty"')]
    assert "VT calibration" in table and "3 days overdue" in table
    assert "Disk full (projected)" in table  # ~42 days away
    assert "CT calibration" not in table  # 200 days away: on the timeline, not in the list


# --- safety: text from logger files can't break the page ---------------------


def test_hostile_logger_id_cannot_break_out_of_the_script(tmp_path):
    evil = '</script><img src=x onerror=alert(1)>'
    (tmp_path / "x.status.json").write_text(json.dumps({"logger_id": evil, "reported_at_utc": "2026-12-09T11:55:00Z"}))
    loggers = build_dashboard.build(tmp_path, None, T, NOW)
    html = render(loggers, NOW, T)
    assert evil not in html
    assert html.count("</script>") == 2  # only the page's own two script tags
    assert embedded_data(html)["loggers"][0]["id"] == evil  # the script still gets the real text


def test_cards_carry_filter_attributes():
    html = render([logger(rep=report(storing="stopped"), cal=setup(("U1", "VT", 30)))], NOW, T)
    for attr in ('data-overall="critical"', 'data-storing="critical"', 'data-cal="warning"', 'data-nextcal="30"'):
        assert attr in html
