"""SQLite persistence layer for SystemPulse.

Handles schema initialization, transactions, parameterized queries, UTC timestamp
conversion, user/device records, metric history, service status, alerts, and settings.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import platform
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from config import (
    DEFAULT_LINUX_SERVICES,
    DEFAULT_REFRESH_INTERVAL_SEC,
    DEFAULT_RETENTION_DAYS,
    DEFAULT_THRESHOLDS,
    DEFAULT_WINDOWS_SERVICES,
    REMOTE_AGENT_ONLINE_WINDOW_SEC,
    get_db_path,
)


class DatabaseError(Exception):
    """Raised when a SQLite database operation fails."""


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def format_utc_to_local(utc_iso: str | None) -> str:
    """Convert a UTC ISO-8601 timestamp string into a readable local-time string."""
    if not utc_iso:
        return "Not available"
    try:
        dt = datetime.fromisoformat(utc_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone()
        return local_dt.strftime("%Y-%m-%d %H:%M:%S %Z")
    except ValueError:
        return utc_iso


def default_services_for_os() -> list[str]:
    """Return the default service list matching the current operating system."""
    if platform.system().lower() == "windows":
        return list(DEFAULT_WINDOWS_SERVICES)
    return list(DEFAULT_LINUX_SERVICES)


@contextmanager
def get_connection(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Provide a transactional SQLite connection with foreign keys enabled."""
    path = Path(db_path) if db_path is not None else get_db_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
    except sqlite3.Error as exc:
        raise DatabaseError(f"Unable to connect to SQLite database: {exc}") from exc

    try:
        yield conn
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Database transaction failed: {exc}") from exc
    finally:
        conn.close()


def init_db(db_path: Path | str | None = None) -> None:
    """Create all required tables and indexes if they do not already exist."""
    schema_sql = """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        full_name TEXT NOT NULL,
        email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        password_salt TEXT NOT NULL,
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS user_sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS devices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        hostname TEXT NOT NULL,
        os_name TEXT NOT NULL,
        os_version TEXT,
        architecture TEXT,
        manufacturer TEXT,
        model TEXT,
        processor TEXT,
        cpu_cores INTEGER,
        total_ram_bytes INTEGER,
        os_username TEXT,
        is_admin INTEGER NOT NULL DEFAULT 0,
        boot_time_utc TEXT,
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        UNIQUE (user_id, hostname, os_name)
    );

    CREATE TABLE IF NOT EXISTS system_metrics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        device_id INTEGER NOT NULL,
        recorded_at TEXT NOT NULL,
        cpu_percent REAL NOT NULL,
        ram_percent REAL NOT NULL,
        ram_used_bytes INTEGER NOT NULL,
        ram_total_bytes INTEGER NOT NULL,
        disk_percent REAL,
        disk_details_json TEXT,
        net_bytes_sent INTEGER NOT NULL,
        net_bytes_recv INTEGER NOT NULL,
        net_upload_bps REAL NOT NULL,
        net_download_bps REAL NOT NULL,
        uptime_seconds INTEGER,
        overall_status TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
    );

    CREATE INDEX IF NOT EXISTS idx_metrics_user_device_time
        ON system_metrics (user_id, device_id, recorded_at DESC);

    CREATE TABLE IF NOT EXISTS service_status (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        device_id INTEGER NOT NULL,
        recorded_at TEXT NOT NULL,
        service_name TEXT NOT NULL,
        status TEXT NOT NULL,
        details TEXT,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
    );

    CREATE INDEX IF NOT EXISTS idx_services_user_device_time
        ON service_status (user_id, device_id, recorded_at DESC);

    CREATE TABLE IF NOT EXISTS alert_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        device_id INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        alert_type TEXT NOT NULL,
        metric_or_service TEXT NOT NULL,
        actual_value TEXT NOT NULL,
        threshold_value TEXT NOT NULL,
        severity TEXT NOT NULL,
        message TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
    );

    CREATE INDEX IF NOT EXISTS idx_alerts_user_device_time
        ON alert_history (user_id, device_id, created_at DESC);

    CREATE TABLE IF NOT EXISTS alert_states (
        user_id INTEGER NOT NULL,
        device_id INTEGER NOT NULL,
        target_key TEXT NOT NULL,
        last_severity TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (user_id, device_id, target_key),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS monitoring_config (
        user_id INTEGER PRIMARY KEY,
        cpu_warning REAL NOT NULL,
        cpu_critical REAL NOT NULL,
        ram_warning REAL NOT NULL,
        ram_critical REAL NOT NULL,
        disk_warning REAL NOT NULL,
        disk_critical REAL NOT NULL,
        refresh_interval_sec INTEGER NOT NULL,
        auto_refresh INTEGER NOT NULL DEFAULT 0,
        retention_days INTEGER NOT NULL,
        monitored_services TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS remote_agents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        device_id INTEGER,
        agent_name TEXT NOT NULL,
        machine_fingerprint TEXT,
        token_hash TEXT NOT NULL UNIQUE,
        token_prefix TEXT NOT NULL,
        last_seen_at TEXT,
        created_at TEXT NOT NULL,
        is_revoked INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL
    );

    CREATE TABLE IF NOT EXISTS remote_snapshots (
        agent_id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL,
        device_id INTEGER NOT NULL,
        device_info_json TEXT NOT NULL,
        snapshot_json TEXT NOT NULL,
        services_json TEXT NOT NULL,
        processes_json TEXT NOT NULL,
        health_json TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (agent_id) REFERENCES remote_agents(id) ON DELETE CASCADE,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
    );
    """
    with get_connection(db_path) as conn:
        conn.executescript(schema_sql)
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(remote_agents)").fetchall()}
        if "machine_fingerprint" not in cols:
            conn.execute("ALTER TABLE remote_agents ADD COLUMN machine_fingerprint TEXT")


