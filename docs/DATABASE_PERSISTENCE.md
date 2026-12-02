# Database Persistence & Safe Migration Guide

This document explains why cloud user accounts previously failed to persist across deployments, how SystemPulse stores persistent data now, and how to deploy updates or recover databases safely without ever losing user accounts or monitoring history.

---

## 1. Root Cause of Previous User Login Loss

Cloud container platforms use **ephemeral local filesystems** unless an external database or mounted persistent volume is configured:

- **Render (`https://systempulse-system-monitor.onrender.com`)**: Verified live `/health` returned `"storage_mode": "ephemeral_warning"`. Without `DATABASE_URL` (PostgreSQL) or a paid Render Persistent Disk mounted under `/var/data`, every container sleep, restart, or GitHub-triggered redeploy wiped the container's local SQLite file (`data/systempulse.db`). Previously registered users disappeared and had to re-register.
- **Streamlit Community Cloud (`https://systempulse.streamlit.app/`)**: Resets temporary app mounts on redeployment or sleep. If Streamlit runs standalone without `SYSTEMPULSE_BACKEND_URL` or `DATABASE_URL`, local SQLite files do not survive redeployments.

Meanwhile, your **local workstation database** at `data/systempulse.db` remained completely intact with its existing user, device, telemetry, and alert records.

---

## 2. Database Architecture (Local SQLite vs Cloud PostgreSQL)

SystemPulse uses a unified SQLAlchemy Core layer ([`db_schema.py`](../db_schema.py) and [`database.py`](../database.py)) supporting both backends identically:

| Environment | Database Engine | Configuration | Data Survives Redeploys? |
|---|---|---|---|
| **Local Workstation / Single Host** | **SQLite** (`data/systempulse.db`) | Default (`DATABASE_URL` unset) | Yes (stored permanently on local disk) |
| **Render FastAPI Backend (Cloud)** | **PostgreSQL** (recommended) | Set `DATABASE_URL` (`postgresql://...`) or use [`render.yaml`](../render.yaml) | **Yes** |
| **Render FastAPI Backend (Alternative)** | **SQLite on Render Persistent Disk** | Paid Starter plan + `/var/data` disk (`RENDER_DISK_PATH=/var/data`) | **Yes** |
| **Streamlit Community Cloud (Remote Mode)** | Connects to FastAPI Backend via HTTPS | `SYSTEMPULSE_BACKEND_URL` in Streamlit Secrets | **Yes** (when Backend uses PostgreSQL / Disk) |
| **Streamlit Community Cloud (Standalone Mode)** | **PostgreSQL** | Set `DATABASE_URL` in Streamlit Secrets | **Yes** |

### Strict No-Silent-Fallback Guarantee
- When `DATABASE_URL` is set (`env` or Streamlit Secrets), `config.get_database_url()` normalizes `postgres://` and `postgresql://` to `postgresql+psycopg://` and connects strictly to PostgreSQL.
- SystemPulse **never** silently falls back from a configured PostgreSQL URL to an empty local SQLite file.
- When `SYSTEMPULSE_REQUIRE_PERSISTENT_DB=true` is set in Render (enabled by default in [`render.yaml`](../render.yaml)), startup aborts loudly instead of running on temporary Render storage.

---

## 3. Safe Versioned Migrations & Pre-Migration Backups

Every schema initialization (`init_db()` / FastAPI lifespan) invokes [`migrations_manager.run_safe_migrations()`](../migrations_manager.py):

1. **Pre-migration verified SQLite backup**: Whenever pending migrations are needed for an existing non-empty SQLite file, `backup_sqlite_database()` uses SQLite's online backup API (`sqlite3.Connection.backup`) to write a uniquely timestamped snapshot in `data/backups/`, then verifies it with `PRAGMA integrity_check;`. Existing backups are never overwritten.
2. **Non-destructive additive DDL only**: Tables are created with `checkfirst=True` (never dropped or truncated), and new columns (such as `remote_agents.machine_fingerprint`) are added via `ALTER TABLE ... ADD COLUMN` only after inspecting existing columns.
3. **Versioned `schema_migrations` tracking**: Applied versions (`1: 0001_initial_schema`, `2: 0002_add_remote_agents_machine_fingerprint`, `3: 0003_ensure_indexes`) are recorded transactionally so migrations are idempotent and never re-run unnecessarily.
4. **Alembic support**: [`alembic.ini`](../alembic.ini) and [`migrations/`](../migrations/) share the exact canonical `db_schema.metadata` for PostgreSQL and SQLite migrations.

---

## 4. Safe Cloud Deployment Checklist (Zero Data Loss)

