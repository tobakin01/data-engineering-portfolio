"""
Create demo data by running the REAL agent code against fake Dewesoft folders.

Eight fictional loggers cover every state the dashboard can show:
healthy, calibration due soon, offline, Dewesoft stalled, disk nearly full,
calibration overdue, never reported, and Dewesoft closed.

    python demo/make_demo_data.py
    python dashboard/build_dashboard.py --status-folder demo/status --register demo/loggers.csv --out demo/dashboard.html

The setup files written here are a SIMPLIFIED stand-in for a Dewesoft .dxs
file, for testing only - they are not Dewesoft's real file layout.
"""

from __future__ import annotations

import shutil
import sys
import time
from collections import namedtuple
from datetime import date, timedelta
from pathlib import Path

DEMO = Path(__file__).resolve().parent
sys.path.insert(0, str(DEMO.parent / "agent"))
import logger_agent  # noqa: E402

GiB = 1024**3
DiskUsage = namedtuple("DiskUsage", "total used free")
TODAY = date.today()


def due(days: int) -> str:
    return (TODAY + timedelta(days=days)).strftime("%d/%m/%y")


def xml_setup(channels: list, attribute_style: bool = False) -> str:
    """channels: [(name, description), ...]"""
    if attribute_style:
        body = "\n".join(f'    <Channel Name="{n}" Description="{d}" Unit="V"/>' for n, d in channels)
    else:
        body = "\n".join(
            f"    <Channel>\n      <Name>{n}</Name>\n      <Description>{d}</Description>\n    </Channel>" for n, d in channels
        )
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<!-- Simplified demo setup, not the real Dewesoft schema -->\n<Setup>\n  <Channels>\n{body}\n  </Channels>\n</Setup>\n'


STANDARD = lambda d1, d2, d3: [  # noqa: E731 - small table builder
    ("U_OCL", f"VT array _ {d1}"),
    ("U_Feeder1", f"VT array _ {d1}"),
    ("I_Feeder1", f"CT 2000-1A _ {d2}"),
    ("I_Feeder2", f"CT 2000-1A _ {d2}"),
    ("I_Return", f"Rogowski coil R3 _ {d3}"),
    ("U_Rail", f"Differential probe DP2 _ {d3}"),
]

# id, (start_h, end_h) of simulated runs relative to now, data-file growth window,
# dewesoft running?, disk (total GiB, free GiB at end, fill GiB/h), setup text
SCENARIOS = [
    dict(id="DTLG21", runs=(-6, 0), grow_until=0, dewesoft=True, disk=(476, 312, 0.35),
         setup=xml_setup(STANDARD(due(320), due(410), due(500)))),
    dict(id="DTLG22", runs=(-6, 0), grow_until=0, dewesoft=True, disk=(476, 140, 0.10),
         setup=xml_setup(STANDARD(due(40), due(260), due(300)), attribute_style=True)),
    dict(id="DTLG23", runs=(-11, -5), grow_until=-5, dewesoft=True, disk=(238, 96, 0.20),
         setup=xml_setup(STANDARD(due(150), due(20), due(400)))),
    dict(id="DTLG24", runs=(-6, 0), grow_until=-1.6, dewesoft=True, disk=(476, 260, 0.30),
         setup=xml_setup(STANDARD(due(230), due(350), due(365)))),
    dict(id="DTLG25", runs=(-6, 0), grow_until=0, dewesoft=True, disk=(476, 18, 0.40),
         setup="Plain-text demo setup\nU_OCL;VT array _ " + due(210) + "\nI_Feeder1;CT 2000-1A _ " + due(140) + "\n"),
    dict(id="DTLG26", runs=(-6, 0), grow_until=0, dewesoft=True, disk=(476, 290, 0.25),
         setup=xml_setup(STANDARD(due(-12), due(60), due(400)))),
    dict(id="DTLG28", runs=(-6, 0), grow_until=-2, dewesoft_until=-2, dewesoft=True, disk=(476, 205, 0.30),
         setup=xml_setup([("U_OCL", "VT array"), ("I_Feeder1", "CT 2000-1A"), ("I_Return", "Rogowski coil R3")])),
    # DTLG27 is in the register but never reports (agent not installed yet).
]


def run_scenario(s: dict, work: Path, status: Path, real_now: float) -> None:
    folder = work / s["id"]
    data = folder / "data"
    data.mkdir(parents=True)
    (folder / "setup.dxs").write_text(s["setup"], encoding="utf-8")
    data_file = data / f"{s['id']}_monitoring_0001.dxd"
    data_file.write_bytes(b"\0" * 1024)

    cfg = {
        **logger_agent.DEFAULTS,
        "logger_id": s["id"],
        "data_folder": str(data),
        "setup_file": str(folder / "setup.dxs"),
        "output_folder": str(status),
    }
    total, free_end, rate = s["disk"]
    start_h, end_h = s["runs"]
    state = {}
    steps = int((end_h - start_h) * 4)  # every 15 minutes, like the real scheduled task
    for i in range(steps + 1):
        hour = start_h + i / 4
        now = real_now + hour * 3600
        if hour <= s["grow_until"]:
            with data_file.open("ab") as f:
                f.write(b"\1" * 2048)
        running = s["dewesoft"] and hour <= s.get("dewesoft_until", 0)
        processes = ["explorer.exe", "DEWEsoft.exe"] if running else ["explorer.exe"]
        free = (free_end + rate * (end_h - hour)) * GiB
        disk = lambda _path, free=free: DiskUsage(total * GiB, total * GiB - free, int(free))  # noqa: E731
        _, state = logger_agent.run_once(cfg, state, now=now, process_names=processes, disk_usage=disk)


def main(root: Path = DEMO) -> Path:
    """Write <root>/status (what the dashboard reads) and <root>/work (fake loggers)."""
    status, work = root / "status", root / "work"
    for folder in (status, work):
        shutil.rmtree(folder, ignore_errors=True)
    status.mkdir(parents=True)
    real_now = time.time()
    for s in SCENARIOS:
        run_scenario(s, work, status, real_now)
    print(f"Demo status files written to {status}")
    return status


if __name__ == "__main__":
    main()
