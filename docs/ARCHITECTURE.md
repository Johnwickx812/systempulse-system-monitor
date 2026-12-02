# SystemPulse – System Architecture

This document describes the technical architecture, data flows, and database schema of **SystemPulse** based on the implemented codebase.

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
    Browser["Web Browser (Desktop or Mobile)"] -->|"HTTP / WebSocket"| StreamlitApp["Streamlit Entrypoint (app.py)"]

    subgraph Presentation["Presentation Layer (views/)"]
        AuthUI["Login & Register Tabs"]
        NavSidebar["Sidebar Navigation & Logout"]
        DashPage["Dashboard (dashboard.py)"]
        SysInfoPage["System Info (system_information.py)"]
        ResPage["Resources & CSV (resource_monitoring.py)"]
        ProcPage["Processes (processes.py)"]
        SvcPage["Services (services.py)"]
        LogsPage["System Logs (system_logs.py)"]
        AlertPage["Alert History (alert_history.py)"]
        SettingsPage["Settings & Retention (settings.py)"]
    end

    StreamlitApp --> AuthUI
    StreamlitApp --> NavSidebar
    NavSidebar --> Presentation

    subgraph Core["Core Monitoring & Logic Layer"]
        AuthMod["auth.py (PBKDF2-HMAC-SHA256)"]
        DevMod["device_info.py (Host & Privilege Detection)"]
        MonMod["monitor.py (psutil Collectors)"]
        SvcMod["services.py (systemctl / win_service / journalctl)"]
        AlertMod["alerts.py (Heuristic Score & State Machine)"]
        RepMod["reports.py (Pandas CSV Export)"]
    end

    subgraph Storage["Persistence Layer"]
        DBMod["database.py (Parameterized SQLite API)"]
        SQLiteFile[("data/systempulse.db")]
    end

    subgraph HostOS["Host Operating System (Linux / Windows)"]
        Kernel["OS Kernel & Hardware Counters"]
        Systemd["systemd / journalctl / DMI"]
        WinAPI["Windows Services / PowerShell CIM / Event Log"]
    end

    AuthUI --> AuthMod
    AuthMod --> DBMod
    StreamlitApp --> DevMod
    StreamlitApp --> MonMod
    StreamlitApp --> SvcMod
    StreamlitApp --> AlertMod
    ResPage --> RepMod
    AlertPage --> RepMod
    SettingsPage --> RepMod
    AlertMod --> DBMod
    DBMod --> SQLiteFile

    DevMod --> HostOS
    MonMod --> Kernel
    SvcMod --> Systemd
    SvcMod --> WinAPI
```

---

## 2. Authentication Flow

Unauthenticated sessions cannot access any monitoring page or stored history.

```mermaid
sequenceDiagram
    actor User as Browser User
    participant App as app.py
    participant Auth as auth.py
    participant DB as database.py / SQLite

    User->>App: Open SystemPulse URL
    App->>App: Check st.session_state["authenticated_user"]
    alt Not authenticated
        App-->>User: Render Login / Register Screen only
        User->>App: Submit Registration (Name, Email, Password, Confirm)
        App->>Auth: register_user()
        Auth->>Auth: Validate fields & email regex
        Auth->>DB: get_user_by_email()
        alt Email already exists
            DB-->>Auth: Existing row
            Auth-->>User: Show error (duplicate rejected)
        else New email
            Auth->>Auth: Generate 16-byte salt + PBKDF2-HMAC-SHA256 hash
            Auth->>DB: create_user() + default monitoring_config
            Auth-->>User: Registration success message
        end
        User->>App: Submit Login (Email, Password)
        App->>Auth: authenticate_user()
        Auth->>DB: get_user_by_email()
        Auth->>Auth: hmac.compare_digest(computed, stored)
        alt Valid credentials
            Auth-->>App: Safe user dict (no password hash)
            App->>App: Store user in st.session_state
            App-->>User: Rerun and load Dashboard
        else Invalid credentials
            Auth-->>User: Clear error message
        end
    end
```

---

## 3. Monitoring Data & Alert Flow

```mermaid
flowchart LR
    Trigger["Initial Login / Manual Refresh / Timed st.fragment"] --> Config["Load User Config (database.py)"]
    Config --> Collect["Collect Live Telemetry"]
    Collect --> Dev["device_info.collect_device_info()"]
    Collect --> Snap["monitor.collect_system_snapshot()"]
    Collect --> Svc["services.check_services()"]

    Dev --> UpsertDev["upsert_device() in SQLite"]
    Snap --> Health["alerts.compute_overall_health()"]
    Svc --> Health

    Health --> RateCheck{"Elapsed >= refresh_interval_sec OR Refresh Now?"}
    RateCheck -->|"Yes"| SaveMetrics["insert_system_metric() & insert_service_statuses()"]
    RateCheck -->|"No"| RenderUI["Render Selected Page (views/*.py)"]
    SaveMetrics --> AlertEval["alerts.evaluate_and_record_alerts()"]
    AlertEval --> StateDiff{"Severity changed from alert_states?"}
    StateDiff -->|"Yes (Warn/Crit/Recovery)"| InsertAlert["insert_alert() & upsert_alert_state()"]
    StateDiff -->|"No"| RenderUI
    InsertAlert --> RenderUI
