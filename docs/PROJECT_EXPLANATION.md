# SystemPulse – Beginner-Friendly Project Explanation

This document explains how **SystemPulse** works from top to bottom in plain, easy-to-follow English. It is designed for beginners learning Python, Linux administration, SQLite, and cloud support.

---

## 1. What Problem Does SystemPulse Solve?

When a computer or Linux server starts running slowly or runs out of disk space, an administrator normally has to open a terminal and run several different commands:

- `top` or `htop` to check CPU and memory usage
- `df -h` to check disk partitions
- `ip addr` or `nload` to check network activity
- `systemctl status <service>` to see if services like `ssh` or `nginx` are running
- `journalctl` to inspect system logs

For beginners or quick visual checks, jumping between multiple terminal commands can be confusing. **SystemPulse** brings all of these supported checks into one browser-based dashboard, stores past readings in a database, highlights Warning and Critical problems, and lets you download CSV reports.

---

## 2. Why Was This Project Created?

SystemPulse was built as a practical learning and portfolio project to practice:

1. **Python development** using clean, modular files instead of one giant script.
2. **Cross-platform system monitoring** using `psutil` on Linux and Windows.
3. **Linux administration concepts** such as `/sys/class/dmi/id/`, `systemctl`, `journalctl`, and process permissions.
4. **Database persistence** with SQLite, parameterized SQL queries, and UTC timestamps.
5. **Web dashboard building** with Streamlit and Plotly.
6. **Basic security practices** such as salted PBKDF2 password hashing and read-only system access.

---

## 3. How the Architecture Works

SystemPulse has three main layers that all run inside the same Python/Streamlit application:

1. **Presentation Layer (`app.py` and `pages/*.py`)**:
   Shows the login/registration screen first, renders the sidebar navigation, displays metric cards and Plotly charts, and handles button clicks and CSV downloads.
2. **Monitoring & Business Logic Layer (`auth.py`, `device_info.py`, `monitor.py`, `services.py`, `alerts.py`, `reports.py`)**:
   Validates passwords, reads OS/hardware details, collects live CPU/RAM/Disk/Network/Process metrics, checks service status, evaluates thresholds, and formats CSV files.
3. **Storage Layer (`database.py` + `data/systempulse.db`)**:
   Saves users, detected host details, historical metrics, service snapshots, alert history, and user settings inside a local SQLite database file.

### How the Components Communicate

```text
Browser User
   │
   ▼
app.py (checks st.session_state["authenticated_user"])
   ├── Not logged in ──► auth.py (register_user / authenticate_user) ──► database.py
   └── Logged in ──────► _collect_and_persist_context()
                            ├── device_info.collect_device_info()
                            ├── monitor.collect_system_snapshot()
                            ├── services.check_services()
                            ├── alerts.compute_overall_health()
                            ├── database.insert_system_metric() (rate-limited)
                            ├── alerts.evaluate_and_record_alerts()
                            └── pages/<selected>.render(context)
```

---

## 4. Module-by-Module Walkthrough

### `config.py`
Stores application constants and defaults:
- `get_db_path()`: Reads `SYSTEMPULSE_DB_PATH` from `.env` or environment variables (default: `data/systempulse.db`).
- `DEFAULT_THRESHOLDS`: Warning at `80%`, Critical at `95%` for CPU, RAM, and Disk.
- `DEFAULT_LINUX_SERVICES`: `["ssh", "cron", "nginx", "mysql"]`.
- `DEFAULT_WINDOWS_SERVICES`: `["W32Time", "Dnscache", "Spooler", "WinDefend"]`.

### `auth.py` (Registration and Login)
- `hash_password(password)`: Generates a random 16-byte salt with `os.urandom(16)` and computes a PBKDF2-HMAC-SHA256 hash (`200,000` iterations). Even if two users pick the same password, their stored hashes look completely different.
- `verify_password(...)`: Recomputes the hash with the saved salt and compares it safely using `hmac.compare_digest()`.
- `register_user(...)`: Validates full name, email regex format, minimum password length (8 characters), matching confirmation password, and checks that the email is not already registered before saving to SQLite.
- `authenticate_user(...)`: Verifies credentials and returns a safe user dictionary (without `password_hash` or `password_salt`) to store in `st.session_state["authenticated_user"]`.

### `device_info.py` (Automatic Machine & Environment Detection)
Runs `collect_device_info()` after login to identify the **machine running Python** and classify the execution environment via `detect_execution_environment()`:
- Displays **`Cloud Host`** when running inside Streamlit Community Cloud (`/mount/src`, `STREAMLIT_SHARING_MODE`, `STREAMLIT_CLOUD`), a container (`/.dockerenv`, `/proc/1/cgroup`), or a cloud VM hypervisor (e.g., `Amazon EC2` DMI).
- Displays **`Local Machine`** when running directly on a user's Ubuntu/Linux or Windows PC.
- Displays **`Remote Agent`** only when the user registers and selects a connected remote agent.
- Uses `socket.gethostname()`, `platform.system()`, `platform.architecture()`, `getpass.getuser()`, and `psutil.boot_time()`.
- On Linux, reads `/etc/os-release` for the friendly OS name, `/proc/cpuinfo` for the CPU model, and `/sys/class/dmi/id/` (`sys_vendor`, `product_name`) for manufacturer and model.
- On Windows, runs safe PowerShell CIM queries (`Win32_ComputerSystem` and `Win32_Processor`) when available.
- **Practical example**: If any system call is restricted inside a cloud container, SystemPulse safely returns `"Not available"` instead of crashing.

