"""Tests for scripts/migrate_sqlite_to_postgres.py."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from auth import authenticate_user, register_user  # noqa: E402
from backend.main import create_app  # noqa: E402
from config import normalize_database_url  # noqa: E402
from database import (  # noqa: E402
    _get_engine,
    authenticate_remote_agent_token,
    create_remote_agent,
    get_alert_history,
    get_metrics_history,
    get_monitoring_config,
    init_db,
    insert_alert,
    insert_system_metric,
    update_monitoring_config,
    upsert_alert_state,
    upsert_device,
)
from db_schema import users_table  # noqa: E402
from scripts.migrate_sqlite_to_postgres import (  # noqa: E402
    ALL_DATA_TABLES,
    inspect_sqlite_source,
    main as migrate_cli_main,
    run_sqlite_to_postgres_migration,
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_cli_refuses_execution_without_yes_or_dry_run(tmp_path: Path) -> None:
    db_file = tmp_path / "source.db"
    init_db(db_file)
    rc = migrate_cli_main(
        [
            "--sqlite-path",
            str(db_file),
            "--database-url",
            "postgresql://user:pass@127.0.0.1:59999/nonexistent",
        ]
    )
    assert rc == 2


def test_inspect_sqlite_source_counts_and_read_only(tmp_path: Path) -> None:
    db_file = tmp_path / "src.db"
    init_db(db_file)
    ok, _, uid = register_user("Tester", "tester@example.com", "StrongPass123!", "StrongPass123!", db_path=db_file)
    assert ok and uid is not None
    upsert_device(uid, {"hostname": "test-linux", "os_name": "Linux"}, db_path=db_file)
    before_hash = _sha256_file(db_file)

    counts = inspect_sqlite_source(db_file)
    assert counts["users"] == 1
    assert counts["devices"] == 1
    assert counts["monitoring_config"] == 1
    assert _sha256_file(db_file) == before_hash


def test_sqlite_to_postgres_migration_end_to_end_live_postgres(tmp_path: Path, monkeypatch) -> None:
    pg_url = os.environ.get("SYSTEMPULSE_TEST_POSTGRES_URL", "").strip()
    if not pg_url:
        pytest.skip("Set SYSTEMPULSE_TEST_POSTGRES_URL to run live PostgreSQL migration test.")

    # Reset target test schema cleanly inside the disposable test database
    pg_engine = create_engine(normalize_database_url(pg_url), future=True)
    try:
        with pg_engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    finally:
        pg_engine.dispose()
    _get_engine.cache_clear()

    # Build populated SQLite database mirroring production structure (including >32-bit RAM values)
    src_db = tmp_path / "source.db"
    init_db(src_db)
    ok, _, uid = register_user(
        "Migration User",
        "migrate@example.com",
        "StrongPass99!",
        "StrongPass99!",
        db_path=src_db,
    )
    assert ok and uid is not None

    did = upsert_device(
        uid,
        {
            "hostname": "prod-workstation",
            "os_name": "Linux",
            "os_version": "Ubuntu 24.04",
            "architecture": "x86_64",
            "processor": "Intel Core",
            "cpu_cores": 8,
            "total_ram_bytes": 16 * 1024**3,
        },
        db_path=src_db,
    )
    aid, agent_token = create_remote_agent(
        uid,
        "prod-workstation",
        machine_fingerprint="fp-migration-01",
        db_path=src_db,
    )
    insert_system_metric(
        uid,
        did,
        {
            "cpu_percent": 22.5,
            "ram_percent": 50.0,
            "ram_used_bytes": 8 * 1024**3,
            "ram_total_bytes": 16 * 1024**3,
            "disk_percent": 45.0,
            "disk_partitions": [{"mountpoint": "/", "percent": 45.0}],
            "net_bytes_sent": 4_000_000_000,
            "net_bytes_recv": 9_000_000_000,
            "net_upload_bps": 120.0,
            "net_download_bps": 240.0,
            "uptime_seconds": 99_999,
            "overall_status": "NORMAL",
        },
        db_path=src_db,
    )
    upsert_alert_state(uid, did, "CPU", "WARNING", db_path=src_db)
    insert_alert(
        uid,
        did,
        {
            "alert_type": "THRESHOLD",
            "metric_or_service": "CPU",
            "actual_value": "85.0%",
            "threshold_value": "80.0%",
            "severity": "WARNING",
            "message": "Threshold test alert",
        },
        db_path=src_db,
    )
    cfg = get_monitoring_config(uid, db_path=src_db)
    cfg["retention_days"] = 90
    update_monitoring_config(uid, cfg, db_path=src_db)

    src_hash_before = _sha256_file(src_db)

    # 1. Dry-run leaves target empty and creates no side effects
    dry_summary = run_sqlite_to_postgres_migration(src_db, pg_url, dry_run=True)
    assert dry_summary.dry_run is True
    assert all(v == 0 for v in dry_summary.target_counts_after.values())

    # 2. Execute migration with verified backup
    backup_dir = tmp_path / "pg_mig_backups"
    summary = run_sqlite_to_postgres_migration(
        src_db,
        pg_url,
        backup_dir=backup_dir,
        create_backup=True,
        dry_run=False,
    )
    assert summary.backup_path is not None and summary.backup_path.is_file()
    bconn = sqlite3.connect(str(summary.backup_path))
    try:
        assert bconn.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
    finally:
        bconn.close()

    # Source SQLite file remained 100% unmodified
    assert _sha256_file(src_db) == src_hash_before

    for tbl in ALL_DATA_TABLES:
        assert summary.target_counts_after[tbl] == summary.source_counts[tbl], f"Mismatch in {tbl}"
        assert summary.inserted_counts[tbl] == summary.source_counts[tbl]

    # 3. Verify credentials, IDs, password hash/salt, and FastAPI login against PostgreSQL
    monkeypatch.setenv("DATABASE_URL", pg_url)
    _get_engine.cache_clear()

    login_ok, _, pg_user = authenticate_user("migrate@example.com", "StrongPass99!")
    assert login_ok and pg_user is not None
    assert pg_user["id"] == uid
    assert pg_user["email"] == "migrate@example.com"

    with TestClient(create_app()) as client:
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "migrate@example.com", "password": "StrongPass99!"},
        )
        assert resp.status_code == 200
        token = resp.json()["access_token"]
        devs = client.get("/api/devices", headers={"Authorization": f"Bearer {token}"})
        assert devs.status_code == 200
        assert len(devs.json()["devices"]) == 1
        assert devs.json()["devices"][0]["id"] == aid

    auth_agent = authenticate_remote_agent_token(agent_token)
    assert auth_agent is not None and auth_agent["id"] == aid
    assert len(get_metrics_history(uid, device_id=did)) == 1
    assert len(get_alert_history(uid, device_id=did)) == 1
    assert get_monitoring_config(uid)["retention_days"] == 90

    # Verify exact password_hash & password_salt match SQLite verbatim
    with sqlite3.connect(f"file:{src_db}?mode=ro", uri=True) as sconn:
        src_auth = sconn.execute("SELECT password_hash, password_salt, created_at FROM users WHERE id = ?", (uid,)).fetchone()
    pg_check_engine = create_engine(normalize_database_url(pg_url), future=True)
    try:
        with pg_check_engine.connect() as pconn:
            pg_auth = pconn.execute(
                select(users_table.c.password_hash, users_table.c.password_salt, users_table.c.created_at).where(
                    users_table.c.id == uid
                )
            ).first()
            assert tuple(pg_auth) == tuple(src_auth)
    finally:
        pg_check_engine.dispose()

    # 4. Duplicate-import safety: running migration again inserts 0 and preserves counts
    rerun = run_sqlite_to_postgres_migration(src_db, pg_url, backup_dir=backup_dir, dry_run=False)
    for tbl in ALL_DATA_TABLES:
        assert rerun.inserted_counts[tbl] == 0
        assert rerun.skipped_counts[tbl] == rerun.source_counts[tbl]
        expected_count = 1 if tbl == "user_sessions" else summary.source_counts[tbl]
        assert rerun.target_counts_after[tbl] == expected_count

    # 5. Sequence synchronization: inserting a brand-new user allocates next free ID cleanly
    ok2, msg2, uid2 = register_user("Second User", "second@example.com", "StrongPass99!", "StrongPass99!")
    assert ok2 and uid2 is not None and uid2 > uid, msg2
