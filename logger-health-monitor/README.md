# Data Logger Health Monitor

One page that shows, for every remote data logger at railway substations:

| Check | Question it answers |
|---|---|
| **Online** | Is the logger PC alive and reporting? |
| **Dewesoft storing** | Is Dewesoft actually writing data to disk? |
| **Disk space** | How much space is left, and how many days until it is full? |
| **Calibration** | Is any channel's ancillary (VT, CT, Rogowski coil...) overdue or due in the next 90 days? |

Today these are checked by logging in to each logger one at a time through TeamViewer. This tool checks every logger automatically every 15 minutes and puts the results on one page.

![Dashboard showing eight demo loggers](docs/dashboard-demo.png)

*Demo data: eight fictional loggers, one for each state the dashboard can show.*

### What you can do on the page

- **Click a summary tile** (Needs action, Offline, Not storing, Low disk space, Calibration due) to show only those loggers. Click it again to show all.
- **Search** by logger ID or site, and **sort** by worst first, logger ID, fewest disk days left, or next calibration due.
- **Open a logger's details** to see every channel's calibration date, the data file, PC name and any problems the agent reported.
- **Plan site visits** on the 12-month timeline: calibration due dates (●) and projected disk-full dates (◆) for each logger. Point at a marker for details. Visits close together on one row can be combined. The table under it lists everything overdue or due in the next 90 days.
- With `--watch`, the page refreshes itself and remembers your filter, search and sort.

![Site visit planner timeline and due list](docs/visit-planner.png)

It is one HTML file with no downloads: it works offline, from SharePoint or as an email attachment.

---

## How it works

```mermaid
flowchart LR
    subgraph Site["Each substation logger PC"]
        DW["Dewesoft<br/>(storing .dxd)"]
        AG["logger_agent.py<br/>every 15 min"]
        DW -. reads files only .-> AG
    end
    AG -- "DTLG21.status.json<br/>DTLG21.setup.dxs" --> SF[("Shared folder<br/>OneDrive / SharePoint")]
    SF --> DB["build_dashboard.py<br/>(your laptop)"]
    DB --> HTML["dashboard.html"]
    DB --> CSV["logger_status.csv<br/>(reports / Power BI)"]
```

1. **Agent (on each logger).** A small Python script runs every 15 minutes from Windows Task Scheduler. It **only reads** the Dewesoft folders and never controls Dewesoft. It writes a small "heartbeat" file to a shared folder.
2. **Shared folder.** Any folder that both the loggers and your laptop can reach, such as a OneDrive or SharePoint synced folder. The loggers already have internet access for TeamViewer, so no new network setup is needed.
3. **Dashboard (on your laptop).** Reads every heartbeat file and builds one HTML page plus a CSV file.

### The rules behind each check

| Check | Green | Amber | Red | Grey (unknown) |
|---|---|---|---|---|
| Online | Report received in the last 45 min | | No report for over 45 min | Never reported |
| Storing | Dewesoft running **and** the newest `.dxd` file grew (or a new one started) in the last 30 min | First check, not yet confirmed | Dewesoft not running, **or** running but the file has stopped growing | Logger offline, so the current state is unknown |
| Disk | Plenty left | Under 20% free **or** under 30 days left | Under 10% free **or** under 7 days left | No reading |
| Calibration | All dates over 90 days away | Something due within 90 days | Something overdue | No setup file or no dates found |

**Why file size and not just "Dewesoft is open"?** Dewesoft can be open with storing stopped, or frozen. The agent records the data file's size on every run. If the file stops growing, storing has stopped.

**Days left** uses the drop in free space over the last 24 hours. Space freed by deleting files is ignored, so a clean-up cannot hide the real fill rate.

**Grey means "don't know", never "OK".** A logger that is offline is not shown as "storing", and a setup with no readable dates is not shown as "in date".

### Calibration dates: the description convention

Write each channel's **Description** in Dewesoft as:

```
<equipment> _ <calibration due date DD/MM/YY>
VT array _ 24/11/27          ->  VT array, due 24 November 2027
CT 2000-1A _ 01/03/2028      ->  also fine (4-digit year)
Rogowski coil R3 _ cal due 10/01/27   ->  "cal due" is ignored
```

The agent copies the Dewesoft setup file (`.dxs`) to the shared folder whenever it changes. The dashboard reads the descriptions from that copy. Dates are read UK-style (day first).

---

## Try the demo (2 minutes, no logger needed)

Needs Python 3.9+ and nothing else.

```bash
cd logger-health-monitor
python demo/make_demo_data.py
python dashboard/build_dashboard.py --status-folder demo/status --register demo/loggers.csv --out demo/dashboard.html --note "Demo data"
```

Then open `demo/dashboard.html` in a browser. The demo runs the **real agent code** against fake Dewesoft folders, so it exercises the same logic as a live logger.

---

## Set it up for real

### Step 0: test on ONE logger first

Dewesoft's setup file layout and process name can vary between versions. Before rolling out, prove these four things on one logger:

- [ ] Running `python logger_agent.py --print` shows `"running": true` for Dewesoft. If not, look up Dewesoft's name in Task Manager > Details and put part of it in `dewesoft_process_names`.
- [ ] While storing: `"status": "storing"` (run it twice, 15+ minutes apart).
- [ ] Stop storing for 35 minutes, then check it shows `"status": "stopped"`.
- [ ] The dashboard lists the channels with the right calibration dates. If it says *"No dates found"* or *"looks binary"*, see the Limitations section below.