```

---

## 4. Dual-Mode Remote Architecture (Ubuntu / Windows → FastAPI Backend → Streamlit Cloud)

Because browser JavaScript cannot access a visitor's local OS and Streamlit Community Cloud neither exposes incoming REST endpoints nor provides permanent local disk, remote device monitoring separates the **Backend API** (`backend/main.py`) from the **Streamlit Dashboard** (`app.py`):

```mermaid
flowchart LR
    LocalPC["User Ubuntu / Windows PC (agent/remote_agent.py)"] -->|"Outbound HTTPS POST /api/v1/ingest + Device Token"| ReverseProxy["TLS Reverse Proxy (Nginx / Caddy / Cloud LB)"]
    ReverseProxy --> FastAPI["FastAPI Backend API (backend/main.py)"]
    FastAPI -->|"SHA-256 Token Check + Parameterized SQL"| SharedDB[("Persistent SQLite DB (data/systempulse.db)")]
    StreamlitCloud["Streamlit Cloud Dashboard (app.py + backend_client.py)"] -->|"HTTPS + User Bearer Session Token"| ReverseProxy
    FastAPI -->|"Snapshots, History, Alerts & Config"| StreamlitCloud
```

- **Mode 1 (`Local Machine`)**: `SYSTEMPULSE_BACKEND_URL` is unset; Streamlit reads/writes local SQLite directly.
- **Mode 2 (`Connected Remote Device`)**: `SYSTEMPULSE_BACKEND_URL` points to the FastAPI Backend over HTTPS; users register/log in against the backend (`user_sessions`), generate per-device tokens (`remote_agents`), and view live + historical telemetry for multiple connected devices.
- **Mode 3 (`Cloud Host`)**: When hosted on Streamlit Cloud with no remote device selected/connected, Streamlit displays the Cloud Host's actual container metrics clearly labeled `Cloud Host`.

- **Token Security**: Raw user session tokens and device tokens are never stored in plaintext; SQLite stores only SHA-256 hashes (`user_sessions.token_hash`, `remote_agents.token_hash`).
- **Transport Security**: Both `agent/remote_agent.py` and `backend_client.py` refuse plain `http://` URLs for non-localhost destinations.

---

## 5. SQLite Database Schema

All tables associate monitoring data with `user_id` (and `device_id` where applicable) and cascade deletions cleanly.

```mermaid
erDiagram
    users ||--o{ devices : owns
    users ||--|| monitoring_config : configures
    users ||--o{ system_metrics : records
    users ||--o{ service_status : records
    users ||--o{ alert_history : receives
    devices ||--o{ system_metrics : produces
    devices ||--o{ service_status : reports
    devices ||--o{ alert_history : triggers
    devices ||--o{ alert_states : tracks
    users ||--o{ remote_agents : registers
    remote_agents ||--o| remote_snapshots : caches

    remote_agents {
        int id PK
        int user_id FK
        int device_id FK
        text agent_name
        text token_hash UK
        text token_prefix
        text last_seen_at
        text created_at
        int is_revoked
    }

    remote_snapshots {
        int agent_id PK
        int user_id FK
        int device_id FK
        text device_info_json
        text snapshot_json
        text services_json
        text processes_json
        text health_json
        text updated_at
    }

    users {
        int id PK
        text full_name
        text email UK
        text password_hash
        text password_salt
        text created_at
    }

    devices {
        int id PK
        int user_id FK
        text hostname
        text os_name
        text os_version
        text architecture
        text manufacturer
        text model
        text processor
        int cpu_cores
        int total_ram_bytes
        text os_username
        int is_admin
        text boot_time_utc
        text first_seen_at
        text last_seen_at
    }

    system_metrics {
        int id PK
        int user_id FK
        int device_id FK
        text recorded_at
        real cpu_percent
        real ram_percent
        int ram_used_bytes
        int ram_total_bytes
        real disk_percent
        text disk_details_json
        int net_bytes_sent
        int net_bytes_recv
        real net_upload_bps
        real net_download_bps
        int uptime_seconds
        text overall_status
    }

    service_status {
        int id PK
        int user_id FK
        int device_id FK
        text recorded_at
        text service_name
        text status
        text details
    }

    alert_history {
        int id PK
        int user_id FK
        int device_id FK
        text created_at
        text alert_type
        text metric_or_service
        text actual_value
        text threshold_value
        text severity
        text message
    }

    alert_states {
        int user_id PK
        int device_id PK
        text target_key PK
        text last_severity
        text updated_at
    }

    monitoring_config {
        int user_id PK
        real cpu_warning
        real cpu_critical
        real ram_warning
        real ram_critical
        real disk_warning
        real disk_critical
        int refresh_interval_sec
        int auto_refresh
        int retention_days
        text monitored_services
        text updated_at
    }
```

---

## 5. Key Design Decisions

1. **Controlled Database Writes**: Streamlit reruns the Python script whenever a user clicks a widget. Writing to SQLite on every rerun would create noisy duplicate rows. SystemPulse checks `get_latest_metric_timestamp()` and only writes a new historical sample when `refresh_interval_sec` has elapsed (or when **Refresh Now** is clicked).
2. **Timed Fragment Auto-Refresh**: When auto-refresh is enabled in Settings, `app.py` wraps live pages (`Dashboard`, `Resource Monitoring`, `Processes`, `Services`) in `@st.fragment(run_every=interval)`. Static/form pages (`Settings`, `System Logs`, `Alert History`, `System Information`) are excluded so typing in forms is never interrupted.
3. **Read-Only Subprocess Safety**: Service checks and log queries never accept raw shell commands. They validate inputs with allowlists (`SERVICE_NAME_PATTERN`) and execute fixed commands with `subprocess.run(..., shell=False)`.
4. **Safe Localhost Default**: `.streamlit/config.toml` sets `address = "127.0.0.1"` so the app is not accidentally exposed on `0.0.0.0` before TLS/authentication hardening is configured.