### One-Time Cloud Persistence Setup (Neon PostgreSQL + Render + Streamlit)
1. Copy your **Neon PostgreSQL** connection string (`postgresql://neondb_owner:...@...-pooler.<region>.aws.neon.tech/neondb?sslmode=require`).
   - Both Neon's **pooled** (`-pooler`) and **direct** SSL endpoints are supported (`postgresql+psycopg://` with `sslmode=require`, `pool_pre_ping=True`, `pool_recycle=280`, and `prepare_threshold=None` for PgBouncer transaction pooling).
2. In your **Render Web Service → Environment**, set:
   - `DATABASE_URL=<your Neon connection string>` (make sure any old/unused Render-managed `DATABASE_URL` is replaced and `render.yaml` does not bind a Render `fromDatabase` database).
   - `SYSTEMPULSE_REQUIRE_PERSISTENT_DB=true`
3. In **Streamlit Community Cloud (App Settings → Secrets)**, set:
   ```toml
   SYSTEMPULSE_BACKEND_URL = "https://systempulse-system-monitor.onrender.com"
   ```
   (Streamlit Remote Mode routes all login, registration, config, device, and telemetry calls over HTTPS to the Render FastAPI backend, sharing the same Neon database without needing Neon credentials on Streamlit Cloud.)
4. Redeploy Render and verify:
   - `GET /health` -> `{"status": "ok", "storage_mode": "persistent", "database_backend": "postgresql"}`
   - `GET /health?check_db=true` -> includes `"database_connected": true`

### Before Deploying Future Code Changes
1. Take a PostgreSQL snapshot / dump (or local SQLite backup) before running new schema migrations:
   ```bash
   pg_dump "$DATABASE_URL" -Fc -f systempulse_pre_deploy.dump
   ```
2. Push tested code to GitHub (Render and Streamlit Cloud auto-redeploy using the same `DATABASE_URL`; existing users, password hashes, devices, metrics, and alerts remain intact).
3. Verify `/health` after deploy reports `"storage_mode": "persistent"`.

---

## 5. Backup & Recovery Commands

### Local SQLite Backup & Restore
```bash
# Create an integrity-verified backup cleanly using SystemPulse's helper
.venv/bin/python -c "from pathlib import Path; from migrations_manager import backup_sqlite_database; print(backup_sqlite_database(Path('data/systempulse.db')))"

# Inspect integrity and row counts (read-only)
sqlite3 -readonly data/systempulse.db "PRAGMA integrity_check; SELECT COUNT(*) FROM users; SELECT COUNT(*) FROM remote_agents;"
```

### PostgreSQL Backup, Restore & Alembic Migrations
```bash
# Logical backup before major schema changes
pg_dump "$DATABASE_URL" -Fc -f systempulse_backup_$(date +%Y%m%d).dump

# Restore from a dump into a fresh PostgreSQL database
pg_restore --clean --if-exists -d "$DATABASE_URL" systempulse_backup_YYYYMMDD.dump

# Preview SQL generated by Alembic for PostgreSQL without modifying the DB
.venv/bin/alembic upgrade head --sql

# Apply Alembic migrations explicitly against DATABASE_URL
.venv/bin/alembic upgrade head
```

---

## 6. Migrating Existing Local SQLite Data to PostgreSQL

Use [`scripts/migrate_sqlite_to_postgres.py`](../scripts/migrate_sqlite_to_postgres.py) to transfer an existing local `data/systempulse.db` into PostgreSQL while preserving user IDs, emails, PBKDF2 password hashes/salts, devices, remote agent tokens, telemetry history, alerts, and settings:

```bash
# 1. Read-only dry run (inspect source SQLite counts vs target PostgreSQL)
.venv/bin/python scripts/migrate_sqlite_to_postgres.py \
  --sqlite-path data/systempulse.db \
  --database-url "$DATABASE_URL" \
  --dry-run

# 2. Execute migration (creates verified SQLite backup first; refuses writes without --yes)
.venv/bin/python scripts/migrate_sqlite_to_postgres.py \
  --sqlite-path data/systempulse.db \
  --database-url "$DATABASE_URL" \
  --yes
```

Key safety guarantees:
- Takes an integrity-verified SQLite backup under `data/backups/` before starting and reads the source SQLite file in read-only mode (`mode=ro`).
- Safe against duplicate runs (`ON CONFLICT` / natural-key deduplication skips previously imported rows without overwriting passwords).
- Synchronizes PostgreSQL `SERIAL` sequences (`pg_get_serial_sequence`) after explicit-ID inserts so subsequent registrations and metrics never collide.
