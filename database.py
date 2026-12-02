"""Cross-database persistence layer for SystemPulse (SQLite and PostgreSQL).

Uses SQLAlchemy Core so every query runs cleanly and transactionally on both
local SQLite (`data/systempulse.db`) and cloud PostgreSQL (`DATABASE_URL`),
with versioned non-destructive migrations and verified pre-migration backups.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import platform
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import Connection, Engine, Table, create_engine, delete, event, insert, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import SQLAlchemyError

from config import (
    DEFAULT_LINUX_SERVICES,
    DEFAULT_REFRESH_INTERVAL_SEC,
    DEFAULT_RETENTION_DAYS,
    DEFAULT_THRESHOLDS,
    DEFAULT_WINDOWS_SERVICES,
    REMOTE_AGENT_ONLINE_WINDOW_SEC,
    get_database_url,
)
from db_schema import (
    alert_history_table,
    alert_states_table,
    devices_table,
    monitoring_config_table,
    remote_agents_table,
    remote_snapshots_table,
    service_status_table,
    system_metrics_table,
    user_sessions_table,
    users_table,
)
from migrations_manager import MigrationError, run_safe_migrations


class DatabaseError(Exception):
    """Raised when a SQLite or PostgreSQL database operation fails."""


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


def _sqlite_path_from_url(url: str) -> Path | None:
    """Extract the filesystem Path from a sqlite:/// URL, if applicable."""
    if url.startswith("sqlite:///"):
        raw_path = url[len("sqlite:///") :]
        if raw_path and raw_path != ":memory:":
            return Path(raw_path)
    return None


