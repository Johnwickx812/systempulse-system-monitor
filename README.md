# SystemPulse

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-1.32%2B-FF4B4B?logo=streamlit&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Neon%20%2F%20SQLite-336791?logo=postgresql&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-10B981)

SystemPulse is a system health monitoring tool for checking CPU, memory, disk partitions, network activity, CPU temperature, running processes, and system services from a browser dashboard. It works both locally on a single computer and remotely with a lightweight Linux background agent connected to a FastAPI backend and PostgreSQL database.

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Main Features](#2-main-features)
3. [Technologies Used](#3-technologies-used)
4. [How SystemPulse Works](#4-how-systempulse-works)
5. [Practical Working Example](#5-practical-working-example)
6. [Application Screenshots](#6-application-screenshots)
7. [Installation and Setup](#7-installation-and-setup)
8. [Running the Project](#8-running-the-project)
9. [Linux Agent Management](#9-linux-agent-management)
10. [Configuration](#10-configuration)
11. [Troubleshooting](#11-troubleshooting)
12. [Project Limitations](#12-project-limitations)
13. [Project Structure](#13-project-structure)

---

## 1. Project Overview

### What is SystemPulse?
SystemPulse is a Python monitoring dashboard built with Streamlit, FastAPI, and `psutil`. You sign in with an account, register your Linux laptop or desktop once, and view live and historical health metrics from any browser.

### What problem does it solve?
Normally, checking why a Linux machine feels slow means opening a terminal and running several separate commands (`top`, `free -h`, `df -h`, `systemctl status`, and `journalctl`). SystemPulse collects those readings in one place, highlights warning/critical problems automatically, keeps historical charts over time, and lets you export CSV reports.

### Who can use it?
- Students and Linux learners wanting a visual overview of how CPU, RAM, swap, disk, and `systemd` services behave.
- Developers or home-lab users who want to monitor their personal Ubuntu/Linux computer from Streamlit Community Cloud without keeping SSH open.

---

## 2. Main Features

- **CPU Monitoring**: Tracks synchronized overall CPU percentage, per-core usage bars, core counts, current clock frequency, and Unix load average (1m / 5m / 15m).
- **RAM and Swap Monitoring**: Reads physical RAM (total, used, available, percentage) and swap space usage.
- **Disk Monitoring**: Inspects real mounted partitions (skipping pseudo-filesystems such as `tmpfs`/`squashfs`, `/snap/` mounts, and duplicate bind mounts) with used, free, total capacity, and percentage full.
- **Network Monitoring**: Measures total bytes sent and received, live download/upload speeds calculated between successive samples, and per-interface IPv4/IPv6/byte tables. System-wide totals exclude loopback (`lo`) and container virtual bridges (`docker*`, `veth*`, `br-*`) so local traffic is not double-counted.
- **CPU Temperature**: Reads Linux CPU temperature sensors (such as `k10temp`, `coretemp`, `zenpower`, or `acpitz`) when supported by hardware, or displays `Not supported` cleanly if unavailable.
- **Process Monitoring**: Lists top CPU-consuming and top RAM-consuming processes with PID, process name, CPU %, RAM %, RSS memory, and status. Process command-line arguments (`cmdline`) are intentionally hidden.
- **Linux Service Monitoring**: Runs read-only `systemctl show` checks for configured services (default: `ssh`, `cron`, `nginx`, `mysql`). Missing packages are marked **Not Installed** rather than falsely shown as **Stopped**.
- **Alerts and Historical Metrics**: Computes a 0–100 heuristic health score, checks customizable Warning/Critical thresholds, records state-change and recovery alerts without flooding duplicates, and exports historical CSV files.
- **Remote Device Monitoring**: Uses a lightweight, non-root Linux agent (`systemd --user`) that registers once with the FastAPI backend and streams telemetry securely over HTTPS to a persistent PostgreSQL database.

---

## 3. Technologies Used

| Technology | What It Does |
|---|---|
| **Python (3.10+)** | Runs the collectors, agent, backend API, authentication, and dashboard. |
| **psutil** | Reads CPU, RAM, swap, disk, network, sensor, uptime, and process stats from the OS kernel. |
| **Streamlit** | Renders the browser dashboard UI, login screen, sidebar navigation, and auto-refresh views. |
| **Plotly & Pandas** | Draws interactive dark-themed time-series charts and builds downloadable CSV reports. |
| **FastAPI & Uvicorn** | Serves the authenticated REST API that receives agent telemetry and serves dashboard queries. |
| **SQLAlchemy & Alembic** | Manages database queries and safe, versioned schema migrations across PostgreSQL and SQLite. |
| **PostgreSQL (Neon) / SQLite** | Stores users, hashed passwords, devices, telemetry history, alerts, and settings persistently. |
| **systemd (`--user`)** | Runs the Linux monitoring agent automatically in the background as a normal user and restarts it on failure. |
| **Pytest** | Runs automated unit, API, installer, persistence, and UI integration tests. |

---

## 4. How SystemPulse Works

SystemPulse supports a **Remote Cloud Mode** (for monitoring your personal Linux laptop from anywhere) as well as a **Local Mode** (running the dashboard directly on the machine being monitored).

### Remote Monitoring Data Flow

```text
Linux Computer ──► Monitoring Agent ──► FastAPI Backend ──► PostgreSQL Database ──► Streamlit Dashboard
```

1. **Linux Computer**: Your Ubuntu/Linux machine holds live kernel counters, mounted disks, network interfaces, CPU sensors, and `systemd` services.
2. **Monitoring Agent (`agent/remote_agent.py`)**: Runs as a non-root `systemd` user service. Every 15 seconds (configurable), it collects a snapshot via `psutil` and sends JSON over HTTPS using a scoped Bearer device token saved with `0600` permissions.
3. **FastAPI Backend (`backend/main.py`)**: Authenticates the device token, validates every numeric metric range, re-evaluates thresholds against your account settings, calculates the health status (`NORMAL`, `WARNING`, or `CRITICAL`), and checks for alert state changes.
4. **PostgreSQL Database (Neon)**: Persists users, salted PBKDF2 password hashes, registered devices, historical metrics, service states, and alerts across restarts and redeployments.
5. **Streamlit Dashboard (`app.py` & `views/`)**: Logs you in over HTTPS via the backend API, automatically selects your connected Linux device, and displays live cards, charts, alerts, and CSV exports.

> **Local Mode:** If `SYSTEMPULSE_BACKEND_URL` is not set, `app.py` collects metrics directly from the machine running Streamlit and stores data in SQLite (`data/systempulse.db`) or `DATABASE_URL` if configured.

---

## 5. Practical Working Example

Suppose your Ubuntu laptop starts feeling sluggish and taking longer to build code or save files. Here is what happens from start to finish in SystemPulse:

### Step 1 — Agent collects and sends disk usage
Your background agent runs `collect_disk_metrics()` and measures the `/` partition at **87.5% full** (for example, 90 GB used out of 108 GB, with ~12.8 GB free). It sends the snapshot to `POST /api/metrics`.

### Step 2 — Backend evaluates thresholds
The FastAPI backend looks up your `monitoring_config` thresholds (defaults: **Warning at 80%**, **Critical at 95%**). Since `87.5% >= 80%`, it sets Disk status to `WARNING`, logs a single threshold alert in `alert_history`, and replies to the agent:
```text
Sent OK -> status=WARNING
```

### Step 3 — Dashboard shows the warning
When you open the SystemPulse dashboard, the top health card displays **WARNING** alongside:
> `Attention needed: Disk is WARNING`

The Disk partition bar turns amber (`WARNING`), and the Alert History page shows the timestamped threshold entry.

### Step 4 — Investigate safely from the Linux terminal
Now open a terminal on your Ubuntu laptop to find what is filling up space or using CPU/RAM:

```bash
# Check used and free space across mounted filesystems in human-readable units
df -h

# Show total space used by each top-level folder on the root filesystem (staying on /)
du -xhd1 ~ | sort -h

# Check physical RAM, cache, available memory, and swap usage
free -h

# Watch live CPU, RAM, and running processes interactively (press 'q' to exit)
top

# List the top 10 highest-CPU processes right now
ps aux --sort=-%cpu | head -n 11
```

What each command tells you:
- `df -h`: Confirms which mountpoint (such as `/`) is near capacity.
- `du -xhd1 ~`: Measures folder sizes inside your home directory (`-x` avoids crossing onto other disks, `-d1` goes one folder deep) so you can spot oversized caches, VM images, Docker build caches, or old archives.
- `free -h`: Tells you if high swap usage or low `available` RAM is contributing to the slowdown.
- `top` & `ps aux --sort=-%cpu | head -n 11`: Shows whether a runaway background build or browser tab is pinning CPU cores.

### Step 5 — Fix the problem safely and verify recovery
Review the largest folders reported by `du -xhd1` and clean only files you know are safe to remove (for example, `pip cache purge`, `docker builder prune`, or moving large Downloads/ISO files to external storage — never run unverified recursive deletes).

Once disk usage drops back below 80% (for example, to 72%), wait for the next 15-second agent tick (or run `systemctl --user restart systempulse-agent.service`):
- The agent sends the new snapshot.
- The backend updates `alert_states`, records a **RECOVERY** event in Alert History (`Disk partition usage recovered to 72.0%`), and returns `status=NORMAL`.
- Refreshing the dashboard shows the green **NORMAL** status badge again.

---

## 6. Application Screenshots

All screenshots below are captured from SystemPulse running on Streamlit Community Cloud while monitoring an Ubuntu 26.04.1 LTS laptop (`dipin-dev`) through the FastAPI backend and Neon PostgreSQL database.

### Main Dashboard Overview
![SystemPulse Main Dashboard Overview](docs/screenshots/dashboard-overview.png)

*Shows the connected remote device (`dipin-dev`), overall health status (`WARNING` — 75/100 due to 87.5% disk usage and stopped `ssh` service), live CPU/RAM/Disk/Network cards, and 24-hour CPU and RAM Plotly charts.*

### System Information
![SystemPulse System Information](docs/screenshots/system-information.png)

*Displays OS user vs application user, non-root privilege status, detected hardware vendor/model, Linux kernel version, processor details, and logical/physical core counts.*

### Resource Monitoring & Per-Core CPU / Temperature
![SystemPulse Resource Monitoring](docs/screenshots/resource-monitoring.png)

*Displays live CPU percentage, clock frequency, Linux CPU temperature (`k10temp: 58.2 °C`), Unix load average (1m / 5m / 15m), per-core utilization bars across 12 logical cores, and 24-hour history charts.*

### Process Monitoring
![SystemPulse Process Monitoring](docs/screenshots/process-monitoring.png)

*Lists active accessible processes alongside Top CPU and Top RAM tables (`PID`, process name, CPU %, RAM %, RSS memory, and state) with command-line arguments hidden.*

### Service Monitoring
![SystemPulse Service Monitoring](docs/screenshots/service-monitoring.png)

*Displays read-only `systemd` checks marking `cron` as **Running**, `ssh` as **Stopped**, and uninstalled services (`nginx`, `mysql`) as **Not Installed**.*

### Alert History
![SystemPulse Alert History](docs/screenshots/alert-history.png)

*Logs threshold and service state changes with severity filtering and CSV report export.*

### Remote Devices & Historical CSV Exports
![SystemPulse Remote Devices and Reports](docs/screenshots/remote-devices-and-reports.png)

*Provides one-time consent-based Linux agent download, live device connection status, key rotation/revocation, retention cleanup, and CSV downloads.*

### Alert Thresholds & Settings
![SystemPulse Settings and Thresholds](docs/screenshots/settings-thresholds.png)

*Allows customizing CPU/RAM/Disk Warning and Critical percentages, refresh/save interval, retention days, and monitored services.*

---

## 7. Installation and Setup

### Prerequisites
- **Python 3.10 or newer** (verified on Ubuntu 26.04.1 LTS with Python 3.14.4)
- `git` and `python3-venv` (`sudo apt update && sudo apt install -y python3 python3-pip python3-venv git` on Ubuntu/Debian)

### 1. Clone the repository
```bash
git clone https://github.com/Johnwickx812/systempulse-system-monitor.git
cd systempulse-system-monitor
```

### 2. Create and activate a virtual environment
```bash
python3 -m venv .venv
source .venv/bin/activate
```
*(On Windows PowerShell: `.\.venv\Scripts\Activate.ps1`)*

### 3. Install dependencies
- **Full dashboard + backend + tests**:
  ```bash
  pip install --upgrade pip
  pip install -r requirements.txt
  ```
- **FastAPI backend only** (for cloud servers like Render):
  ```bash
  pip install -r backend/requirements.txt
  ```
- **Linux monitoring agent only** (handled automatically by the installer script):
  ```bash
  pip install -r agent/requirements.txt
  ```

---

## 8. Running the Project

### Option A: Local Standalone Dashboard
Starts Streamlit locally using SQLite at `data/systempulse.db` (or `DATABASE_URL` if set):
```bash
streamlit run app.py --server.address 127.0.0.1
```
Open **`http://127.0.0.1:8501`** in your browser, create an account on the **Register** tab, and log in.

### Option B: FastAPI Backend + Streamlit Remote Dashboard
1. Start the FastAPI backend locally (or deploy it to Render with Neon PostgreSQL):
   ```bash
   uvicorn backend.main:app --host 127.0.0.1 --port 8000
   ```
   Verify health check at **`http://127.0.0.1:8000/health`** (`?check_db=true` tests live database connectivity).
2. Point Streamlit at the backend via `.env` or Streamlit Cloud Secrets (`SYSTEMPULSE_BACKEND_URL=https://...`) and run:
   ```bash
   streamlit run app.py --server.address 127.0.0.1
   ```
3. Run automated tests:
   ```bash
   .venv/bin/pytest -v
   ```

---

## 9. Linux Agent Management

You do **not** need root privileges or manual token copy-pasting to monitor an Ubuntu/Linux computer.

### Install (One Time, from anywhere such as `~/Downloads` or a cloned repo)
```bash
curl -fsSL https://raw.githubusercontent.com/Johnwickx812/systempulse-system-monitor/main/scripts/install_linux_agent.sh -o ~/Downloads/install_systempulse_linux_agent.sh
bash ~/Downloads/install_systempulse_linux_agent.sh --server https://systempulse-system-monitor.onrender.com
```
*(Or download the pre-filled `.sh` script directly from your SystemPulse dashboard.)*

During setup, the installer verifies Python `>= 3.10`, installs only `psutil` into `~/.local/share/systempulse-agent/.venv`, prompts once for your SystemPulse email and password, saves a scoped device token in `~/.config/systempulse/agent_credentials.json` (`0600`), and starts `systempulse-agent.service` under `systemd --user`. Existing credentials are preserved automatically if you re-run the installer (use `--force-register` to replace them).

### Start, Stop, Restart, Status, and Logs
```bash
# Check whether the agent is running
systemctl --user status systempulse-agent.service

# View recent logs (live follow with -f)
journalctl --user -u systempulse-agent.service -n 50 -f

# Stop / start / restart the service
systemctl --user stop systempulse-agent.service
systemctl --user start systempulse-agent.service
systemctl --user restart systempulse-agent.service
```

### Rotate Credential or Uninstall
```bash
# Rotate the saved device token without touching the dashboard
~/.local/share/systempulse-agent/.venv/bin/python ~/.local/share/systempulse-agent/agent/remote_agent.py --rotate
systemctl --user restart systempulse-agent.service

# Completely stop the service and remove installed agent files & saved credentials
bash ~/.local/share/systempulse-agent/scripts/uninstall_linux_agent.sh
```

---

## 10. Configuration

Copy `.env.example` to `.env` for local runs, or set environment variables in Render (**Service → Environment**) and Streamlit Community Cloud (**App Settings → Secrets**). Never commit `.env` or real database credentials to Git.

| Variable | Where Used | Purpose |
|---|---|---|
| `DATABASE_URL` | Backend / Standalone | PostgreSQL connection URL (Neon `-pooler` or direct with `?sslmode=require`). When unset locally, uses SQLite. |
| `SYSTEMPULSE_REQUIRE_PERSISTENT_DB` | Backend (Render) | Set to `true` in production so startup aborts instead of falling back to ephemeral disk. |
| `SYSTEMPULSE_BACKEND_URL` | Dashboard / Agent | HTTPS base URL of your FastAPI backend (e.g., `https://systempulse-system-monitor.onrender.com`). |
| `SYSTEMPULSE_DB_PATH` | Local / Render Disk | SQLite file path when `DATABASE_URL` is unset (default: `data/systempulse.db`). |
| `SYSTEMPULSE_SAMPLE_INTERVAL` | Dashboard / Agent | Seconds between saved snapshots (default `15`, minimum `5`). |
| `SYSTEMPULSE_RETENTION_DAYS` | Dashboard / Backend | Days of metric/alert history retained before cleanup (default `30`). |
| `SYSTEMPULSE_LINUX_SERVICES` | Collector / Agent | Comma-separated Linux `systemd` units to inspect (default: `ssh,cron,nginx,mysql`). |
| `SYSTEMPULSE_WINDOWS_SERVICES` | Collector / Agent | Comma-separated Windows services to inspect (default: `W32Time,Dnscache,Spooler,WinDefend`). |

---

## 11. Troubleshooting

- **Agent not running (`inactive` or `failed`)**:
  Run `systemctl --user status systempulse-agent.service` and `journalctl --user -u systempulse-agent.service -n 50`. If `python3-venv` was missing during install, run `sudo apt update && sudo apt install -y python3-venv` and re-run `scripts/install_linux_agent.sh`.
- **HTTP 401 authentication error**:
  Your saved device token was revoked or rotated, or you entered an incorrect password during registration. Run `bash scripts/install_linux_agent.sh --force-register` (or `agent/remote_agent.py --rotate`) and restart the service.
- **Connection timeout / Render cold starts**:
  Render's free web tier sleeps after inactivity and can take ~30–60 seconds to wake up. `agent/remote_agent.py` automatically retries transient 502/503/504/timeout responses and `systemd` (`Restart=always`) keeps retrying in the background. Verify `https://<your-backend>/health` responds in a browser.
- **Device not appearing in the dashboard**:
  Confirm you registered the agent using the **same SystemPulse email** you used to log into Streamlit, confirm `SYSTEMPULSE_BACKEND_URL` in Streamlit Secrets matches your agent's `server_url`, and verify at least one snapshot reached the backend (`Sent OK` in `journalctl`).
- **Database connection problems (`DatabaseError` / startup crash)**:
  Confirm `DATABASE_URL` in Render includes `?sslmode=require`, confirm there are no old Render-managed database variables overwriting Neon, and test `https://<your-backend>/health?check_db=true`. SystemPulse intentionally fails loudly rather than silently switching to temporary local SQLite when `DATABASE_URL` is configured.
- **High CPU, RAM, or disk warnings**:
  Check the **Processes** and **Resource Monitoring** pages (or run `top`, `free -h`, `df -h`, `du -xhd1 ~` from Section 5) to identify which workload or mountpoint crossed your Settings thresholds (default: Warning `80%`, Critical `95%`).

---

## 12. Project Limitations

- **Browser access**: A web browser hosted in the cloud cannot inspect your personal computer directly. Monitoring your Linux PC from Streamlit Cloud requires installing the one-time background agent (`scripts/install_linux_agent.sh`).
- **CPU temperature availability**: Sensors depend on OS/hardware support (`psutil.sensors_temperatures()`). Containers, virtual machines, Windows hosts, or hardware without exposed thermal sensors display **Not supported**.
- **Read-only checks & permissions**: Service checks never start, stop, or restart services (`systemctl show` only). Reading `journalctl` system logs on Linux may require adding your user to the `systemd-journal` group (`sudo usermod -aG systemd-journal $USER`).
- **Process details**: Command-line arguments (`cmdline`) are omitted intentionally to avoid exposing secrets; multi-core per-process CPU% follows Linux `top` scaling (can exceed 100% across multiple cores).
- **Mobile browsers**: Mobile devices can view the responsive web dashboard, but SystemPulse does not monitor mobile Android/iOS phone hardware.

---

## 13. Project Structure

```text
systempulse/
├── agent/                  # Lightweight agent entry script (remote_agent.py) & minimal requirements.txt
├── backend/                # FastAPI API app (main.py), schemas, persistence guards, backend requirements.txt
├── data/                   # Local SQLite runtime directory (gitignored .db files & backups/)
├── docs/                   # Architecture, Linux Agent, Render/Neon Deployment, Persistence & AWS guides
│   └── screenshots/        # Folder for application screenshots
├── migrations/             # Alembic migration environment and version scripts
├── scripts/                # Linux agent installer/uninstaller & SQLite-to-PostgreSQL migration script
├── systemd/                # Reference systemd --user unit template
├── tests/                  # Automated Pytest unit, API, persistence, installer & UI tests
├── views/                  # Streamlit dashboard pages (Dashboard, Resources, Processes, Services, Logs, Settings)
├── alerts.py               # Heuristic 0–100 health score and deduplicated state-change alert tracker
├── app.py                  # Streamlit application entrypoint (Local Mode & Remote Backend Mode)
├── auth.py                 # PBKDF2-HMAC-SHA256 password hashing and authentication
├── backend_client.py       # HTTPS client used by the dashboard and agent
├── config.py               # Environment config, database URL normalization, and default thresholds
├── database.py             # SQLAlchemy Core persistence layer supporting PostgreSQL and SQLite
├── db_schema.py            # Shared SQLAlchemy table definitions (PostgreSQL & SQLite compatible)
├── device_info.py          # OS, hardware, DMI, and local vs cloud host detection
├── ingestion_server.py     # Telemetry validation, user threshold re-evaluation, and ingestion logic
├── migrations_manager.py   # Verified SQLite backup helper and non-destructive schema migration runner
├── monitor.py              # psutil collectors for CPU, temp, RAM, swap, disk, network, uptime & processes
├── render.yaml             # Render Web Service Blueprint configured for external Neon PostgreSQL
├── reports.py              # Historical CSV export generators
├── requirements.txt        # Full Python dependency manifest
└── services.py             # Read-only service status and system log readers
```

---

## Additional Guides & License

- [Beginner Project Walkthrough](docs/PROJECT_EXPLANATION.md)
- [System Architecture Diagrams](docs/ARCHITECTURE.md)
- [Linux Monitoring Agent Guide](docs/LINUX_AGENT.md)
- [Backend Deployment Guide (Render + Neon)](docs/BACKEND_DEPLOYMENT.md)
- [Database Persistence & SQLite-to-PostgreSQL Migration](docs/DATABASE_PERSISTENCE.md)
- [AWS EC2 Deployment Guide](docs/AWS_DEPLOYMENT.md)
- **License**: Released under the [MIT License](LICENSE).
