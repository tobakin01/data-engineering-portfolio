"""
Logger Health Agent - runs on each data-logger PC every 15 minutes.

What it does on every run
-------------------------
1. Heartbeat:   rewrites <logger_id>.status.json in a shared folder. If the
                dashboard sees that file being refreshed, the logger is online.
2. Storing:     checks the Dewesoft process is running AND the newest data
                file (.dxd) is still growing.
3. Disk space:  reads free space on the drive that holds the data folder and
                works out how fast it is being used up.
4. Setup copy:  copies the Dewesoft setup file (.dxs) next to the heartbeat,
                so the dashboard can read calibration dates from the channel
                descriptions (e.g. "VT array _ 24/11/27").

It only READS the Dewesoft folders. It never touches Dewesoft itself.

Standard library only, so nothing has to be pip-installed on the logger.

Usage
-----
    python logger_agent.py                      # uses agent_config.json next to this file
    python logger_agent.py --config my.json     # explicit config
    python logger_agent.py --print              # also print the report (for testing)
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

AGENT_VERSION = "1.0.0"
SCHEMA_VERSION = 1

# Settings that may be left out of agent_config.json.
DEFAULTS = {
    "data_file_pattern": "*.dxd",
    "setup_file": "",  # exact path to the .dxs in use, or leave blank and set setup_folder
    "setup_folder": "",  # if setup_file is blank: newest *.dxs in this folder is used
    "setup_file_pattern": "*.dxs",
    "dewesoft_process_names": ["dewesoft"],  # case-insensitive "contains" match
    "stall_minutes": 30,  # no file growth for this long = "not storing"
    "disk_history_hours": 24,  # window used to calculate the fill rate
}
REQUIRED = ("logger_id", "data_folder", "output_folder")
MAX_SETUP_BYTES = 50 * 1024 * 1024  # a setup file bigger than this is almost certainly the wrong file

log = logging.getLogger("logger_agent")


# --------------------------------------------------------------------------- helpers


def iso_utc(epoch: Optional[float]) -> Optional[str]:
    """Epoch seconds -> '2026-12-08T14:05:00Z' (or None)."""
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_bytes(dest: Path, data: bytes, attempts: int = 5) -> None:
    """Write to a temp file, then rename it into place.

    The dashboard (and OneDrive/SharePoint sync) never sees a half-written
    file. The rename is retried because a sync client can briefly lock the
    old file while it uploads it.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=dest.name + ".", suffix=".tmp", dir=str(dest.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        for attempt in range(attempts):
            try:
                os.replace(tmp, dest)
                return
            except PermissionError:
                if attempt == attempts - 1:
                    raise
                time.sleep(1)
    finally:
        if tmp.exists():
            tmp.unlink()


def newest_file(folder: Path, pattern: str) -> Optional[Path]:
    """Most recently created/modified file matching pattern (searches sub-folders too)."""
    best, best_key = None, float("-inf")
    for path in folder.rglob(pattern):
        try:
            st = path.stat()
        except OSError:
            continue  # file vanished or is inaccessible - skip it
        if not path.is_file():
            continue
        created = getattr(st, "st_birthtime", None) or st.st_ctime
        key = max(st.st_mtime, created)
        if key > best_key:
            best, best_key = path, key
    return best


# --------------------------------------------------------------------------- 1. Dewesoft process


def list_process_names() -> list:
    """Names of all running processes, using tools built into the OS."""
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),  # no console flash
        ).stdout
        return [row[0] for row in csv.reader(io.StringIO(out)) if row]
    out = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, text=True, errors="replace", timeout=60).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


def find_process(process_names: Iterable[str], wanted: Iterable[str]) -> Optional[str]:
    """First running process whose name contains any of the wanted strings."""
    wanted = [w.lower() for w in wanted]
    for name in process_names:
        if any(w in name.lower() for w in wanted):
            return name
    return None


# --------------------------------------------------------------------------- 2. Storing