# ---------------------------------------------------------------------------
# User queries
# ---------------------------------------------------------------------------

def create_user(
    full_name: str,
    email: str,
    password_hash: str,
    password_salt: str,
    db_path: Path | str | None = None,
) -> int:
    """Insert a new user and initialize their default monitoring configuration."""
    now = utc_now_iso()
    services_json = json.dumps(default_services_for_os())

    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO users (full_name, email, password_hash, password_salt, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (full_name, email.lower(), password_hash, password_salt, now),
        )
        user_id = int(cursor.lastrowid)
        conn.execute(
            """
            INSERT INTO monitoring_config (
                user_id, cpu_warning, cpu_critical, ram_warning, ram_critical,
                disk_warning, disk_critical, refresh_interval_sec, auto_refresh,
                retention_days, monitored_services, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                DEFAULT_THRESHOLDS["cpu_warning"],
                DEFAULT_THRESHOLDS["cpu_critical"],
                DEFAULT_THRESHOLDS["ram_warning"],
                DEFAULT_THRESHOLDS["ram_critical"],
                DEFAULT_THRESHOLDS["disk_warning"],
                DEFAULT_THRESHOLDS["disk_critical"],
                DEFAULT_REFRESH_INTERVAL_SEC,
                0,
                DEFAULT_RETENTION_DAYS,
                services_json,
                now,
            ),
        )
        return user_id


def get_user_by_email(email: str, db_path: Path | str | None = None) -> dict[str, Any] | None:
    """Fetch a user record by normalized email address."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email = ?",
            (email.strip().lower(),),
        ).fetchone()
        return dict(row) if row else None


def get_user_by_id(user_id: int, db_path: Path | str | None = None) -> dict[str, Any] | None:
    """Fetch public-safe user details by user ID."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, full_name, email, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        return dict(row) if row else None


def create_user_session(
    user_id: int,
    ttl_hours: int = 24,
    db_path: Path | str | None = None,
) -> str:
    """Create a hashed API session token for a logged-in user."""
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=ttl_hours)

    with get_connection(db_path) as conn:
        conn.execute(
            "DELETE FROM user_sessions WHERE user_id = ? AND expires_at < ?",
            (user_id, now.isoformat()),
        )
        conn.execute(
            """
            INSERT INTO user_sessions (token_hash, user_id, created_at, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (token_hash, user_id, now.isoformat(), expires.isoformat()),
        )
    return raw_token