### `agent/remote_agent.py`, `backend/main.py` & `backend_client.py` (Dual-Mode Remote Monitoring)
- `backend/main.py` is a **FastAPI** Backend API providing authenticated user login/registration (`user_sessions`), per-device token management (`remote_agents`), Pydantic-validated telemetry ingestion (`POST /api/v1/ingest`), and user-scoped retrieval of snapshots, historical metrics, alerts, and settings.
- `agent/remote_agent.py` runs locally on your Ubuntu or Windows computer, gathers telemetry with the same `device_info`, `monitor`, and `services` modules, and posts JSON over **HTTPS** with a Bearer device token.
- `backend_client.py` lets the Streamlit Dashboard (for example, on Streamlit Community Cloud with `SYSTEMPULSE_BACKEND_URL` configured) communicate securely over HTTPS with the FastAPI Backend so you can monitor your personal computers remotely (`Connected Remote Device`).

### `monitor.py` (How `psutil` Collects Metrics)
`psutil` (Process and System Utilities) is a Python library that talks to the operating system kernel to read resource numbers without needing to parse messy text commands:
- `collect_cpu_metrics()`: Calls `psutil.cpu_percent(interval=0.2)` for overall CPU %, `psutil.cpu_percent(percpu=True)` for each core, and `os.getloadavg()` on Linux/Unix.
- `collect_ram_metrics()`: Calls `psutil.virtual_memory()` and `psutil.swap_memory()` for total, used, available, and percentage RAM.
- `collect_disk_metrics()`: Loops over `psutil.disk_partitions(all=False)`, filters out pseudo-filesystems (`squashfs`, `tmpfs`, `devtmpfs`, `/snap/`), and calls `psutil.disk_usage(mountpoint)` on each real partition.
- `calculate_network_speeds()`: Operating systems count total bytes sent/received since boot (`psutil.net_io_counters()`). To get speed (bytes/sec), SystemPulse saves the previous `(bytes_sent, bytes_recv, timestamp)` in `st.session_state` and computes:
  `speed = (current_bytes - previous_bytes) / elapsed_seconds`.
  On the very first reading, there is no previous reading yet, so it displays `"Calculating..."` / `"Capturing baseline speed..."` rather than inventing a fake speed.
- `collect_top_processes()`: Uses `psutil.process_iter()` to fetch `pid`, `name`, `cpu_percent`, `memory_percent`, `memory_info`, and `status`. It intentionally does **not** fetch `cmdline` so command-line flags or secrets are never exposed.

### `services.py` (Read-Only Service & Log Checks)
- **Linux Services**: Runs `systemctl show <service> --property=LoadState,ActiveState,SubState,Description --no-pager` using `subprocess.run(..., shell=False)` and strict regex validation (`^[A-Za-z0-9_.@-]{1,64}$`).
  - If `LoadState=not-found` (even after checking common aliases like `ssh`/`sshd` or `mysql`/`mariadb`), it reports **Not Installed** instead of falsely saying **Stopped**.
- **Windows Services**: Uses `psutil.win_service_get(name)` (read-only).
- **System Logs**: Runs read-only `journalctl -n <limit>` on Linux or `Get-WinEvent` on Windows. If the user lacks permission (for example, not in `systemd-journal`), it displays a helpful message instead of crashing.

### `alerts.py` (Heuristic Score & Alert Deduplication)
- `compute_overall_health()`: Starts at `100` and subtracts points for `WARNING`/`CRITICAL` CPU, RAM, or Disk, and for installed services that are `Stopped` (`Not Installed` services are not penalized).
- `evaluate_and_record_alerts()`: Compares current severity against the last stored severity in the SQLite `alert_states` table.
  - **Practical example**: If CPU stays at `85%` (`WARNING`) across 10 refreshes, SystemPulse creates **only 1 alert** when it enters `WARNING`, and creates a `RECOVERY` record when CPU drops back below `80%`.

### `database.py` (Persistence Across Restarts)
- Initializes 7 SQLite tables (`users`, `devices`, `system_metrics`, `service_status`, `alert_history`, `alert_states`, `monitoring_config`).
- Uses `PRAGMA foreign_keys = ON` and `PRAGMA journal_mode = WAL`.
- Stores all timestamps in UTC ISO-8601 format (`datetime.now(timezone.utc).isoformat()`) and converts them to the host's local timezone for display.
- Rate-limits writes using `get_latest_metric_timestamp()` so clicking around pages does not flood the database, and deletes expired records older than `retention_days`.

### `reports.py` (CSV Exports)
Converts stored SQLite metric and alert lists into Pandas DataFrames and generates downloadable UTF-8 CSV bytes with filenames like `systempulse_cpu_<hostname>_YYYYMMDD_HHMMSS.csv`.