def check_storing(cfg: dict, prev: dict, now: float, dewesoft_process: Optional[str]):
    """Decide whether Dewesoft is storing. Returns (report_section, new_state).

    Rule: storing = Dewesoft running AND the newest data file grew (or a new
    file appeared) within the last `stall_minutes`. File SIZE is compared
    between runs rather than trusting the modified time, because Windows can
    be slow to update the modified time of a file that is held open.
    """
    data_folder = Path(cfg["data_folder"])
    stall_s = float(cfg["stall_minutes"]) * 60
    section = {
        "status": "unknown",
        "reason": "",
        "current_file": None,
        "current_file_size_bytes": None,
        "last_growth_utc": None,
    }

    if not data_folder.is_dir():
        section.update(status="stopped", reason=f"Data folder not found: {data_folder}")
        return section, prev

    newest = newest_file(data_folder, cfg["data_file_pattern"])
    if newest is None:
        section.update(status="stopped", reason=f"No {cfg['data_file_pattern']} files in {data_folder}")
        return section, prev

    st = newest.stat()  # on Windows os.stat opens the file, so the size is current
    size = st.st_size
    prev_file, prev_size = prev.get("file"), prev.get("size")
    last_growth = prev.get("last_growth")

    if prev_file is None:
        # First ever run: the file's modified time is the only evidence we have.
        last_growth = st.st_mtime
    elif prev_file != str(newest):
        last_growth = now  # a new data file has started (e.g. Dewesoft file split)
    elif prev_size is not None and size > prev_size:
        last_growth = now  # same file, bigger than last time

    section.update(
        current_file=newest.name,
        current_file_size_bytes=size,
        last_growth_utc=iso_utc(last_growth),
    )
    new_state = {"file": str(newest), "size": size, "last_growth": last_growth}

    if dewesoft_process is None:
        section.update(status="stopped", reason="Dewesoft is not running")
    elif last_growth is not None and now - last_growth <= stall_s:
        section.update(status="storing", reason="Data file is growing")
    elif prev_file is None:
        section.update(status="unknown", reason="First check - confirming on the next run")
    else:
        minutes = int((now - last_growth) // 60)
        section.update(status="stopped", reason=f"Dewesoft is running but the data file has not grown for {minutes} min")
    return section, new_state


# --------------------------------------------------------------------------- 3. Disk space


def fill_rate_bytes_per_hour(history: list) -> Optional[float]:
    """How fast free space is being used, from [[epoch, free_bytes], ...].

    Only DROPS in free space are counted, so deleting old files does not
    hide the real fill rate. Needs at least an hour of history.
    """
    if len(history) < 2:
        return None
    span_h = (history[-1][0] - history[0][0]) / 3600
    if span_h < 1:
        return None
    used = sum(max(0, earlier[1] - later[1]) for earlier, later in zip(history, history[1:]))
    return used / span_h


def check_disk(cfg: dict, history: list, now: float, disk_usage: Callable):
    """Free space on the drive holding the data folder. Returns (section, new_history)."""
    folder = Path(cfg["data_folder"])
    target = folder if folder.exists() else Path(folder.anchor or folder)
    usage = disk_usage(str(target))

    keep_after = now - float(cfg["disk_history_hours"]) * 3600
    history = [h for h in history if h[0] >= keep_after and h[0] < now]
    history.append([now, usage.free])
    history = history[-500:]  # hard cap so the state file stays small

    section = {
        "drive": folder.anchor or str(folder),
        "total_bytes": usage.total,
        "free_bytes": usage.free,
        "fill_rate_bytes_per_hour": fill_rate_bytes_per_hour(history),
    }
    return section, history


# --------------------------------------------------------------------------- 4. Setup file


def find_setup_file(cfg: dict) -> Optional[Path]:
    if str(cfg.get("setup_file", "")).strip():
        path = Path(cfg["setup_file"])
        if not path.is_file():
            raise FileNotFoundError(f"setup_file not found: {path}")
        return path
    if str(cfg.get("setup_folder", "")).strip():
        folder = Path(cfg["setup_folder"])
        if not folder.is_dir():
            raise FileNotFoundError(f"setup_folder not found: {folder}")
        return newest_file(folder, cfg["setup_file_pattern"])
    return None


def publish_setup(cfg: dict, out_folder: Path) -> dict:
    """Copy the setup file to the shared folder (only when it has changed)."""
    src = find_setup_file(cfg)
    if src is None:
        return {"source": None, "copied_as": None, "source_modified_utc": None}
    if src.stat().st_size > MAX_SETUP_BYTES:
        raise ValueError(f"setup file is over {MAX_SETUP_BYTES // 2**20} MB - is it the right file? {src}")
    dest = out_folder / f"{cfg['logger_id']}.setup{src.suffix or '.dxs'}"
    data = src.read_bytes()
    if not dest.exists() or dest.read_bytes() != data:
        atomic_write_bytes(dest, data)
    return {"source": str(src), "copied_as": dest.name, "source_modified_utc": iso_utc(src.stat().st_mtime)}


# --------------------------------------------------------------------------- one run


def run_once(
    cfg: dict,
    state: dict,
    now: Optional[float] = None,
    process_names: Optional[list] = None,
    disk_usage: Callable = shutil.disk_usage,
):
    """Do every check once and write the status file.

    Each check is isolated: if one fails, its error is recorded in the report
    and the other checks still run. Returns (report, new_state).
    `now`, `process_names` and `disk_usage` can be supplied for testing.
    """
    now = time.time() if now is None else now
    out_folder = Path(cfg["output_folder"])
    errors = []
    new_state = dict(state)

    # 1. Dewesoft process
    dewesoft = {"running": None, "process": None}
    try:
        names = list_process_names() if process_names is None else process_names
        found = find_process(names, cfg["dewesoft_process_names"])
        dewesoft = {"running": found is not None, "process": found}
    except Exception as exc:  # noqa: BLE001 - report, don't crash
        errors.append(f"process check: {exc}")

    # 2. Storing
    storing = {"status": "unknown", "reason": "Check failed"}
    try:
        if dewesoft["running"] is None:
            raise RuntimeError("process check failed, cannot judge storing")
        storing, new_state["storing"] = check_storing(cfg, state.get("storing", {}), now, dewesoft["process"])
    except Exception as exc:  # noqa: BLE001
        errors.append(f"storing check: {exc}")

    # 3. Disk
    disk = {}
    try:
        disk, new_state["disk_history"] = check_disk(cfg, state.get("disk_history", []), now, disk_usage)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"disk check: {exc}")

    # 4. Setup file copy
    setup = {"source": None, "copied_as": None, "source_modified_utc": None}
    try:
        setup = publish_setup(cfg, out_folder)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"setup copy: {exc}")

    report = {
        "schema_version": SCHEMA_VERSION,
        "agent_version": AGENT_VERSION,
        "logger_id": cfg["logger_id"],
        "hostname": socket.gethostname(),
        "reported_at_utc": iso_utc(now),
        "dewesoft": dewesoft,
        "storing": storing,
        "disk": disk,
        "setup": setup,
        "errors": errors,
    }
    status_file = out_folder / f"{cfg['logger_id']}.status.json"
    atomic_write_bytes(status_file, json.dumps(report, indent=2).encode("utf-8"))
    return report, new_state