def get_user_by_session_token(
    raw_token: str,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Verify an API session Bearer token and return the safe user record if active."""
    if not raw_token or len(raw_token) < 16:
        return None
    candidate_hash = hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()
    now_iso = utc_now_iso()

    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT u.id, u.full_name, u.email, u.created_at, s.token_hash, s.expires_at
            FROM user_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (candidate_hash,),
        ).fetchone()
        if not row:
            return None
        if not hmac.compare_digest(row["token_hash"], candidate_hash):
            return None
        if row["expires_at"] < now_iso:
            conn.execute("DELETE FROM user_sessions WHERE token_hash = ?", (candidate_hash,))
            return None

    return {
        "id": row["id"],
        "full_name": row["full_name"],
        "email": row["email"],
        "created_at": row["created_at"],
    }


def revoke_user_session(raw_token: str, db_path: Path | str | None = None) -> None:
    """Invalidate an API session token on logout."""
    if not raw_token:
        return
    token_hash = hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()
    with get_connection(db_path) as conn:
        conn.execute("DELETE FROM user_sessions WHERE token_hash = ?", (token_hash,))


# ---------------------------------------------------------------------------
# Device queries
# ---------------------------------------------------------------------------

def upsert_device(
    user_id: int,
    device_data: dict[str, Any],
    db_path: Path | str | None = None,
) -> int:
    """Insert or update the device record for a user without creating duplicates."""
    now = utc_now_iso()
    hostname = str(device_data.get("hostname") or "Unknown")
    os_name = str(device_data.get("os_name") or "Unknown")

    with get_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM devices WHERE user_id = ? AND hostname = ? AND os_name = ?",
            (user_id, hostname, os_name),
        ).fetchone()

        if existing:
            device_id = int(existing["id"])
            conn.execute(
                """
                UPDATE devices
                SET os_version = ?, architecture = ?, manufacturer = ?, model = ?,
                    processor = ?, cpu_cores = ?, total_ram_bytes = ?, os_username = ?,
                    is_admin = ?, boot_time_utc = ?, last_seen_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    device_data.get("os_version"),
                    device_data.get("architecture"),
                    device_data.get("manufacturer"),
                    device_data.get("model"),
                    device_data.get("processor"),
                    device_data.get("cpu_cores"),
                    device_data.get("total_ram_bytes"),
                    device_data.get("os_username"),
                    1 if device_data.get("is_admin") else 0,
                    device_data.get("boot_time_utc"),
                    now,
                    device_id,
                    user_id,
                ),
            )
            return device_id

        cursor = conn.execute(
            """
            INSERT INTO devices (
                user_id, hostname, os_name, os_version, architecture,
                manufacturer, model, processor, cpu_cores, total_ram_bytes,
                os_username, is_admin, boot_time_utc, first_seen_at, last_seen_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                hostname,
                os_name,
                device_data.get("os_version"),
                device_data.get("architecture"),
                device_data.get("manufacturer"),
                device_data.get("model"),
                device_data.get("processor"),
                device_data.get("cpu_cores"),
                device_data.get("total_ram_bytes"),
                device_data.get("os_username"),
                1 if device_data.get("is_admin") else 0,
                device_data.get("boot_time_utc"),
                now,
                now,
            ),
        )
        return int(cursor.lastrowid)


def get_device_for_user(
    user_id: int,
    device_id: int,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Return a device record belonging to the specified user."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM devices WHERE id = ? AND user_id = ?",
            (device_id, user_id),
        ).fetchone()
        return dict(row) if row else None


# ---------------------------------------------------------------------------
# Configuration queries
# ---------------------------------------------------------------------------

def get_monitoring_config(user_id: int, db_path: Path | str | None = None) -> dict[str, Any]:
    """Return monitoring thresholds and settings for a user, creating defaults if missing."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM monitoring_config WHERE user_id = ?",
            (user_id,),
        ).fetchone()

        if row:
            cfg = dict(row)
            try:
                cfg["monitored_services"] = json.loads(cfg["monitored_services"])
            except (json.JSONDecodeError, TypeError):
                cfg["monitored_services"] = default_services_for_os()
            cfg["auto_refresh"] = bool(cfg.get("auto_refresh", 0))
            return cfg

        now = utc_now_iso()
        default_svcs = default_services_for_os()
        conn.execute(
            """
            INSERT INTO monitoring_config (
                user_id, cpu_warning, cpu_critical, ram_warning, ram_critical,
                disk_warning, disk_critical, refresh_interval_sec, auto_refresh,
                retention_days, monitored_services, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                DEFAULT_THRESHOLDS["cpu_warning"],
                DEFAULT_THRESHOLDS["cpu_critical"],
                DEFAULT_THRESHOLDS["ram_warning"],
                DEFAULT_THRESHOLDS["ram_critical"],
                DEFAULT_THRESHOLDS["disk_warning"],
                DEFAULT_THRESHOLDS["disk_critical"],
                DEFAULT_REFRESH_INTERVAL_SEC,
                0,
                DEFAULT_RETENTION_DAYS,
                json.dumps(default_svcs),
                now,
            ),
        )
        return {
            "user_id": user_id,
            **DEFAULT_THRESHOLDS,
            "refresh_interval_sec": DEFAULT_REFRESH_INTERVAL_SEC,
            "auto_refresh": False,
            "retention_days": DEFAULT_RETENTION_DAYS,
            "monitored_services": default_svcs,
            "updated_at": now,
        }


def update_monitoring_config(
    user_id: int,
    config_data: dict[str, Any],
    db_path: Path | str | None = None,
) -> None:
    """Persist updated threshold, refresh, retention, and service settings for a user."""
    now = utc_now_iso()
    services = config_data.get("monitored_services", default_services_for_os())
    if isinstance(services, str):
        services = [s.strip() for s in services.split(",") if s.strip()]

    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE monitoring_config
            SET cpu_warning = ?, cpu_critical = ?,
                ram_warning = ?, ram_critical = ?,
                disk_warning = ?, disk_critical = ?,
                refresh_interval_sec = ?, auto_refresh = ?,
                retention_days = ?, monitored_services = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (
                float(config_data["cpu_warning"]),
                float(config_data["cpu_critical"]),
                float(config_data["ram_warning"]),
                float(config_data["ram_critical"]),
                float(config_data["disk_warning"]),
                float(config_data["disk_critical"]),
                int(config_data["refresh_interval_sec"]),
                1 if config_data.get("auto_refresh") else 0,
                int(config_data["retention_days"]),
                json.dumps(services),
                now,
                user_id,
            ),
        )


# ---------------------------------------------------------------------------
# Metrics, services, and alerts persistence
# ---------------------------------------------------------------------------

def insert_system_metric(
    user_id: int,
    device_id: int,
    metric: dict[str, Any],
    db_path: Path | str | None = None,
) -> int:
    """Save one system metric snapshot in UTC."""
    recorded_at = metric.get("recorded_at") or utc_now_iso()
    disk_details_json = json.dumps(metric.get("disk_partitions", []))

    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO system_metrics (
                user_id, device_id, recorded_at, cpu_percent, ram_percent,
                ram_used_bytes, ram_total_bytes, disk_percent, disk_details_json,
                net_bytes_sent, net_bytes_recv, net_upload_bps, net_download_bps,
                uptime_seconds, overall_status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                device_id,
                recorded_at,
                float(metric["cpu_percent"]) if metric.get("cpu_percent") is not None else 0.0,
                float(metric["ram_percent"]) if metric.get("ram_percent") is not None else 0.0,
                int(metric["ram_used_bytes"]),
                int(metric["ram_total_bytes"]),
                float(metric["disk_percent"]) if metric.get("disk_percent") is not None else None,
                disk_details_json,
                int(metric["net_bytes_sent"]),
                int(metric["net_bytes_recv"]),
                float(metric["net_upload_bps"]),
                float(metric["net_download_bps"]),
                int(metric["uptime_seconds"]) if metric.get("uptime_seconds") is not None else None,
                str(metric["overall_status"]),
            ),
        )
        return int(cursor.lastrowid)


def get_latest_metric_timestamp(
    user_id: int,
    device_id: int,
    db_path: Path | str | None = None,
) -> datetime | None:
    """Return the UTC datetime of the most recent recorded metric for rate-limiting writes."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT recorded_at FROM system_metrics
            WHERE user_id = ? AND device_id = ?
            ORDER BY recorded_at DESC
            LIMIT 1
            """,
            (user_id, device_id),
        ).fetchone()
        if not row:
            return None
        try:
            dt = datetime.fromisoformat(row["recorded_at"])
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None


def get_metrics_history(
    user_id: int,
    device_id: int | None = None,
    hours: int | None = 24,
    limit: int = 500,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Retrieve historical system metrics ordered oldest-to-newest for charting."""
    query = "SELECT * FROM system_metrics WHERE user_id = ?"
    params: list[Any] = [user_id]

    if device_id is not None:
        query += " AND device_id = ?"
        params.append(device_id)

    if hours is not None and hours > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        query += " AND recorded_at >= ?"
        params.append(cutoff)

    query += " ORDER BY recorded_at DESC LIMIT ?"
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()

    results = [dict(r) for r in reversed(rows)]
    return results


def insert_service_statuses(
    user_id: int,
    device_id: int,
    services: list[dict[str, Any]],
    recorded_at: str | None = None,
    db_path: Path | str | None = None,
) -> None:
    """Persist a snapshot of checked services."""
    if not services:
        return
    ts = recorded_at or utc_now_iso()
    with get_connection(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO service_status (user_id, device_id, recorded_at, service_name, status, details)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    user_id,
                    device_id,
                    ts,
                    str(item["name"]),
                    str(item["status"]),
                    str(item.get("details") or ""),
                )
                for item in services
            ],
        )


