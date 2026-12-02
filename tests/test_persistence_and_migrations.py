"""Tests verifying user/data persistence, non-destructive migrations, backups, and PostgreSQL config."""

from __future__ import annotations

import io
import sqlite3
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from auth import authenticate_user, hash_password, register_user  # noqa: E402
from backend.db import (  # noqa: E402
    initialize_backend_database,
    is_ephemeral_render_filesystem,
)
from backend.main import create_app  # noqa: E402
from config import (  # noqa: E402
    get_database_backend_info,
    get_database_url,
    normalize_database_url,
    redact_database_url,
)
from database import (  # noqa: E402
    DatabaseError,
    _get_engine,
    authenticate_remote_agent_token,
    create_remote_agent,
    get_alert_history,
    get_connection,
    get_engine,
    get_metrics_history,
    get_monitoring_config,
    init_db,
    insert_alert,
    insert_system_metric,
    list_remote_agents,
    update_monitoring_config,
    upsert_device,
)
from db_schema import metadata, users_table  # noqa: E402
from migrations_manager import backup_sqlite_database, get_applied_migration_versions  # noqa: E402


def test_user_devices_and_history_persist_across_restarts_and_reinit(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "persistent.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))
    init_db(db_file)

    ok, msg, user_id = register_user(
        "Alice Admin",
        "alice@example.com",
        "StrongPass123!",
        "StrongPass123!",
        db_path=db_file,
    )
    assert ok and user_id is not None, msg

    device_id = upsert_device(
        user_id=user_id,
        device_data={
            "hostname": "alice-ubuntu",
            "os_name": "Linux",
            "os_version": "Ubuntu 24.04",
            "architecture": "x86_64",
            "processor": "Ryzen 7",
            "cpu_cores": 8,
            "total_ram_bytes": 32 * 1024**3,
        },
        db_path=db_file,
    )
    agent_id, device_token = create_remote_agent(
        user_id,
        "alice-ubuntu",
        machine_fingerprint="fp-alice-123",
        db_path=db_file,
    )
    insert_system_metric(
        user_id,
        device_id,
        {
            "cpu_percent": 31.5,
            "ram_percent": 52.0,
            "ram_used_bytes": 16 * 1024**3,
            "ram_total_bytes": 32 * 1024**3,
            "disk_percent": 41.0,
            "disk_partitions": [{"mountpoint": "/", "percent": 41.0}],
            "net_bytes_sent": 5_000_000,
            "net_bytes_recv": 12_000_000,
            "net_upload_bps": 10.5,
            "net_download_bps": 25.0,
            "uptime_seconds": 86_400,
            "overall_status": "NORMAL",
        },
        db_path=db_file,
    )
    insert_alert(
        user_id,
        device_id,
        {
            "alert_type": "THRESHOLD",
            "metric_or_service": "CPU",
            "actual_value": "82.0%",
            "threshold_value": "80.0%",
            "severity": "WARNING",
            "message": "CPU warning test",
        },
        db_path=db_file,
    )
    cfg_update = get_monitoring_config(user_id, db_path=db_file)
    cfg_update["retention_days"] = 60
    cfg_update["refresh_interval_sec"] = 30
    update_monitoring_config(user_id, cfg_update, db_path=db_file)

    with get_connection(db_file) as conn:
        original_auth_row = conn.execute(
            select(users_table.c.password_hash, users_table.c.password_salt).where(users_table.c.id == user_id)
        ).first()
    assert original_auth_row is not None

    # Simulate application/container restart + redeploy init_db()
    get_engine(db_file).dispose()
    _get_engine.cache_clear()
    init_db(db_file)

    # Original user still authenticates directly and via FastAPI
    login_ok, _, logged_in_user = authenticate_user("alice@example.com", "StrongPass123!", db_path=db_file)
    assert login_ok and logged_in_user is not None
    assert logged_in_user["id"] == user_id

    with get_connection(db_file) as conn:
        after_auth_row = conn.execute(
            select(users_table.c.password_hash, users_table.c.password_salt).where(users_table.c.id == user_id)
        ).first()
    assert after_auth_row == original_auth_row

    with TestClient(create_app()) as client:
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "alice@example.com", "password": "StrongPass123!"},
        )
        assert resp.status_code == 200
        assert resp.json()["user"]["email"] == "alice@example.com"

    # Existing device, agent credential, telemetry history, alerts, and settings survive intact
    auth_agent = authenticate_remote_agent_token(device_token, db_path=db_file)
    assert auth_agent is not None and auth_agent["id"] == agent_id
    agents = list_remote_agents(user_id, db_path=db_file)
    assert len(agents) == 1 and agents[0]["machine_fingerprint"] == "fp-alice-123"
    assert len(get_metrics_history(user_id, device_id=device_id, db_path=db_file)) == 1
    assert len(get_alert_history(user_id, device_id=device_id, db_path=db_file)) == 1
    cfg = get_monitoring_config(user_id, db_path=db_file)
    assert cfg["retention_days"] == 60
    assert cfg["refresh_interval_sec"] == 30