### Step 1: choose the shared folder

Recommended: a SharePoint or OneDrive folder, e.g. `LoggerStatus`, synced on each logger and on your laptop. Each logger writes only its own two files (`DTLGxx.status.json`, `DTLGxx.setup.dxs`). That is about 2 KB every 15 minutes, plus the setup file only when it changes, which is negligible on 4G.

### Step 2: install the agent on each logger (via TeamViewer)

1. Create `C:\LoggerAgent`. Keep the path free of spaces.
2. Download the **Windows embeddable package (64-bit)** from python.org (about 10 MB). Unzip it into `C:\LoggerAgent\python`. It is portable: no installer, no admin rights, and it doesn't change the system. (Windows 7/8 loggers: use Python 3.8, as the agent supports it.)
3. Copy `agent/logger_agent.py` and `agent/install_scheduled_task.bat` into `C:\LoggerAgent`.
4. Copy `agent/agent_config.example.json` to `C:\LoggerAgent\agent_config.json` and edit it:

   ```json
   {
     "logger_id": "DTLG21",
     "data_folder": "D:/DewesoftData",
     "setup_file": "D:/DewesoftSetups/Site_A_monitoring.dxs",
     "output_folder": "C:/Users/logger/OneDrive - YourCompany/LoggerStatus",
     "dewesoft_process_names": ["dewesoft"],
     "stall_minutes": 30
   }
   ```

   Use forward slashes `/` in paths; Windows accepts them, and they avoid JSON escaping problems.
   If the setup file changes between jobs, leave `setup_file` blank and set `"setup_folder"` instead. The newest `.dxs` in that folder will be used.
5. Double-click `install_scheduled_task.bat`. It does a test run first, then creates the 15-minute task.

### Step 3: run the dashboard on your laptop

1. Copy `dashboard/loggers.example.csv` to `dashboard/loggers.csv` and list every logger (`logger_id,site,notes`). Loggers in this list that never report show as **"No report yet"**, so a missing agent is noticed.
2. Run:

   ```bash
   python dashboard/build_dashboard.py --status-folder "C:/Users/you/OneDrive - YourCompany/LoggerStatus" --watch 300
   ```

   This rebuilds `dashboard.html` every 5 minutes; leave it open in a browser, as the page refreshes itself.
   Options: `--cal-warning-days 60` for a different calibration window, `--offline-minutes 60` for a different offline threshold.

---

## Limitations: read before relying on it

- **The Dewesoft `.dxs` layout has not been confirmed against a real file yet.** The reader does not assume one layout. It tries XML first, then scans the raw text for `Equipment _ DD/MM/YY`, so it should cope with most formats. If a real setup file turns out to be binary or compressed, the fallback is to read descriptions from the `.dxd` data file using Dewesoft's free DWDataReader library (see the roadmap below).
- **"Online" means "the agent is reporting".** A logger whose PC is on but whose OneDrive is signed out will show as offline. That is still worth a look, but check TeamViewer before driving to site.
- **Triggered or event-based storing.** If a logger only stores on a trigger, its file will legitimately stop growing. Give that logger a larger `stall_minutes` value (e.g. 1440).
- **Get IT sign-off** before installing on company or client machines. The agent only reads files, needs no admin rights, opens no network ports and adds no services.

---

## Project structure

```
logger-health-monitor/
├── agent/
│   ├── logger_agent.py              # runs on each logger (standard library only)
│   ├── agent_config.example.json
│   └── install_scheduled_task.bat   # creates the 15-min Windows scheduled task
├── dashboard/
│   ├── build_dashboard.py           # CLI: status folder -> dashboard.html + CSV
│   ├── calibration.py               # reads "Equipment _ DD/MM/YY" from setup files
│   ├── health.py                    # green / amber / red rules (thresholds in one place)
│   ├── render_html.py               # self-contained interactive page (filters, timeline)
│   └── loggers.example.csv
├── demo/                            # fake loggers driven through the real agent code
├── tests/                           # 56 pytest tests
└── docs/dashboard-demo.png
```

Run the tests: `pip install -r requirements-dev.txt` then `python -m pytest`.

## Roadmap

1. **Alerts.** Email or Microsoft Teams message when a logger goes red, so nobody has to open the page.
2. **TeamViewer cross-check.** Use the TeamViewer Web API to tell "PC off" apart from "agent stopped".
3. **History in Azure and Power BI.** Append each `logger_status.csv` snapshot to Azure Blob/Data Lake and model logger uptime and disk trends in Power BI.
4. **Read descriptions from `.dxd` files** via Dewesoft's DWDataReader (`pip install dwdatareader`), if the setup file can't be read.

## Skills demonstrated

Python (standard library, `dataclasses`, `pathlib`), file-based data ingestion from remote sites, defensive parsing of unknown file formats, rule-based data quality checks, atomic file writes for sync-safe pipelines, automated testing with pytest (56 tests including an end-to-end run and checks that text from logger files cannot break the page), and interactive, accessible dashboard design (filters, search, sort and a timeline in plain JavaScript with no libraries; status shown by icon + label + colour; dark mode and a mobile layout).