def get_alert_states(
    user_id: int,
    device_id: int,
    db_path: Path | str | None = None,
) -> dict[str, str]:
    """Return the last recorded severity per target key for deduplicating alerts."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT target_key, last_severity FROM alert_states WHERE user_id = ? AND device_id = ?",
            (user_id, device_id),
        ).fetchall()
    return {row["target_key"]: row["last_severity"] for row in rows}


def upsert_alert_state(
    user_id: int,
    device_id: int,
    target_key: str,
    severity: str,
    db_path: Path | str | None = None,
) -> None:
    """Update the last known severity for an alert target."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO alert_states (user_id, device_id, target_key, last_severity, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (user_id, device_id, target_key)
            DO UPDATE SET last_severity = excluded.last_severity, updated_at = excluded.updated_at
            """,
            (user_id, device_id, target_key, severity, now),
        )


def insert_alert(
    user_id: int,
    device_id: int,
    alert: dict[str, Any],
    db_path: Path | str | None = None,
) -> int:
    """Insert a new alert record into alert_history."""
    created_at = alert.get("created_at") or utc_now_iso()
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO alert_history (
                user_id, device_id, created_at, alert_type, metric_or_service,
                actual_value, threshold_value, severity, message
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                device_id,
                created_at,
                str(alert["alert_type"]),
                str(alert["metric_or_service"]),
                str(alert["actual_value"]),
                str(alert["threshold_value"]),
                str(alert["severity"]),
                str(alert["message"]),
            ),
        )
        return int(cursor.lastrowid)


def get_alert_history(
    user_id: int,
    device_id: int | None = None,
    severity: str | None = None,
    limit: int = 200,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Fetch stored alert history ordered newest first."""
    query = "SELECT * FROM alert_history WHERE user_id = ?"
    params: list[Any] = [user_id]

    if device_id is not None:
        query += " AND device_id = ?"
        params.append(device_id)

    if severity and severity != "ALL":
        query += " AND severity = ?"
        params.append(severity)

    query += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def cleanup_old_records(
    user_id: int,
    retention_days: int,
    db_path: Path | str | None = None,
) -> dict[str, int]:
    """Delete historical metrics, service snapshots, and alerts older than retention_days."""
    if retention_days <= 0:
        return {"system_metrics": 0, "service_status": 0, "alert_history": 0}

    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    deleted: dict[str, int] = {}

    with get_connection(db_path) as conn:
        for table, time_col in (
            ("system_metrics", "recorded_at"),
            ("service_status", "recorded_at"),
            ("alert_history", "created_at"),
        ):
            cur = conn.execute(
                f"DELETE FROM {table} WHERE user_id = ? AND {time_col} < ?",
                (user_id, cutoff),
            )
            deleted[table] = cur.rowcount

    return deleted


