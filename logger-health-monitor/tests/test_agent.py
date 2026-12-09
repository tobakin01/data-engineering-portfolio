import json
import os
from collections import namedtuple

import pytest

import logger_agent as agent

DiskUsage = namedtuple("DiskUsage", "total used free")
GiB = 1024**3
T0 = 1_800_000_000.0  # a fixed "now" so tests don't depend on the clock


def make_cfg(tmp_path, **overrides):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    cfg = {**agent.DEFAULTS, "logger_id": "DTLG99", "data_folder": str(data), "output_folder": str(tmp_path / "out")}
    cfg.update(overrides)
    return cfg


def write_dxd(cfg, name="run_0001.dxd", size=1000, mtime=T0):
    path = os.path.join(cfg["data_folder"], name)
    with open(path, "wb") as f:
        f.write(b"\0" * size)
    os.utime(path, (mtime, mtime))
    return path


def grow(path, extra=500):
    with open(path, "ab") as f:
        f.write(b"\1" * extra)


# --- storing ----------------------------------------------------------------


def test_first_run_uses_file_time(tmp_path):
    cfg = make_cfg(tmp_path)
    write_dxd(cfg, mtime=T0 - 60)
    section, _ = agent.check_storing(cfg, {}, T0, "DEWEsoft.exe")
    assert section["status"] == "storing"


def test_first_run_with_old_file_is_unknown_not_stopped(tmp_path):
    cfg = make_cfg(tmp_path)
    write_dxd(cfg, mtime=T0 - 3 * 3600)
    section, _ = agent.check_storing(cfg, {}, T0, "DEWEsoft.exe")
    assert section["status"] == "unknown"


def test_growing_file_is_storing_then_stall_is_stopped(tmp_path):
    cfg = make_cfg(tmp_path)  # stall_minutes = 30
    path = write_dxd(cfg, mtime=T0 - 3 * 3600)
    _, state = agent.check_storing(cfg, {}, T0, "DEWEsoft.exe")

    grow(path)
    section, state = agent.check_storing(cfg, state, T0 + 900, "DEWEsoft.exe")
    assert section["status"] == "storing"

    # no growth: still OK 15 min later (Dewesoft may buffer writes) ...
    section, state = agent.check_storing(cfg, state, T0 + 1800, "DEWEsoft.exe")
    assert section["status"] == "storing"
    # ... but stopped once it has not grown for more than 30 min
    section, state = agent.check_storing(cfg, state, T0 + 900 + 31 * 60, "DEWEsoft.exe")
    assert section["status"] == "stopped"
    assert "not grown for 31 min" in section["reason"]


def test_new_data_file_counts_as_storing(tmp_path):
    cfg = make_cfg(tmp_path)
    write_dxd(cfg, "run_0001.dxd", mtime=T0 - 7200)
    _, state = agent.check_storing(cfg, {}, T0, "DEWEsoft.exe")
    write_dxd(cfg, "run_0002.dxd", mtime=T0 + 100)  # file split: a new file starts
    section, _ = agent.check_storing(cfg, state, T0 + 900, "DEWEsoft.exe")
    assert section["status"] == "storing"
    assert section["current_file"] == "run_0002.dxd"


def test_finds_newest_file_in_subfolders(tmp_path):
    cfg = make_cfg(tmp_path)
    write_dxd(cfg, "old.dxd", mtime=T0 - 7200)
    sub = os.path.join(cfg["data_folder"], "project", "week49")
    os.makedirs(sub)
    newest = os.path.join(sub, "new.dxd")
    open(newest, "wb").close()
    os.utime(newest, (T0, T0))
    assert agent.newest_file(agent.Path(cfg["data_folder"]), "*.dxd").name == "new.dxd"


def test_dewesoft_closed_is_stopped_even_if_file_grew(tmp_path):
    cfg = make_cfg(tmp_path)
    write_dxd(cfg, mtime=T0)
    section, _ = agent.check_storing(cfg, {}, T0, None)
    assert section["status"] == "stopped"
    assert section["reason"] == "Dewesoft is not running"


def test_missing_data_folder_or_no_files(tmp_path):
    cfg = make_cfg(tmp_path)
    section, _ = agent.check_storing(cfg, {}, T0, "DEWEsoft.exe")
    assert section["status"] == "stopped" and "No *.dxd files" in section["reason"]
    cfg["data_folder"] = str(tmp_path / "nope")
    section, _ = agent.check_storing(cfg, {}, T0, "DEWEsoft.exe")
    assert section["status"] == "stopped" and "not found" in section["reason"]


def test_process_match_is_case_insensitive():
    assert agent.find_process(["explorer.exe", "DEWEsoft.exe"], ["dewesoft"]) == "DEWEsoft.exe"
    assert agent.find_process(["explorer.exe"], ["dewesoft"]) is None


# --- disk -------------------------------------------------------------------


def test_fill_rate_needs_an_hour_of_history():
    assert agent.fill_rate_bytes_per_hour([[T0, 100 * GiB]]) is None
    assert agent.fill_rate_bytes_per_hour([[T0, 100 * GiB], [T0 + 1800, 99 * GiB]]) is None


