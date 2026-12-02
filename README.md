# SystemPulse – Cross-Platform System Health Monitoring Dashboard

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-1.32%2B-FF4B4B?logo=streamlit&logoColor=white)
![psutil](https://img.shields.io/badge/Telemetry-psutil-0EA5E9)
![SQLite](https://img.shields.io/badge/Database-SQLite-003B57?logo=sqlite&logoColor=white)
![Plotly](https://img.shields.io/badge/Charts-Plotly-3F4F75?logo=plotly&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-10B981)

A beginner-friendly, modular Python and Streamlit web dashboard for monitoring system health, resource usage, running processes, read-only services, and system logs—with SQLite history, threshold alerts, and CSV report exports.

---

## Table of Contents

- [Project Overview](#project-overview)
- [Why This Project?](#why-this-project)
- [Main Features](#main-features)
- [Technology Stack](#technology-stack)
- [How SystemPulse Works](#how-systempulse-works)
- [Application Screenshots](#application-screenshots)
- [Project Folder Structure](#project-folder-structure)
- [Installation Guide – A to Z](#installation-guide--a-to-z)
- [How to Use the Application](#how-to-use-the-application)
- [Understanding the Monitoring Metrics](#understanding-the-monitoring-metrics)
- [Database Explanation](#database-explanation)
- [Troubleshooting](#troubleshooting)
- [Security Considerations](#security-considerations)
- [Limitations](#limitations)
- [Future Enhancements](#future-enhancements)
- [AWS Deployment](#aws-deployment)
- [Learning Outcomes](#learning-outcomes)
- [Additional Documentation](#additional-documentation)
- [Author and License](#author-and-license)

---

## Project Overview

**SystemPulse** is a single-host web-based monitoring application written in Python. After a user registers and logs in, SystemPulse automatically inspects the computer running the Python application, collects real-time CPU, RAM, disk, network, process, service, and log data, stores historical snapshots in SQLite, and presents interactive charts and alerts in a browser.

- **Why I developed it**: To build a practical, clean, end-to-end Python project while learning Linux administration, cross-platform OS telemetry, SQLite persistence, and cloud support fundamentals.
- **What problem it solves**: Instead of checking five different terminal tools to understand why a computer is slow or full, SystemPulse brings supported metrics, alerts, and historical trends together in one place.
- **Who can use it**: Students, Python beginners, Linux learners, junior system administrators, and cloud support engineers wanting a lightweight dashboard for a single machine or lab VM.

---

## Why This Project?

A system administrator or support engineer often needs to check CPU usage, memory availability, disk space across partitions, network traffic, and whether key services (like SSH, Cron, Nginx, or MySQL) are running.

SystemPulse brings supported system information into one clean browser dashboard and helps spot basic performance issues quickly.

> **Important:** SystemPulse is a learning and single-host diagnostic tool. It does **not** replace enterprise monitoring or security platforms such as **Prometheus**, **Grafana**, or **Wazuh**.

---

## Main Features

- **User Registration & Login**: Account creation and authentication stored in SQLite using `hashlib.pbkdf2_hmac` (SHA-256) with unique random salts. Unauthenticated visitors cannot view monitoring pages or stored history.
- **Automatic Host Device Detection**: Detects hostname, OS name and version, architecture, CPU model and core counts, physical RAM, boot time, uptime, OS username, admin/root privilege status, and hardware manufacturer/model where accessible.
- **CPU, RAM & Disk Monitoring**: Tracks live CPU %, per-core usage, Unix load average, RAM and swap usage, and all accessible relevant disk partitions (excluding pseudo-filesystems such as `tmpfs` and `squashfs`).
- **Network Monitoring & Speed Calculation**: Displays total bytes sent/received, per-interface details, and calculated upload/download speeds from successive counter readings.
- **Process Monitoring**: Lists top CPU-consuming and top RAM-consuming processes with PID, name, status, and resource usage (intentionally hiding command-line arguments).
- **Read-Only Service Monitoring**: Checks configured services on Linux (`systemctl show`) and Windows (`psutil.win_service_get`), clearly marking missing services as **Not Installed** instead of falsely reporting them as **Stopped**.
- **Configurable Alerts & Heuristic Health Score**: Evaluates metrics against customizable Warning/Critical thresholds, deduplicates repeated alerts while a state remains unchanged, and computes a documented 0–100 heuristic score.
- **Historical Charts & SQLite Persistence**: Saves UTC-stamped snapshots in SQLite so charts and alert history survive refreshes, logouts, and system reboots.
- **Read-Only System Logs**: Safely displays recent logs using `journalctl` on Linux or `Get-WinEvent` on Windows, with clear error messages when permissions restrict access.
- **CSV Report Export**: Generates timestamped CSV downloads of stored historical CPU, RAM, Disk, Network, and Alert records.
- **Manual & Optional Auto-Refresh**: Provides a **Refresh Now** button and configurable auto-refresh via Streamlit's `st.fragment(run_every=...)`, with rate-limited SQLite writes.

---

## Technology Stack

Only technologies actually used in the codebase are listed below:

| Technology | Role in SystemPulse |
|---|---|
| **Python 3** | Core programming language and standard libraries (`sqlite3`, `hashlib`, `hmac`, `subprocess`, `platform`, `socket`, `getpass`) |
| **Streamlit** | Web UI framework, session state authentication (`st.session_state`), sidebar navigation, and timed fragment auto-refresh |
| **psutil** | Cross-platform telemetry collector for CPU, RAM, swap, disk partitions, network counters, uptime, processes, and Windows services |
| **SQLite** | Embedded file-based relational database (`data/systempulse.db`) for persistent users, device metadata, metrics, services, alerts, and settings |
| **Pandas** | Tabular data formatting and CSV export generation |
| **Plotly** | Interactive dark-themed time-series charts (with threshold lines) and bar charts |
| **Pytest** | Automated unit and Streamlit UI integration tests (`tests/`) |

---

## How SystemPulse Works

1. The user opens SystemPulse in a web browser (`http://127.0.0.1:8501`).
2. The user registers an account or logs in with email and password.
3. After login, SystemPulse detects supported hardware, OS, and privilege details of the computer running the Python process.
4. `monitor.py` collects CPU, RAM, disk, network, uptime, and process data via `psutil`, while `services.py` checks configured services in read-only mode.
5. `alerts.py` evaluates metrics against the user's Warning and Critical thresholds and calculates a heuristic 0–100 health score.
6. New alerts (and recoveries) are recorded only when a metric or service changes severity state.
7. Historical snapshots are saved in SQLite (`data/systempulse.db`) at a controlled interval so browser reruns do not flood the database.
8. Streamlit renders live cards, Plotly historical charts, tables, and downloadable CSV reports.

```mermaid
flowchart LR
    User["Browser User"] --> App["Streamlit UI (app.py & pages/)"]
    App --> Auth["Authentication (auth.py)"]
    Auth --> DB[("SQLite (database.py)")]
    App --> Telemetry["Telemetry Collectors (device_info.py, monitor.py, services.py)"]
    Telemetry --> OS["Host OS (Linux / Windows)"]
    Telemetry --> Alerts["Thresholds & Health Score (alerts.py)"]
    Alerts --> DB
    DB --> Charts["Plotly Charts & CSV Reports (pages/, reports.py)"]
    Charts --> App
```

---

## Application Screenshots

No static image screenshots are bundled in this repository yet. Once you run the dashboard locally, you will see:

- **Login & Registration Screen**: Tabbed authentication gate before any monitoring data is accessible.
- **Main Dashboard**: Hostname, OS, overall health badge (`NORMAL` / `WARNING` / `CRITICAL`), 4 resource summary cards, 24-hour CPU/RAM Plotly charts, disk partition bars, service status cards, top processes, and recent alerts.
- **Resource Monitoring & Settings**: Timeframe selectors, per-core CPU bars, network interface table, threshold sliders/inputs, and CSV download buttons.

---

## Project Folder Structure

```text
systempulse/
├── .streamlit/
│   └── config.toml             # Localhost-safe server defaults & custom sidebar setting
├── data/
│   └── .gitkeep                # Holds runtime SQLite DB (ignored by .gitignore)
├── docs/
│   ├── ARCHITECTURE.md         # System, auth, data-flow, and ER diagrams
│   ├── AWS_DEPLOYMENT.md       # Beginner AWS EC2 deployment guide
│   ├── INTERVIEW_PREPARATION.md# Technical Q&A with Malayalam concept explanations
│   └── PROJECT_EXPLANATION.md  # Plain-English walkthrough of every module
├── pages/
│   ├── __init__.py             # Shared UI cards, status badges, and Plotly chart builders
│   ├── alert_history.py        # Stored alert table, severity filter, and CSV export
│   ├── dashboard.py            # Main system health overview
│   ├── processes.py            # Top CPU and RAM processes (cmdline omitted)
│   ├── resource_monitoring.py  # Detailed live/historical charts and CSV downloads
│   ├── services.py             # Read-only service status view
│   ├── settings.py             # Thresholds, refresh interval, services, retention, CSVs
│   ├── system_information.py   # Host hardware, OS, and privilege details
│   └── system_logs.py          # Safe read-only OS log viewer
├── tests/
│   ├── test_app_e2e.py         # End-to-end Streamlit UI flow test
│   ├── test_auth.py            # Hashing, validation, registration, and login tests
│   ├── test_database.py        # SQLite persistence, user isolation, and cleanup tests
│   └── test_monitor.py         # Metrics, network math, services, alerts, and CSV tests
├── .env.example                # Optional environment variable overrides
├── .gitignore                  # Excludes .venv, .env, caches, logs, and SQLite DB files
├── LICENSE                     # MIT License
├── README.md                   # Main project documentation
├── alerts.py                   # Heuristic health score & alert state-change tracker
├── app.py                      # Streamlit entrypoint and session/navigation controller
├── auth.py                     # PBKDF2-HMAC password hashing & user authentication
├── config.py                   # Default thresholds, paths, and OS service lists
├── database.py                 # Transactional SQLite schema & parameterized queries
├── device_info.py              # Host OS, hardware, and admin/root detection
├── monitor.py                  # psutil collectors for CPU, RAM, Disk, Network, Processes
├── reports.py                  # Pandas CSV export functions
├── requirements.txt            # Python package dependencies
└── services.py                 # Read-only Linux/Windows service and log readers
```

---

## Installation Guide – A to Z

### 1. Install Python

Ensure **Python 3.10 or newer** is installed:

- **Ubuntu / Debian / Kali**:
  ```bash
  sudo apt update
  sudo apt install -y python3 python3-pip python3-venv git
  python3 --version
  ```
- **Windows 10 / 11**:
  Download Python 3 from [python.org](https://www.python.org/downloads/) and check **"Add Python to PATH"** during installation.

### 2. Clone the GitHub Repository

```bash
git clone https://github.com/Johnwickx812/systempulse-system-monitor.git
cd systempulse-system-monitor
```

*(If running from a local workspace copy containing a `systempulse/` subfolder, `cd systempulse` first.)*

### 3. Create a Virtual Environment

```bash
python3 -m venv .venv
```
*(On Windows, if `python3` is not found, use `python -m venv .venv`.)*

### 4. Activate the Virtual Environment

- **Ubuntu / Debian / Kali Linux**:
  ```bash
  source .venv/bin/activate
  ```
- **Windows (PowerShell)**:
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **Windows (Command Prompt)**:
  ```cmd
  .venv\Scripts\activate.bat
  ```

### 5. Install Dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### 6. Initialize the Database (Optional)

SystemPulse initializes `data/systempulse.db` automatically when `app.py` starts. To initialize it manually beforehand:

```bash
python -c "import database; database.init_db(); print('Database initialized.')"
```

### 7. Start the Streamlit Application

```bash
streamlit run app.py
```

### 8. Open in Your Browser

Open:

```text
http://127.0.0.1:8501
```

---

## How to Use the Application

1. **Registration**: Open the **Register** tab, enter your Full Name, Email Address, Password (at least 8 characters), and Confirm Password, then click **Create Account**.
2. **Login**: Switch to the **Login** tab and sign in with your email and password.
3. **Dashboard Navigation**: Use the left sidebar to switch between **Dashboard**, **System Information**, **Resource Monitoring**, **Processes**, **Services**, **System Logs**, **Alert History**, and **Settings**.
4. **Device Information**: Open **System Information** to see detected hardware, OS details, whether the Python process has admin/root privileges, and the clear difference between the **OS Username** and your **SystemPulse Application Account**.
5. **CPU / RAM / Disk Monitoring**: View live metric cards on the **Dashboard** or open **Resource Monitoring** for per-core CPU bars, swap memory, all accessible disk partitions, and timeframe filters.
6. **Network Monitoring**: View upload/download speeds (calculated after the second reading) and per-interface IPv4/byte counters on **Resource Monitoring**.
7. **Process Monitoring**: Open **Processes** to inspect top CPU and RAM processes, filter by process name, and choose how many rows to display.
8. **Service Monitoring**: Open **Services** to see whether configured services are `Running`, `Stopped`, `Not Installed`, or `Unavailable`.
9. **Alerts & Historical Charts**: Check **Dashboard** or **Alert History** for severity-filtered alerts, and **Resource Monitoring** for historical Plotly line charts.
10. **CSV Reports**: Download historical CPU, RAM, Disk, Network, and Alert CSV files from **Resource Monitoring**, **Alert History**, or **Settings**.
11. **Settings**: Customize Warning/Critical thresholds, toggle auto-refresh, adjust the refresh/save interval (`5–300` seconds), edit monitored service names, set retention days, or run manual retention cleanup.
12. **Logout**: Click **Log Out** in the sidebar to clear your authenticated session securely.

---

## Understanding the Monitoring Metrics

| Metric / Status | Plain-English Meaning | Practical Example |
|---|---|---|
| **CPU Usage (%)** | How busy the processor cores are right now | `18%` during normal browsing; `96%` during heavy video encoding triggers **CRITICAL** |
| **RAM Usage (%)** | Percentage of physical memory currently occupied | `6.0 GB / 8.0 GB` = `75%` (**NORMAL**); `90%` triggers **WARNING** |
| **Disk Usage (%)** | How full each mounted storage partition is | Root `/` at `84%` triggers **WARNING** even if `/home` is at `40%` |
| **Network Up / Down** | Data transfer speed calculated between two readings | Downloading a `10 MB` file over `5 s` shows ~`2 MB/s` download speed |
| **System Uptime** | How long the host OS has been running since last boot | `0d 4h 12m` means the computer booted 4 hours 12 minutes ago |
| **Running Processes** | Individual programs currently running on the host | `python3` using `4.2%` CPU and `120 MB` RSS memory |
| **System Services** | Background daemons (Linux `systemd` / Windows Services) | `cron` is `Running`; `nginx` is `Not Installed` if not installed on the machine |
| **WARNING Status** | Resource reached Warning threshold (default `80%`) or an installed service is `Stopped` | Early heads-up to investigate before the system slows down or crashes |
| **CRITICAL Status** | Resource reached Critical threshold (default `95%`) | Urgent condition—for example, disk almost full (`96%`) |

*(Note: SystemPulse also displays a 0–100 **Heuristic Health Score** on the Dashboard for quick visual triage; this is an internal calculation documented in `alerts.py`, not an official industry standard.)*

---

## Database Explanation

- **Why SQLite is used**: SQLite is built into Python (`sqlite3`), requires no separate database server, and stores all history in a single local file (`data/systempulse.db`).
- **What is stored**:
  - `users`: Full name, normalized email, PBKDF2 password hash, and salt.
  - `devices`: Hostname, OS, hardware metadata, OS user, and last seen timestamp (deduplicated per user + hostname + OS).
  - `system_metrics`: Historical CPU %, RAM %, max disk %, per-partition JSON details, network bytes/speeds, uptime, and overall status.
  - `service_status`: Snapshots of checked service statuses.
  - `alert_history` & `alert_states`: State-change alert log and last severity per target (preventing duplicate alerts on every refresh).
  - `monitoring_config`: Per-user thresholds, refresh settings, retention policy, and service list.
- **How historical metrics are retrieved**: Queries filter by the logged-in `user_id`, `device_id`, and selected timeframe (`1h`, `6h`, `24h`, `7d`, or all), converting stored UTC timestamps into local time for charts and tables.
- **Persistence across restarts**: Every change is committed inside SQLite transactions, so all accounts, settings, charts, and alerts remain intact after closing the browser, logging out, restarting Streamlit, or rebooting the computer.

---

## Troubleshooting

- **`python3: command not found` / `python: command not found`**:
  Install Python 3 (`sudo apt install python3` on Ubuntu/Debian) or ensure Python is added to `PATH` on Windows.
- **Dependency installation errors (`pip install -r requirements.txt`)**:
  Make sure your virtual environment is activated and upgrade `pip` first (`pip install --upgrade pip`). On Ubuntu, ensure `python3-venv` and `python3-dev` are installed if needed.
- **`streamlit: command not found`**:
  Activate your virtual environment (`source .venv/bin/activate` on Linux or `.\.venv\Scripts\Activate.ps1` on Windows), or run `.venv/bin/streamlit run app.py`.
- **Permission denied on System Logs (`journalctl`)**:
  On Linux, non-root users may need `systemd-journal` group access:
  ```bash
  sudo usermod -aG systemd-journal $USER
  ```
  Log out and log back in for the group change to take effect.
- **Hardware Manufacturer / Model shows `Not available`**:
  Virtual machines, cloud instances, or restricted `/sys/class/dmi/id/` permissions can hide DMI strings. SystemPulse reports `Not available` instead of guessing.
- **Services show `Not Installed` or `Unavailable`**:
  `Not Installed` means the package (e.g., `nginx` or `mysql`) is not installed on that machine. `Unavailable` means `systemctl` (or Windows service API) is inaccessible in the current environment (such as minimal containers).
- **Database errors**:
  Ensure the `data/` directory is writable and `SYSTEMPULSE_DB_PATH` in `.env` points to a valid directory.
- **Port `8501` already in use**:
  Run on another port: `streamlit run app.py --server.port 8502`.
- **Application startup failure**:
  Run `pytest -v` to check module imports and inspect terminal output for missing packages.

---

## Security Considerations

- **Password Hashing**: Uses `hashlib.pbkdf2_hmac("sha256", ..., 200_000)` with a unique 16-byte random salt per user and `hmac.compare_digest` verification. Plain-text passwords are never stored.
- **Authentication Limitations**: Uses Streamlit `st.session_state`, which is appropriate for local learning and single-host admin tools—not public multi-tenant internet production apps (which require HTTPS, HTTP-only signed cookies/OAuth/SSO, CSRF protection, and login rate limiting).
- **SQLite Protection**: All SQL queries use parameterized `?` placeholders; `data/*.db*` is excluded by `.gitignore`. Keep `data/systempulse.db` private on disk (`chmod 600 data/systempulse.db`).
- **Secrets Management**: No passwords, API keys, or credentials are hardcoded. Optional overrides live in `.env` (gitignored), with `.env.example` documenting safe defaults.
- **Network Exposure**: `.streamlit/config.toml` binds to `127.0.0.1` by default so the dashboard is not exposed to the public internet automatically.
- **Monitoring Permissions**: SystemPulse runs read-only checks (`systemctl show`, `journalctl`, `psutil`) and never runs commands to modify or restart services, nor does it expose process command-line arguments (`cmdline`).

---

## Limitations

- **Monitors the Host Running Python**: SystemPulse monitors the machine running the Python/Streamlit server—not the remote browser user's laptop. When deployed on an AWS EC2 instance, it monitors that EC2 instance.
- **Mobile Browser Viewing Only**: The responsive layout works on mobile browsers for viewing the dashboard, but does **not** monitor a smartphone's internal Android or iOS hardware.
- **OS Permission Dependencies**: Some Linux hardware DMI files or `journalctl` logs require appropriate group permissions (`systemd-journal` / `adm`).
- **Environment Verification Scope**: Core logic and Streamlit UI flows were tested on Ubuntu Linux. Windows CIM/service/Event Log functions and AWS EC2 deployment steps are written using standard APIs and verified Ubuntu commands, and should be validated live when running on Windows or EC2.

---

## Future Enhancements

The following features are **not implemented yet** and are planned for future iterations:

- Monitoring multiple remote Linux/Windows servers from one dashboard
- Lightweight remote collector agents (or SSH/API polling)
- Email, Slack, and Discord alert notifications
- Stronger production authentication (OAuth2 / reverse-proxy SSO / rate limiting)
- Integration with Prometheus exporters and Grafana dashboards
- Additional security monitoring (e.g., failed SSH login tracking or open-port audits)

---

## AWS Deployment

See the step-by-step beginner guide in [docs/AWS_DEPLOYMENT.md](docs/AWS_DEPLOYMENT.md).

> **Note:** When hosted on AWS EC2, SystemPulse monitors the **EC2 instance** running the application unless a remote monitoring agent is added in a future version.

---

## Learning Outcomes

Building and reviewing this project demonstrates practical hands-on skills in:

- Modular Python programming and automated testing with `pytest`
- Operating system telemetry collection with `psutil`
- Linux administration (`/sys/class/dmi/id/`, `/etc/os-release`, `systemctl`, `journalctl`, user groups)
- Windows system telemetry (`Win32_ComputerSystem` CIM, Windows services, Event Log)
- Resource monitoring, threshold alerting, and state deduplication
- SQLite schema design, transactions, UTC timestamps, and data retention
- Security hygiene (PBKDF2-HMAC, parameterized SQL, read-only subprocesses, `.gitignore`)
- Git/GitHub repository preparation and cloud EC2 deployment architecture

---

## Additional Documentation

- [Project Explanation (Beginner Walkthrough)](docs/PROJECT_EXPLANATION.md)
- [System Architecture & Diagrams](docs/ARCHITECTURE.md)
- [AWS EC2 Deployment Guide](docs/AWS_DEPLOYMENT.md)
- [Interview Preparation (English + Malayalam)](docs/INTERVIEW_PREPARATION.md)

---

## Author and License

- **Author**: Dipin Dev — [github.com/Johnwickx812](https://github.com/Johnwickx812)
- **Repository**: [systempulse-system-monitor](https://github.com/Johnwickx812/systempulse-system-monitor)
- **License**: Released under the [MIT License](LICENSE).