# ---------------------------------------------------------------------------
# Remote agent registration, token hashing, and snapshot persistence
# ---------------------------------------------------------------------------

def _hash_agent_token(raw_token: str) -> str:
    """Return a SHA-256 hex digest for a remote agent bearer token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_remote_agent(
    user_id: int,
    agent_name: str,
    machine_fingerprint: str | None = None,
    db_path: Path | str | None = None,
) -> tuple[int, str]:
    """Create or re-register a remote agent token; returns (agent_id, raw_token_once).

    If `machine_fingerprint` matches an existing active agent for this user, its
    credential is automatically rotated instead of creating duplicate device rows.
    Only the SHA-256 hash and a short prefix are stored in SQLite.
    """
    clean_name = agent_name.strip()
    if not clean_name:
        raise ValueError("Agent name is required.")

    clean_fp = machine_fingerprint.strip() if machine_fingerprint else None
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_agent_token(raw_token)
    token_prefix = raw_token[:8]
    now = utc_now_iso()

    with get_connection(db_path) as conn:
        if clean_fp:
            existing = conn.execute(
                """
                SELECT id FROM remote_agents
                WHERE user_id = ? AND machine_fingerprint = ? AND is_revoked = 0
                """,
                (user_id, clean_fp),
            ).fetchone()
            if existing:
                agent_id = int(existing["id"])
                conn.execute(
                    """
                    UPDATE remote_agents
                    SET agent_name = ?, token_hash = ?, token_prefix = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (clean_name, token_hash, token_prefix, agent_id, user_id),
                )
                return agent_id, raw_token

        cursor = conn.execute(
            """
            INSERT INTO remote_agents (
                user_id, device_id, agent_name, machine_fingerprint,
                token_hash, token_prefix, last_seen_at, created_at, is_revoked
            )
            VALUES (?, NULL, ?, ?, ?, ?, NULL, ?, 0)
            """,
            (user_id, clean_name, clean_fp, token_hash, token_prefix, now),
        )
        return int(cursor.lastrowid), raw_token