def test_legacy_pre_migration_db_upgrades_safely_with_verified_backup(tmp_path: Path) -> None:
    legacy_db = tmp_path / "legacy.db"
    pw_hash, pw_salt = hash_password("LegacyPass99!")

    # Create a legacy pre-schema_migrations SQLite database lacking remote_agents.machine_fingerprint
    raw = sqlite3.connect(str(legacy_db))
    try:
        raw.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE remote_agents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                device_id INTEGER,
                agent_name TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                token_prefix TEXT NOT NULL,
                last_seen_at TEXT,
                created_at TEXT NOT NULL,
                is_revoked INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        raw.execute(
            "INSERT INTO users (full_name, email, password_hash, password_salt, created_at) VALUES (?, ?, ?, ?, ?)",
            ("Legacy User", "legacy@example.com", pw_hash, pw_salt, "2026-01-01T00:00:00+00:00"),
        )
        raw.execute(
            "INSERT INTO remote_agents (user_id, device_id, agent_name, token_hash, token_prefix, created_at, is_revoked) "
            "VALUES (?, NULL, ?, ?, ?, ?, 0)",
            (1, "old-workstation", "deadbeefhash", "deadbeef", "2026-01-01T00:00:00+00:00"),
        )
        raw.commit()
    finally:
        raw.close()

    # Run non-destructive migrations
    init_db(legacy_db)

    # Verified pre-migration backup must exist
    backups = list((tmp_path / "backups").glob("legacy_backup_*.db"))
    assert len(backups) == 1
    bconn = sqlite3.connect(str(backups[0]))
    try:
        assert bconn.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
    finally:
        bconn.close()

    # Migration versions recorded + missing column added cleanly
    engine = get_engine(legacy_db)
    assert {1, 2, 3}.issubset(get_applied_migration_versions(engine))
    cols = {c["name"] for c in inspect(engine).get_columns("remote_agents")}
    assert "machine_fingerprint" in cols

    # Legacy user password & agent row preserved verbatim
    ok, _, user = authenticate_user("legacy@example.com", "LegacyPass99!", db_path=legacy_db)
    assert ok and user is not None and user["email"] == "legacy@example.com"
    agents = list_remote_agents(user["id"], db_path=legacy_db)
    assert len(agents) == 1 and agents[0]["agent_name"] == "old-workstation"


def test_sqlite_backup_creates_unique_integrity_checked_files(tmp_path: Path) -> None:
    db_file = tmp_path / "app.db"
    init_db(db_file)
    b1 = backup_sqlite_database(db_file)
    b2 = backup_sqlite_database(db_file)
    assert b1 is not None and b2 is not None
    assert b1 != b2
    assert b1.exists() and b2.exists()


def test_database_url_normalization_and_no_silent_sqlite_fallback(monkeypatch) -> None:
    assert (
        normalize_database_url("postgres://spuser:MySecret@pg.example.com:5432/systempulse")
        == "postgresql+psycopg://spuser:MySecret@pg.example.com:5432/systempulse"
    )
    assert (
        redact_database_url("postgresql+psycopg://spuser:MySecret@pg.example.com:5432/systempulse")
        == "postgresql+psycopg://spuser:***@pg.example.com:5432/systempulse"
    )

    monkeypatch.setenv("DATABASE_URL", "postgres://sp:pw@127.0.0.1:59999/nonexistent?connect_timeout=1")
    assert get_database_url().startswith("postgresql+psycopg://")
    info = get_database_backend_info()
    assert info["backend"] == "postgresql"
    assert info["is_postgresql"] is True
    assert "pw" not in str(info["target"])

    # Configured PostgreSQL must fail loudly instead of silently falling back to SQLite
    _get_engine.cache_clear()
    with pytest.raises(DatabaseError):
        init_db()


def test_postgresql_ddl_compilation_and_alembic_offline_sql() -> None:
    pg_dialect = postgresql.dialect()
    compiled_ddl = "\n".join(str(CreateTable(tbl).compile(dialect=pg_dialect)) for tbl in metadata.sorted_tables)
    assert "BIGINT" in compiled_ddl
    assert "total_ram_bytes BIGINT" in compiled_ddl
    assert "net_bytes_recv BIGINT" in compiled_ddl

    cfg = AlembicConfig(str(PROJECT_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", "postgresql+psycopg://user:pass@localhost/systempulse")

    buf = io.StringIO()
    with redirect_stdout(buf):
        alembic_command.upgrade(cfg, "head", sql=True)
    sql_output = buf.getvalue()
    assert "CREATE TABLE users" in sql_output
    assert "CREATE TABLE remote_agents" in sql_output


def test_backend_persistence_guards_and_health_fields(tmp_path: Path, monkeypatch) -> None:
    assert is_ephemeral_render_filesystem("postgresql+psycopg://u:p@host/db") is False

    db_file = tmp_path / "guard.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))
    init_db(db_file)
    with TestClient(create_app()) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["status"] == "ok"
        assert payload["storage_mode"] == "persistent"
        assert payload["database_backend"] == "sqlite"

        resp_live = client.get("/health?check_db=true")
        assert resp_live.status_code == 200
        assert resp_live.json()["database_connected"] is True

    # Strictly fail anywhere if SYSTEMPULSE_REQUIRE_PERSISTENT_DB=true without Postgres or persistent disk
    monkeypatch.setenv("SYSTEMPULSE_REQUIRE_PERSISTENT_DB", "true")
    with pytest.raises(RuntimeError):
        initialize_backend_database()

    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(RuntimeError):
        initialize_backend_database()


def test_neon_pooled_and_ssl_urls_supported() -> None:
    neon_pooled = (
        "postgresql://neondb_owner:pw@ep-cool-1234-pooler.us-east-2.aws.neon.tech/"
        "neondb?sslmode=require&channel_binding=require"
    )
    norm = normalize_database_url(neon_pooled)
    assert norm.startswith("postgresql+psycopg://")
    assert "sslmode=require" in norm
    assert "channel_binding=require" in norm

    _get_engine.cache_clear()
    eng = _get_engine(norm)
    try:
        assert eng.dialect.name == "postgresql"
        assert eng.dialect.driver == "psycopg"
        assert eng.pool._pre_ping is True
        assert eng.pool._recycle == 280
    finally:
        eng.dispose()
        _get_engine.cache_clear()