@lru_cache(maxsize=16)
def _get_engine(db_url: str) -> Engine:
    """Create and cache a SQLAlchemy Engine for SQLite or PostgreSQL."""
    if db_url.startswith("sqlite"):
        sqlite_path = _sqlite_path_from_url(db_url)
        if sqlite_path is not None:
            sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            db_url,
            connect_args={"timeout": 10.0, "check_same_thread": False},
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _configure_sqlite(dbapi_conn: Any, _connection_record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys = ON;")
            cursor.execute("PRAGMA journal_mode = WAL;")
            cursor.close()

        return engine

    return create_engine(
        db_url,
        pool_pre_ping=True,
        pool_recycle=280,
        pool_size=5,
        max_overflow=10,
        connect_args={"prepare_threshold": None},
        future=True,
    )


def get_engine(db_path: Path | str | None = None) -> Engine:
    """Return the SQLAlchemy engine for the configured URL or explicit override."""
    return _get_engine(get_database_url(db_path))


@contextmanager
def get_connection(db_path: Path | str | None = None) -> Iterator[Connection]:
    """Provide a transactional SQLAlchemy connection across SQLite and PostgreSQL."""
    try:
        engine = get_engine(db_path)
    except SQLAlchemyError as exc:
        raise DatabaseError(f"Unable to initialize database engine: {exc}") from exc

    try:
        with engine.begin() as conn:
            yield conn
    except SQLAlchemyError as exc:
        raise DatabaseError(f"Database transaction failed: {exc}") from exc


def init_db(db_path: Path | str | None = None) -> None:
    """Run non-destructive, versioned schema migrations without deleting existing data."""
    url = get_database_url(db_path)
    sqlite_path = _sqlite_path_from_url(url)
    try:
        engine = _get_engine(url)
        run_safe_migrations(engine, sqlite_path=sqlite_path)
    except (MigrationError, SQLAlchemyError, OSError) as exc:
        raise DatabaseError(f"Database initialization/migration failed: {exc}") from exc


def _upsert(
    conn: Connection,
    table: Table,
    values: dict[str, Any],
    index_elements: list[str],
    update_values: dict[str, Any],
) -> None:
    """Execute dialect-appropriate ON CONFLICT DO UPDATE for SQLite or PostgreSQL."""
    if conn.dialect.name == "postgresql":
        stmt = postgresql.insert(table).values(**values).on_conflict_do_update(
            index_elements=index_elements,
            set_=update_values,
        )
    else:
        stmt = sqlite.insert(table).values(**values).on_conflict_do_update(
            index_elements=index_elements,
            set_=update_values,
        )
    conn.execute(stmt)


# ---------------------------------------------------------------------------
# User & session queries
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
        res = conn.execute(
            insert(users_table).values(
                full_name=full_name,
                email=email.lower(),
                password_hash=password_hash,
                password_salt=password_salt,
                created_at=now,
            )
        )
        user_id = int(res.inserted_primary_key[0])
        conn.execute(
            insert(monitoring_config_table).values(
                user_id=user_id,
                cpu_warning=DEFAULT_THRESHOLDS["cpu_warning"],
                cpu_critical=DEFAULT_THRESHOLDS["cpu_critical"],
                ram_warning=DEFAULT_THRESHOLDS["ram_warning"],
                ram_critical=DEFAULT_THRESHOLDS["ram_critical"],
                disk_warning=DEFAULT_THRESHOLDS["disk_warning"],
                disk_critical=DEFAULT_THRESHOLDS["disk_critical"],
                refresh_interval_sec=DEFAULT_REFRESH_INTERVAL_SEC,
                auto_refresh=0,
                retention_days=DEFAULT_RETENTION_DAYS,
                monitored_services=services_json,
                updated_at=now,
            )
        )
        return user_id


def get_user_by_email(email: str, db_path: Path | str | None = None) -> dict[str, Any] | None:
    """Fetch a user record by normalized email address."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            select(users_table).where(users_table.c.email == email.strip().lower())
        ).mappings().first()
        return dict(row) if row else None


def get_user_by_id(user_id: int, db_path: Path | str | None = None) -> dict[str, Any] | None:
    """Fetch public-safe user details by user ID."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            select(
                users_table.c.id,
                users_table.c.full_name,
                users_table.c.email,
                users_table.c.created_at,
            ).where(users_table.c.id == user_id)
        ).mappings().first()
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
            delete(user_sessions_table).where(
                user_sessions_table.c.user_id == user_id,
                user_sessions_table.c.expires_at < now.isoformat(),
            )
        )
        conn.execute(
            insert(user_sessions_table).values(
                token_hash=token_hash,
                user_id=user_id,
                created_at=now.isoformat(),
                expires_at=expires.isoformat(),
            )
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
            select(
                users_table.c.id,
                users_table.c.full_name,
                users_table.c.email,
                users_table.c.created_at,
                user_sessions_table.c.token_hash,
                user_sessions_table.c.expires_at,
            )
            .select_from(
                user_sessions_table.join(users_table, users_table.c.id == user_sessions_table.c.user_id)
            )
            .where(user_sessions_table.c.token_hash == candidate_hash)
        ).mappings().first()
        if not row:
            return None
        if not hmac.compare_digest(row["token_hash"], candidate_hash):
            return None
        if row["expires_at"] < now_iso:
            conn.execute(
                delete(user_sessions_table).where(user_sessions_table.c.token_hash == candidate_hash)
            )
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
        conn.execute(delete(user_sessions_table).where(user_sessions_table.c.token_hash == token_hash))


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
            select(devices_table.c.id).where(
                devices_table.c.user_id == user_id,
                devices_table.c.hostname == hostname,
                devices_table.c.os_name == os_name,
            )
        ).first()

        if existing:
            device_id = int(existing[0])
            conn.execute(
                update(devices_table)
                .where(devices_table.c.id == device_id, devices_table.c.user_id == user_id)
                .values(
                    os_version=device_data.get("os_version"),
                    architecture=device_data.get("architecture"),
                    manufacturer=device_data.get("manufacturer"),
                    model=device_data.get("model"),
                    processor=device_data.get("processor"),
                    cpu_cores=device_data.get("cpu_cores"),
                    total_ram_bytes=device_data.get("total_ram_bytes"),
                    os_username=device_data.get("os_username"),
                    is_admin=1 if device_data.get("is_admin") else 0,
                    boot_time_utc=device_data.get("boot_time_utc"),
                    last_seen_at=now,
                )
            )
            return device_id

        res = conn.execute(
            insert(devices_table).values(
                user_id=user_id,
                hostname=hostname,
                os_name=os_name,
                os_version=device_data.get("os_version"),
                architecture=device_data.get("architecture"),
                manufacturer=device_data.get("manufacturer"),
                model=device_data.get("model"),
                processor=device_data.get("processor"),
                cpu_cores=device_data.get("cpu_cores"),
                total_ram_bytes=device_data.get("total_ram_bytes"),
                os_username=device_data.get("os_username"),
                is_admin=1 if device_data.get("is_admin") else 0,
                boot_time_utc=device_data.get("boot_time_utc"),
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        return int(res.inserted_primary_key[0])


def get_device_for_user(
    user_id: int,
    device_id: int,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Return a device record belonging to the specified user."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            select(devices_table).where(
                devices_table.c.id == device_id,
                devices_table.c.user_id == user_id,
            )
        ).mappings().first()
        return dict(row) if row else None


# ---------------------------------------------------------------------------
# Configuration queries
# ---------------------------------------------------------------------------

def get_monitoring_config(user_id: int, db_path: Path | str | None = None) -> dict[str, Any]:
    """Return monitoring thresholds and settings for a user, creating defaults if missing."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            select(monitoring_config_table).where(monitoring_config_table.c.user_id == user_id)
        ).mappings().first()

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
            insert(monitoring_config_table).values(
                user_id=user_id,
                cpu_warning=DEFAULT_THRESHOLDS["cpu_warning"],
                cpu_critical=DEFAULT_THRESHOLDS["cpu_critical"],
                ram_warning=DEFAULT_THRESHOLDS["ram_warning"],
                ram_critical=DEFAULT_THRESHOLDS["ram_critical"],
                disk_warning=DEFAULT_THRESHOLDS["disk_warning"],
                disk_critical=DEFAULT_THRESHOLDS["disk_critical"],
                refresh_interval_sec=DEFAULT_REFRESH_INTERVAL_SEC,
                auto_refresh=0,
                retention_days=DEFAULT_RETENTION_DAYS,
                monitored_services=json.dumps(default_svcs),
                updated_at=now,
            )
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
            update(monitoring_config_table)
            .where(monitoring_config_table.c.user_id == user_id)
            .values(
                cpu_warning=float(config_data["cpu_warning"]),
                cpu_critical=float(config_data["cpu_critical"]),
                ram_warning=float(config_data["ram_warning"]),
                ram_critical=float(config_data["ram_critical"]),
                disk_warning=float(config_data["disk_warning"]),
                disk_critical=float(config_data["disk_critical"]),
                refresh_interval_sec=int(config_data["refresh_interval_sec"]),
                auto_refresh=1 if config_data.get("auto_refresh") else 0,
                retention_days=int(config_data["retention_days"]),
                monitored_services=json.dumps(services),
                updated_at=now,
            )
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
        res = conn.execute(
            insert(system_metrics_table).values(
                user_id=user_id,
                device_id=device_id,
                recorded_at=recorded_at,
                cpu_percent=float(metric["cpu_percent"]) if metric.get("cpu_percent") is not None else 0.0,
                ram_percent=float(metric["ram_percent"]) if metric.get("ram_percent") is not None else 0.0,
                ram_used_bytes=int(metric["ram_used_bytes"]),
                ram_total_bytes=int(metric["ram_total_bytes"]),
                disk_percent=float(metric["disk_percent"]) if metric.get("disk_percent") is not None else None,
                disk_details_json=disk_details_json,
                net_bytes_sent=int(metric["net_bytes_sent"]),
                net_bytes_recv=int(metric["net_bytes_recv"]),
                net_upload_bps=float(metric["net_upload_bps"]),
                net_download_bps=float(metric["net_download_bps"]),
                uptime_seconds=int(metric["uptime_seconds"]) if metric.get("uptime_seconds") is not None else None,
                overall_status=str(metric["overall_status"]),
            )
        )
        return int(res.inserted_primary_key[0])


def get_latest_metric_timestamp(
    user_id: int,
    device_id: int,
    db_path: Path | str | None = None,
) -> datetime | None:
    """Return the UTC datetime of the most recent recorded metric for rate-limiting writes."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            select(system_metrics_table.c.recorded_at)
            .where(
                system_metrics_table.c.user_id == user_id,
                system_metrics_table.c.device_id == device_id,
            )
            .order_by(system_metrics_table.c.recorded_at.desc())
            .limit(1)
        ).first()
        if not row:
            return None
        try:
            dt = datetime.fromisoformat(row[0])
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
    stmt = select(system_metrics_table).where(system_metrics_table.c.user_id == user_id)

    if device_id is not None:
        stmt = stmt.where(system_metrics_table.c.device_id == device_id)

    if hours is not None and hours > 0:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        stmt = stmt.where(system_metrics_table.c.recorded_at >= cutoff)

    stmt = stmt.order_by(system_metrics_table.c.recorded_at.desc()).limit(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(stmt).mappings().all()

    return [dict(r) for r in reversed(rows)]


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
    rows = [
        {
            "user_id": user_id,
            "device_id": device_id,
            "recorded_at": ts,
            "service_name": str(item["name"]),
            "status": str(item["status"]),
            "details": str(item.get("details") or ""),
        }
        for item in services
    ]
    with get_connection(db_path) as conn:
        conn.execute(insert(service_status_table), rows)


def get_alert_states(
    user_id: int,
    device_id: int,
    db_path: Path | str | None = None,
) -> dict[str, str]:
    """Return the last recorded severity per target key for deduplicating alerts."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            select(alert_states_table.c.target_key, alert_states_table.c.last_severity).where(
                alert_states_table.c.user_id == user_id,
                alert_states_table.c.device_id == device_id,
            )
        ).all()
    return {row[0]: row[1] for row in rows}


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
        _upsert(
            conn,
            alert_states_table,
            values={
                "user_id": user_id,
                "device_id": device_id,
                "target_key": target_key,
                "last_severity": severity,
                "updated_at": now,
            },
            index_elements=["user_id", "device_id", "target_key"],
            update_values={"last_severity": severity, "updated_at": now},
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
        res = conn.execute(
            insert(alert_history_table).values(
                user_id=user_id,
                device_id=device_id,
                created_at=created_at,
                alert_type=str(alert["alert_type"]),
                metric_or_service=str(alert["metric_or_service"]),
                actual_value=str(alert["actual_value"]),
                threshold_value=str(alert["threshold_value"]),
                severity=str(alert["severity"]),
                message=str(alert["message"]),
            )
        )
        return int(res.inserted_primary_key[0])


def get_alert_history(
    user_id: int,
    device_id: int | None = None,
    severity: str | None = None,
    limit: int = 200,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Fetch stored alert history ordered newest first."""
    stmt = select(alert_history_table).where(alert_history_table.c.user_id == user_id)

    if device_id is not None:
        stmt = stmt.where(alert_history_table.c.device_id == device_id)

    if severity and severity != "ALL":
        stmt = stmt.where(alert_history_table.c.severity == severity)

    stmt = stmt.order_by(alert_history_table.c.created_at.desc()).limit(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(stmt).mappings().all()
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
        for name, table, time_col in (
            ("system_metrics", system_metrics_table, system_metrics_table.c.recorded_at),
            ("service_status", service_status_table, service_status_table.c.recorded_at),
            ("alert_history", alert_history_table, alert_history_table.c.created_at),
        ):
            res = conn.execute(
                delete(table).where(table.c.user_id == user_id, time_col < cutoff)
            )
            deleted[name] = int(res.rowcount or 0)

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
    Only the SHA-256 hash and a short prefix are stored in the database.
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
                select(remote_agents_table.c.id).where(
                    remote_agents_table.c.user_id == user_id,
                    remote_agents_table.c.machine_fingerprint == clean_fp,
                    remote_agents_table.c.is_revoked == 0,
                )
            ).first()
            if existing:
                agent_id = int(existing[0])
                conn.execute(
                    update(remote_agents_table)
                    .where(
                        remote_agents_table.c.id == agent_id,
                        remote_agents_table.c.user_id == user_id,
                    )
                    .values(
                        agent_name=clean_name,
                        token_hash=token_hash,
                        token_prefix=token_prefix,
                    )
                )
                return agent_id, raw_token

        res = conn.execute(
            insert(remote_agents_table).values(
                user_id=user_id,
                device_id=None,
                agent_name=clean_name,
                machine_fingerprint=clean_fp,
                token_hash=token_hash,
                token_prefix=token_prefix,
                last_seen_at=None,
                created_at=now,
                is_revoked=0,
            )
        )
        return int(res.inserted_primary_key[0]), raw_token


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
        res = conn.execute(
            update(remote_agents_table)
            .where(
                remote_agents_table.c.id == agent_id,
                remote_agents_table.c.user_id == user_id,
                remote_agents_table.c.is_revoked == 0,
            )
            .values(token_hash=token_hash, token_prefix=token_prefix)
        )
        if (res.rowcount or 0) <= 0:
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
    stmt = (
        select(
            remote_agents_table.c.id,
            remote_agents_table.c.user_id,
            remote_agents_table.c.device_id,
            remote_agents_table.c.agent_name,
            remote_agents_table.c.machine_fingerprint,
            remote_agents_table.c.token_prefix,
            remote_agents_table.c.last_seen_at,
            remote_agents_table.c.created_at,
            remote_agents_table.c.is_revoked,
            devices_table.c.hostname,
            devices_table.c.os_name,
            devices_table.c.os_version,
        )
        .select_from(
            remote_agents_table.outerjoin(devices_table, devices_table.c.id == remote_agents_table.c.device_id)
        )
        .where(remote_agents_table.c.user_id == user_id)
    )
    if not include_revoked:
        stmt = stmt.where(remote_agents_table.c.is_revoked == 0)
    stmt = stmt.order_by(remote_agents_table.c.created_at.desc())

    with get_connection(db_path) as conn:
        rows = conn.execute(stmt).mappings().all()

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
        res = conn.execute(
            update(remote_agents_table)
            .where(remote_agents_table.c.id == agent_id, remote_agents_table.c.user_id == user_id)
            .values(is_revoked=1)
        )
        return (res.rowcount or 0) > 0


def touch_remote_agent_heartbeat(
    agent_id: int,
    user_id: int,
    db_path: Path | str | None = None,
) -> str:
    """Update remote agent last_seen_at timestamp on heartbeat and return UTC ISO time."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        conn.execute(
            update(remote_agents_table)
            .where(remote_agents_table.c.id == agent_id, remote_agents_table.c.user_id == user_id)
            .values(last_seen_at=now)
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
            select(remote_agents_table).where(
                remote_agents_table.c.token_hash == candidate_hash,
                remote_agents_table.c.is_revoked == 0,
            )
        ).mappings().first()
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
    dev_json = json.dumps(device_info)
    snap_json = json.dumps(snapshot)
    svc_json = json.dumps(services)
    proc_json = json.dumps(processes)
    health_json = json.dumps(health)

    with get_connection(db_path) as conn:
        conn.execute(
            update(remote_agents_table)
            .where(remote_agents_table.c.id == agent_id, remote_agents_table.c.user_id == user_id)
            .values(device_id=device_id, last_seen_at=now)
        )
        _upsert(
            conn,
            remote_snapshots_table,
            values={
                "agent_id": agent_id,
                "user_id": user_id,
                "device_id": device_id,
                "device_info_json": dev_json,
                "snapshot_json": snap_json,
                "services_json": svc_json,
                "processes_json": proc_json,
                "health_json": health_json,
                "updated_at": now,
            },
            index_elements=["agent_id"],
            update_values={
                "device_id": device_id,
                "device_info_json": dev_json,
                "snapshot_json": snap_json,
                "services_json": svc_json,
                "processes_json": proc_json,
                "health_json": health_json,
                "updated_at": now,
            },
        )


def get_remote_agent_snapshot(
    user_id: int,
    agent_id: int,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Retrieve the latest stored snapshot for an authenticated user's remote agent."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            select(
                remote_snapshots_table,
                remote_agents_table.c.agent_name,
                remote_agents_table.c.last_seen_at,
                remote_agents_table.c.is_revoked,
            )
            .select_from(
                remote_snapshots_table.join(
                    remote_agents_table, remote_agents_table.c.id == remote_snapshots_table.c.agent_id
                )
            )
            .where(
                remote_snapshots_table.c.agent_id == agent_id,
                remote_snapshots_table.c.user_id == user_id,
                remote_agents_table.c.is_revoked == 0,
            )
        ).mappings().first()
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