def rotate_remote_agent_token(
    user_id: int,
    agent_id: int,
    db_path: Path | str | None = None,
) -> tuple[bool, str | None]:
    """Rotate a remote agent's credential hash, immediately invalidating the old token."""
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_agent_token(raw_token)
    token_prefix = raw_token[:8]

    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE remote_agents
            SET token_hash = ?, token_prefix = ?
            WHERE id = ? AND user_id = ? AND is_revoked = 0
            """,
            (token_hash, token_prefix, agent_id, user_id),
        )
        if cur.rowcount <= 0:
            return False, None
        return True, raw_token


def compute_agent_connection_status(
    last_seen_at: str | None,
    online_window_sec: int = REMOTE_AGENT_ONLINE_WINDOW_SEC,
) -> str:
    """Determine whether a remote agent is Online, Offline, or Never Connected."""
    if not last_seen_at:
        return "Never Connected"
    try:
        dt = datetime.fromisoformat(last_seen_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_sec = (datetime.now(timezone.utc) - dt).total_seconds()
        return "Online" if age_sec <= online_window_sec else "Offline"
    except ValueError:
        return "Offline"


def list_remote_agents(
    user_id: int,
    include_revoked: bool = False,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """List remote agents belonging to a user with live connection status."""
    query = """
        SELECT ra.id, ra.user_id, ra.device_id, ra.agent_name, ra.machine_fingerprint,
               ra.token_prefix, ra.last_seen_at, ra.created_at, ra.is_revoked,
               d.hostname, d.os_name, d.os_version
        FROM remote_agents ra
        LEFT JOIN devices d ON d.id = ra.device_id
        WHERE ra.user_id = ?
    """
    if not include_revoked:
        query += " AND ra.is_revoked = 0"
    query += " ORDER BY ra.created_at DESC"

    with get_connection(db_path) as conn:
        rows = conn.execute(query, (user_id,)).fetchall()

    agents: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["connection_status"] = compute_agent_connection_status(item.get("last_seen_at"))
        agents.append(item)
    return agents


def revoke_remote_agent(
    user_id: int,
    agent_id: int,
    db_path: Path | str | None = None,
) -> bool:
    """Revoke a remote agent token owned by the specified user."""
    with get_connection(db_path) as conn:
        cur = conn.execute(
            "UPDATE remote_agents SET is_revoked = 1 WHERE id = ? AND user_id = ?",
            (agent_id, user_id),
        )
        return cur.rowcount > 0


def touch_remote_agent_heartbeat(
    agent_id: int,
    user_id: int,
    db_path: Path | str | None = None,
) -> str:
    """Update remote agent last_seen_at timestamp on heartbeat and return UTC ISO time."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE remote_agents SET last_seen_at = ? WHERE id = ? AND user_id = ?",
            (now, agent_id, user_id),
        )
    return now


