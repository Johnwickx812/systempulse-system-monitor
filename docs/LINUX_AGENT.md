# SystemPulse Linux Monitoring Agent Guide

This guide covers prerequisites, installation, registration, systemd operation, logs, uninstallation, and troubleshooting for the non-root SystemPulse Linux monitoring agent.

---

## 1. Prerequisites & Supported Python Versions

- **Operating System**: Ubuntu 22.04 / 24.04 / 26.04.1 LTS (or other systemd-based Linux distributions)
- **Python**: **Python 3.10 or newer** (verified on Ubuntu 26.04.1 LTS with **Python 3.14.4**)
- **Virtual environment support**: `python3-venv` (if absent on clean Ubuntu/Debian, install with `sudo apt update && sudo apt install -y python3-venv`)
- **Required third-party dependencies**: Listed in [`agent/requirements.txt`](../agent/requirements.txt) (`psutil>=5.9.8` only — no SQLAlchemy, Streamlit, or database drivers are needed on the monitored host)
- **Bundled local agent modules**:
  - `agent/__init__.py`
  - `agent/remote_agent.py`
  - `agent/requirements.txt`
  - `backend_client.py`
  - `config.py`
  - `device_info.py`
  - `monitor.py`
  - `services.py`

---

## 2. Permissions & Security Model

- Runs strictly as a **non-root local Linux user** (no `sudo` required by the service).
- Installed under your home directory (`~/.local/share/systempulse-agent`).
- Configuration directory `~/.config/systempulse` is created with mode **`0700`**.
- Saved credentials `~/.config/systempulse/agent_credentials.json` are stored with mode **`0600`** and contain only the backend URL and scoped device Bearer token (your SystemPulse account password is never stored on disk).
- Collects only documented system telemetry (`psutil` hardware/CPU/RAM/disk/network/top process names + read-only `systemctl show` status checks).

---

## 3. One-Time Installation

### Option A: Using the Downloaded Installer from `~/Downloads`
1. Download the personalized installer from the SystemPulse dashboard (**One-Click Linux Installer (.sh)**), or download `scripts/install_linux_agent.sh`.
2. Run:
   ```bash
   bash ~/Downloads/install_systempulse_linux_agent.sh
   ```

### Option B: Running Directly from a Cloned Repository
```bash
git clone https://github.com/Johnwickx812/systempulse-system-monitor.git
cd systempulse-system-monitor
bash scripts/install_linux_agent.sh --server https://systempulse-system-monitor.onrender.com
```

### Installer Flags
- `--server URL`: FastAPI backend HTTPS URL (defaults to `https://systempulse-system-monitor.onrender.com`)
- `--email EMAIL`: Pre-fill your SystemPulse account email
- `--agent-name NAME`: Optional custom display name for this Linux device
- `--interval SEC`: Telemetry reporting interval in seconds (default `15`, minimum `5`)
- `--force-register`: Replace existing credentials and re-register cleanly (without `--force-register`, existing valid credentials are preserved automatically)
- `--no-systemd`: Skip configuring `systemd --user`

---

## 4. How Device Registration Works

1. The installer checks Python (`>= 3.10`), downloads the GitHub archive when run outside a cloned repository, locates the extracted repository root regardless of directory depth, and validates all required agent source files before modifying `~/.local/share/systempulse-agent`.
2. An isolated virtual environment (`~/.local/share/systempulse-agent/.venv`) is created and only `agent/requirements.txt` (`psutil>=5.9.8`) is installed, followed by an import smoke test.
3. If valid credentials already exist in `~/.config/systempulse/agent_credentials.json`, they are preserved unless you confirm overwrite or pass `--force-register`.
4. During initial registration, the agent prompts securely for your SystemPulse password, logs in once (`POST /api/v1/auth/login`), registers the device (`POST /api/devices/register`), immediately logs out the short-lived user session (`POST /api/v1/auth/logout`), and saves the scoped `device_token` (`0600`).
5. An initial telemetry snapshot (`POST /api/metrics`) is sent with automatic retries for Render free-tier cold starts.
6. Only **after** valid credentials are verified does the installer configure and enable `~/.config/systemd/user/systempulse-agent.service` (`Restart=always`, `RestartSec=10`).

---

## 5. Managing the Running Service

### Check Service Status
```bash
systemctl --user status systempulse-agent.service
```

### Inspect Live Logs
```bash
journalctl --user -u systempulse-agent.service -n 50 -f
```

### Restart the Service
```bash
systemctl --user restart systempulse-agent.service
```

### Uninstall the Agent
```bash
bash ~/.local/share/systempulse-agent/scripts/uninstall_linux_agent.sh
```
*(Or `bash scripts/uninstall_linux_agent.sh` from a cloned repository.)*

---

## 6. Troubleshooting

| Symptom / Message | Cause | Resolution |
|---|---|---|
| `python3-venv may be missing` | Clean Ubuntu lacks `python3-venv` | Run `sudo apt update && sudo apt install -y python3-venv`, then re-run installer. |
| Leftover errors from an older failed install | Old broken files copied into `~/.local/share/systempulse-agent` | Re-run the latest installer — it automatically cleans stale `.py` files in the install dir before copying, while preserving `~/.config/systempulse/agent_credentials.json`. |
| Initial snapshot timeout on Render | Render free tier waking from cold sleep | Wait ~30–60s; `agent/remote_agent.py` retries transient 502/503/timeouts automatically and `systemd` keeps running cleanly. |
| `HTTP error 401` in logs | Device token was revoked or rotated in Settings | Run `bash scripts/install_linux_agent.sh --force-register` or `~/.local/share/systempulse-agent/.venv/bin/python ~/.local/share/systempulse-agent/agent/remote_agent.py --rotate`. |
| `systemd --user session is unavailable` | Headless/non-DBus shell session | Enable lingering (`sudo loginctl enable-linger $USER`) or launch manually with `~/.local/share/systempulse-agent/.venv/bin/python ~/.local/share/systempulse-agent/agent/remote_agent.py`. |
