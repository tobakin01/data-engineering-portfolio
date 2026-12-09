from datetime import date, datetime, timedelta, timezone

from calibration import CalibrationItem, SetupParseResult
from health import CRITICAL, GOOD, UNKNOWN, WARNING, Thresholds, assess

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
T = Thresholds()
GiB = 1024**3


def report(minutes_ago=5, storing="storing", free_gib=300, total_gib=476, rate_gib_h=0.3, reason=""):
    stamp = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "logger_id": "DTLG21",
        "reported_at_utc": stamp,
        "storing": {"status": storing, "reason": reason, "current_file": "a.dxd", "last_growth_utc": stamp},
        "disk": {"total_bytes": total_gib * GiB, "free_bytes": free_gib * GiB,
                 "fill_rate_bytes_per_hour": None if rate_gib_h is None else rate_gib_h * GiB},
        "errors": [],
    }


def setup(*days_from_today):
    today = NOW.astimezone().date()
    items = [CalibrationItem(f"ch{i}", f"kit{i}", today + timedelta(days=d), "") for i, d in enumerate(days_from_today)]
    return SetupParseResult(items, "xml")


def run(rep=None, cal=None, error=None):
    return assess("DTLG21", {"site": "Site A"}, rep, error, cal, NOW, T)


# --- online -----------------------------------------------------------------


def test_recent_report_is_online():
    assert run(report(minutes_ago=44)).online.level == GOOD


def test_old_report_is_offline():
    h = run(report(minutes_ago=46))
    assert h.online.level == CRITICAL and h.online.label == "Offline"


def test_no_report_and_unreadable_report_are_unknown():
    assert run(None).online.level == UNKNOWN
    assert run(None, error="bad json").online.label == "Unreadable"


# --- storing ----------------------------------------------------------------


def test_storing_states_when_online():
    assert run(report(storing="storing")).storing.level == GOOD
    h = run(report(storing="stopped", reason="Dewesoft is not running"))
    assert h.storing.level == CRITICAL and "not running" in h.storing.detail
    assert run(report(storing="unknown")).storing.level == WARNING


def test_offline_logger_never_shows_storing_as_green():
    h = run(report(minutes_ago=300, storing="storing"))
    assert h.storing.level == UNKNOWN
    assert h.storing.detail == "Last known: storing"


# --- disk -------------------------------------------------------------------


def test_disk_good():
    h = run(report(free_gib=300, rate_gib_h=0.3))  # ~42 days
    assert h.disk.level == GOOD
    assert round(h.disk_days_left) == 42


def test_disk_warning_on_days_left_even_with_plenty_of_percent():
    assert run(report(free_gib=200, rate_gib_h=0.4)).disk.level == WARNING  # ~21 days, 42 % free


def test_disk_critical_on_percent_or_days():
    assert run(report(free_gib=40, rate_gib_h=0)).disk.level == CRITICAL  # 8 % free
    assert run(report(free_gib=200, rate_gib_h=2)).disk.level == CRITICAL  # ~4 days


def test_disk_rate_not_known_yet():
    h = run(report(free_gib=300, rate_gib_h=None))
    assert h.disk.level == GOOD and "measuring" in h.disk.detail


# --- calibration ------------------------------------------------------------


def test_calibration_levels():
    assert run(report(), setup(91, 400)).calibration.level == GOOD
    assert run(report(), setup(90, 400)).calibration.level == WARNING  # boundary: 90 days is "due"
    h = run(report(), setup(-1, 30, 400))
    assert h.calibration.level == CRITICAL and h.calibration.label == "1 of 3 overdue"


def test_calibration_rows_sorted_soonest_first():
    h = run(report(), setup(400, 10, 200))
    assert [r.days_left for r in h.cal_rows] == [10, 200, 400]


def test_missing_setup_or_dates_is_unknown_not_green():
    assert run(report(), None).calibration.level == UNKNOWN
    assert run(report(), SetupParseResult([], "none", "nothing")).calibration.level == UNKNOWN


# --- overall ----------------------------------------------------------------


def test_overall_is_worst_check():
    assert run(report(), setup(400)).overall == GOOD
    assert run(report(), setup(30)).overall == WARNING
    assert run(report(storing="stopped"), setup(30)).overall == CRITICAL
