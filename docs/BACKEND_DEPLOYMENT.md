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

## 2. Important Storage Warning on Render

**Do not assume Render's free temporary filesystem stores SQLite data permanently.**

- **Render Free Web Services** use an **ephemeral filesystem** — any SQLite file stored in `./data/systempulse.db` is wiped when the container restarts, sleeps, or redeploys.
- **Render Persistent Disk** (configured in `render.yaml` at `/var/data/systempulse.db`) preserves SQLite data across restarts and redeploys, and requires a **paid Starter plan** (currently ~\$7/month + ~\$0.25/GB/month for disk).
- `backend/db.py` checks `is_ephemeral_render_filesystem()` on startup and sets `/health` `"storage_mode": "ephemeral_warning"` if running on Render without a persistent disk mount.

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

## 4. Deploy to Render (Step-by-Step)

### Option A: Using `render.yaml` Blueprint (Recommended with Persistent Disk)
1. Push your repository to GitHub (`https://github.com/Johnwickx812/systempulse-system-monitor`).
2. Log in to [render.com](https://render.com/) → **New +** → **Blueprint**.
3. Connect `Johnwickx812/systempulse-system-monitor`. Render reads `render.yaml` automatically.
4. Review the **Starter** plan + `/var/data` persistent disk (`SYSTEMPULSE_DB_PATH=/var/data/systempulse.db`) and click **Apply**.

### Option B: Manual Render Web Service Setup
1. **New +** → **Web Service** → Connect `Johnwickx812/systempulse-system-monitor`.
2. Configure:
   - **Runtime**: `Python 3`
   - **Build Command**: `pip install --upgrade pip && pip install -r backend/requirements.txt`
   - **Start Command**: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path**: `/health`
3. Add a **Persistent Disk** mounted at `/var/data` and set Environment Variable:
   - `SYSTEMPULSE_DB_PATH=/var/data/systempulse.db`
   - `RENDER_DISK_PATH=/var/data`
4. Deploy and copy your live HTTPS URL (for example `https://systempulse-backend.onrender.com`).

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

## 6. Connect Your Personal Ubuntu or Windows Computer

1. Open your Streamlit Community Cloud dashboard, register an account, and log in.
2. Go to **Settings → Remote Monitoring Agents**, enter a name (e.g. `My Ubuntu Laptop`), and click **Generate Remote Agent Token**.
3. Copy the one-time token (never commit it to Git or share it publicly).
4. Run the lightweight agent on your computer:

   **Ubuntu / Linux:**
   ```bash
   cd systempulse
   source .venv/bin/activate
   python3 agent/remote_agent.py --server https://systempulse-backend.onrender.com --token "<YOUR_DEVICE_TOKEN>"
   ```

   **Windows (PowerShell):**
   ```powershell
   cd systempulse
   .\.venv\Scripts\Activate.ps1
   python agent\remote_agent.py --server https://systempulse-backend.onrender.com --token "<YOUR_DEVICE_TOKEN>"
   ```

5. Switch the sidebar target to **`Connected Remote Device`** to view live metrics, charts, processes, services, and CSV exports from your computer.

---

## 7. Security Best Practices

- **HTTPS only**: Render provides automatic TLS (`https://`); `agent/remote_agent.py` and `backend_client.py` block unencrypted `http://` for remote hosts.
- **No plaintext tokens**: Device tokens and session tokens are hashed with SHA-256 in SQLite; raw device tokens are displayed only once at creation.
- **No remote command execution**: The agent only collects metrics and sends outbound JSON—it never listens for or executes remote commands.
- **Do not expose DB files**: Never commit `data/*.db` or `.env` files to GitHub.