def authenticate_remote_agent_token(
    raw_token: str,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Authenticate an incoming Bearer token and return the matching active agent row."""
    if not raw_token or len(raw_token) < 16:
        return None
    candidate_hash = _hash_agent_token(raw_token.strip())
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM remote_agents WHERE token_hash = ? AND is_revoked = 0",
            (candidate_hash,),
        ).fetchone()
    if not row:
        return None
    if not hmac.compare_digest(row["token_hash"], candidate_hash):
        return None
    return dict(row)


def save_remote_agent_snapshot(
    agent_id: int,
    user_id: int,
    device_id: int,
    device_info: dict[str, Any],
    snapshot: dict[str, Any],
    services: list[dict[str, Any]],
    processes: dict[str, Any],
    health: dict[str, Any],
    db_path: Path | str | None = None,
) -> None:
    """Update remote agent heartbeat and persist its latest full snapshot JSON."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE remote_agents SET device_id = ?, last_seen_at = ? WHERE id = ? AND user_id = ?",
            (device_id, now, agent_id, user_id),
        )
        conn.execute(
            """
            INSERT INTO remote_snapshots (
                agent_id, user_id, device_id, device_info_json, snapshot_json,
                services_json, processes_json, health_json, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (agent_id) DO UPDATE SET
                device_id = excluded.device_id,
                device_info_json = excluded.device_info_json,
                snapshot_json = excluded.snapshot_json,
                services_json = excluded.services_json,
                processes_json = excluded.processes_json,
                health_json = excluded.health_json,
                updated_at = excluded.updated_at
            """,
            (
                agent_id,
                user_id,
                device_id,
                json.dumps(device_info),
                json.dumps(snapshot),
                json.dumps(services),
                json.dumps(processes),
                json.dumps(health),
                now,
            ),
        )


def get_remote_agent_snapshot(
    user_id: int,
    agent_id: int,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Retrieve the latest stored snapshot for an authenticated user's remote agent."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT rs.*, ra.agent_name, ra.last_seen_at, ra.is_revoked
            FROM remote_snapshots rs
            JOIN remote_agents ra ON ra.id = rs.agent_id
            WHERE rs.agent_id = ? AND rs.user_id = ? AND ra.is_revoked = 0
            """,
            (agent_id, user_id),
        ).fetchone()
    if not row:
        return None
    data = dict(row)
    return {
        "agent_id": data["agent_id"],
        "agent_name": data["agent_name"],
        "device_id": data["device_id"],
        "last_seen_at": data["last_seen_at"],
        "connection_status": compute_agent_connection_status(data.get("last_seen_at")),
        "device_info": json.loads(data["device_info_json"]),
        "snapshot": json.loads(data["snapshot_json"]),
        "services": json.loads(data["services_json"]),
        "processes": json.loads(data["processes_json"]),
        "health": json.loads(data["health_json"]),
        "updated_at": data["updated_at"],
    }
