# Backend Deployment Guide (FastAPI on Render)

> **Verification Notice:** Local FastAPI startup, all API endpoints, agent heartbeats, metrics ingestion/retrieval, and Streamlit integration were verified locally on Ubuntu via `pytest` (`TestClient` and live `uvicorn` subprocess tests). Live deployment to Render's cloud platform was **not** executed in this workspace.

---

## 1. Why a Separate Backend Is Needed

Streamlit Community Cloud hosts the **dashboard UI**, but it cannot accept incoming HTTP telemetry requests from remote agents and resets local files whenever the app sleeps or redeploys.

Deploying `backend/main.py` on **Render** (or another HTTPS Python host) gives you:
- An always-reachable `https://` API endpoint for your Ubuntu/Windows agents (`agent/remote_agent.py`)
- Authenticated user login, device registration, heartbeat tracking, and metrics retrieval
- Persistent storage (when configured with a Render Persistent Disk or external database)

---

## 2. Persistent Storage Architecture (PostgreSQL Recommended)

**Do not assume Render's free temporary filesystem stores SQLite data permanently.**

- **Render Free Web Services** use an **ephemeral filesystem** — any local SQLite file (`./data/systempulse.db`) is wiped when the container restarts, sleeps, or redeploys. That causes previously registered users to disappear after updates.
- **Neon PostgreSQL via `DATABASE_URL` (Recommended)**: Configuring `DATABASE_URL` with your Neon connection string (`?sslmode=require`, either pooled `-pooler` or direct) stores all user accounts, password hashes, devices, and metrics externally in Neon so they survive every GitHub push, redeploy, and container restart.
- **Render Persistent Disk (Alternative)**: Mounting a disk at `/var/data` (`RENDER_DISK_PATH=/var/data` or `SYSTEMPULSE_DB_PATH=/var/data/systempulse.db`) on a paid Starter plan also preserves SQLite across restarts.
- `backend/db.py` checks `is_ephemeral_render_filesystem()` on startup, exposes `database_backend` and `storage_mode` on `GET /health` (plus live SQL connectivity check on `GET /health?check_db=true`), and enforces strict persistence when `SYSTEMPULSE_REQUIRE_PERSISTENT_DB=true`.

See [docs/DATABASE_PERSISTENCE.md](DATABASE_PERSISTENCE.md) for the complete migration, backup, and zero-data-loss deployment guide.

---

## 3. FastAPI Endpoints Overview

| Method & Path | Auth Required | Purpose |
|---|---|---|
| `GET /health` | None | Backend availability & storage mode check |
| `POST /api/v1/auth/register` | None | Register dashboard user account |
| `POST /api/v1/auth/login` | None | Authenticate user and receive Bearer session token |
| `POST /api/devices/register` | User Bearer Token | Register a remote device and return one-time device token |
| `GET /api/devices` | User Bearer Token | List user's registered devices & connection status |
| `GET /api/devices/{device_id}/metrics` | User Bearer Token | Retrieve stored historical metrics for an owned device |
| `POST /api/devices/heartbeat` | Device Bearer Token | Update device `Online` status & `last_seen_at` |
| `POST /api/metrics` | Device Bearer Token | Submit validated system metrics from local agent |

---

## 4. Deploy to Render + Neon PostgreSQL (Step-by-Step)

### Option A: Using `render.yaml` Blueprint + Neon PostgreSQL
1. In your **Neon Console**, copy the project connection string (`postgresql://neondb_owner:...@...-pooler.<region>.aws.neon.tech/neondb?sslmode=require`). Both Neon's **pooled** (`-pooler`) and **direct** SSL URLs are supported cleanly (`psycopg` v3 with `sslmode=require`, `pool_pre_ping=True`, `pool_recycle=280`, and `prepare_threshold=None` for PgBouncer compatibility).
2. Log in to [render.com](https://render.com/) → **New +** → **Blueprint** and connect `Johnwickx812/systempulse-system-monitor`.
3. `render.yaml` configures `DATABASE_URL` with `sync: false` and `SYSTEMPULSE_REQUIRE_PERSISTENT_DB=true` (and no conflicting Render PostgreSQL database). When prompted (or in **Service → Environment**), paste your Neon `DATABASE_URL`.
4. Click **Apply** and verify:
   - `GET /health` -> `{"status": "ok", "storage_mode": "persistent", "database_backend": "postgresql"}`
   - `GET /health?check_db=true` -> includes `"database_connected": true`

### Option B: Manual Render Web Service + Neon PostgreSQL
1. Copy your Neon connection string (`postgresql://...sslmode=require`).
2. On Render: **New +** → **Web Service** → Connect `Johnwickx812/systempulse-system-monitor`.
3. Configure:
   - **Runtime**: `Python 3`
   - **Build Command**: `pip install --upgrade pip && pip install -r backend/requirements.txt`
   - **Start Command**: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path**: `/health`
4. Add Environment Variables:
   - `DATABASE_URL=<your-neon-postgresql-connection-string>`
   - `SYSTEMPULSE_REQUIRE_PERSISTENT_DB=true`
   - Make sure no Render-managed `DATABASE_URL` from an unused Render PostgreSQL database overrides Neon.
5. Deploy and copy your live HTTPS URL (for example `https://systempulse-system-monitor.onrender.com`).

---

## 5. Connect Streamlit Community Cloud to the Backend

1. Open your deployed app on [share.streamlit.io](https://share.streamlit.io/).
2. Go to **App Settings → Secrets**.
3. Add your Render HTTPS URL (nothing else is needed):
   ```toml
   SYSTEMPULSE_BACKEND_URL = "https://systempulse-backend.onrender.com"
   ```
4. Save and reboot the Streamlit app.

---

## 6. Connect Your Personal Linux Computer (One-Time Setup)

You do **not** need to generate or copy-paste device tokens manually.

1. Open your Streamlit Community Cloud dashboard, register an account, and log in.
2. Run the one-time installer on your Ubuntu/Linux machine:
   ```bash
   git clone https://github.com/Johnwickx812/systempulse-system-monitor.git
   cd systempulse-system-monitor
   bash scripts/install_linux_agent.sh --server https://systempulse-system-monitor.onrender.com
   ```
3. Enter your SystemPulse email and password once. The script automatically registers your host, saves `0600` credentials to `~/.config/systempulse/agent_credentials.json`, and starts `systempulse-agent.service` (`systemd --user`).
4. Every time you log into Streamlit Community Cloud, your registered Linux machine is discovered and displayed automatically.
5. **Uninstall anytime**:
   ```bash
   bash ~/.local/share/systempulse-agent/scripts/uninstall_linux_agent.sh
   ```
   See [docs/LINUX_AGENT.md](LINUX_AGENT.md) for prerequisites, service status/logs commands, and troubleshooting.

---

## 7. Security Best Practices

- **HTTPS only**: Render provides automatic TLS (`https://`); `agent/remote_agent.py` and `backend_client.py` block unencrypted `http://` for remote hosts.
- **No plaintext tokens**: Device tokens and session tokens are hashed with SHA-256 in SQLite; raw device tokens are displayed only once at creation.
- **No remote command execution**: The agent only collects metrics and sends outbound JSON—it never listens for or executes remote commands.
- **Do not expose DB files**: Never commit `data/*.db` or `.env` files to GitHub.