# --------------------------------------------------------------------------- config / state / main


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8-sig") as f:  # utf-8-sig copes with Notepad's BOM
        cfg = json.load(f)
    missing = [k for k in REQUIRED if not str(cfg.get(k, "")).strip()]
    if missing:
        raise ValueError(f"{path} is missing: {', '.join(missing)}")
    return {**DEFAULTS, **cfg}


def load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}  # first run, or state file damaged: start fresh


def setup_logging(log_file: Path) -> None:
    if log_file.exists() and log_file.stat().st_size > 1_000_000:  # keep the log small
        log_file.replace(log_file.with_suffix(".old.log"))
    logging.basicConfig(
        filename=str(log_file),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


def main(argv: Optional[list] = None) -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Data logger health agent")
    parser.add_argument("--config", type=Path, default=here / "agent_config.json")
    parser.add_argument("--state", type=Path, default=here / "agent_state.json")
    parser.add_argument("--log", type=Path, default=here / "agent.log")
    parser.add_argument("--print", action="store_true", help="print the report to the console")
    args = parser.parse_args(argv)

    setup_logging(args.log)
    try:
        cfg = load_config(args.config)
    except Exception as exc:  # noqa: BLE001
        log.error("config problem: %s", exc)
        if sys.stdout:
            print(f"Config problem: {exc}", file=sys.stderr)
        return 1

    state = load_state(args.state)
    try:
        report, new_state = run_once(cfg, state)
    except Exception:  # noqa: BLE001 - e.g. output folder unreachable
        log.exception("run failed")
        return 2
    atomic_write_bytes(args.state, json.dumps(new_state).encode("utf-8"))

    log.info(
        "storing=%s free=%s errors=%d",
        report["storing"].get("status"),
        report["disk"].get("free_bytes"),
        len(report["errors"]),
    )
    for err in report["errors"]:
        log.warning(err)
    if args.print and sys.stdout:
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