def test_fill_rate_ignores_space_freed_by_deleting_files():
    history = [
        [T0, 100 * GiB],
        [T0 + 3600, 99 * GiB],  # used 1 GB
        [T0 + 7200, 150 * GiB],  # someone deleted old files
        [T0 + 10800, 149 * GiB],  # used 1 GB
    ]
    assert agent.fill_rate_bytes_per_hour(history) == pytest.approx(2 * GiB / 3)


def test_disk_history_is_trimmed_to_window(tmp_path):
    cfg = make_cfg(tmp_path)
    old = [[T0 - 30 * 3600, 1], [T0 - 2 * 3600, 2]]
    usage = lambda _p: DiskUsage(500 * GiB, 0, 100 * GiB)  # noqa: E731
    section, history = agent.check_disk(cfg, old, T0, usage)
    assert [h[0] for h in history] == [T0 - 2 * 3600, T0]
    assert section["free_bytes"] == 100 * GiB


# --- whole run --------------------------------------------------------------


def disk(_path):
    return DiskUsage(500 * GiB, 200 * GiB, 300 * GiB)


def test_run_once_writes_status_and_copies_setup(tmp_path):
    setup = tmp_path / "site.dxs"
    setup.write_text("<S><C Name='U1' Description='VT _ 24/11/27'/></S>")
    cfg = make_cfg(tmp_path, setup_file=str(setup))
    write_dxd(cfg, mtime=T0)

    report, state = agent.run_once(cfg, {}, now=T0, process_names=["DEWEsoft.exe"], disk_usage=disk)

    out = tmp_path / "out"
    saved = json.loads((out / "DTLG99.status.json").read_text())
    assert saved == report
    assert saved["storing"]["status"] == "storing"
    assert saved["setup"]["copied_as"] == "DTLG99.setup.dxs"
    assert (out / "DTLG99.setup.dxs").read_text() == setup.read_text()
    assert saved["errors"] == []
    assert not list(out.glob("*.tmp"))  # no temp files left behind


def test_setup_only_rewritten_when_changed(tmp_path, monkeypatch):
    setup = tmp_path / "site.dxs"
    setup.write_text("v1")
    cfg = make_cfg(tmp_path, setup_file=str(setup))
    write_dxd(cfg, mtime=T0)
    agent.run_once(cfg, {}, now=T0, process_names=[], disk_usage=disk)

    writes = []
    real = agent.atomic_write_bytes
    monkeypatch.setattr(agent, "atomic_write_bytes", lambda dest, data: (writes.append(dest.name), real(dest, data)))
    agent.run_once(cfg, {}, now=T0 + 900, process_names=[], disk_usage=disk)
    assert writes == ["DTLG99.status.json"]  # unchanged setup not re-copied (saves 4G data)

    setup.write_text("v2")
    agent.run_once(cfg, {}, now=T0 + 1800, process_names=[], disk_usage=disk)
    assert "DTLG99.setup.dxs" in writes


def test_one_failing_check_does_not_stop_the_others(tmp_path):
    cfg = make_cfg(tmp_path, setup_file=str(tmp_path / "missing.dxs"))
    write_dxd(cfg, mtime=T0)
    report, _ = agent.run_once(cfg, {}, now=T0, process_names=["DEWEsoft.exe"], disk_usage=disk)
    assert report["storing"]["status"] == "storing"
    assert report["disk"]["free_bytes"] == 300 * GiB
    assert len(report["errors"]) == 1 and "setup_file not found" in report["errors"][0]


def test_setup_folder_picks_newest_dxs(tmp_path):
    folder = tmp_path / "setups"
    folder.mkdir()
    (folder / "old.dxs").write_text("old")
    os.utime(folder / "old.dxs", (T0 - 100, T0 - 100))
    (folder / "current.dxs").write_text("current")
    os.utime(folder / "current.dxs", (T0, T0))
    cfg = make_cfg(tmp_path, setup_folder=str(folder))
    assert agent.find_setup_file(cfg).name == "current.dxs"


# --- config -----------------------------------------------------------------


def test_config_with_notepad_bom_and_defaults(tmp_path):
    path = tmp_path / "agent_config.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"logger_id": "DTLG1", "data_folder": "D:/x", "output_folder": "E:/y"}).encode())
    cfg = agent.load_config(path)
    assert cfg["stall_minutes"] == 30 and cfg["data_file_pattern"] == "*.dxd"


def test_config_missing_required_field(tmp_path):
    path = tmp_path / "agent_config.json"
    path.write_text(json.dumps({"logger_id": "DTLG1"}))
    with pytest.raises(ValueError, match="data_folder, output_folder"):
        agent.load_config(path)


def test_main_end_to_end(tmp_path, capsys):
    cfg = make_cfg(tmp_path)
    write_dxd(cfg, mtime=T0)
    cfg_path = tmp_path / "agent_config.json"
    cfg_path.write_text(json.dumps(cfg))
    assert agent.main(["--config", str(cfg_path), "--state", str(tmp_path / "state.json"), "--log", str(tmp_path / "a.log")]) == 0
    assert (tmp_path / "out" / "DTLG99.status.json").exists()
    assert "storing" in json.loads((tmp_path / "state.json").read_text())
