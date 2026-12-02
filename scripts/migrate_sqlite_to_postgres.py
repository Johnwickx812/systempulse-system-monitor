#!/usr/bin/env python3
"""Safe, idempotent SQLite-to-PostgreSQL data migration utility for SystemPulse.

Preserves existing user IDs, emails, PBKDF2 password hashes/salts, devices,
remote agent tokens, monitoring history, service snapshots, alerts, and configs.
Never modifies or deletes the source SQLite database and creates an
integrity-verified backup prior to migration.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import Engine, select, text
from sqlalchemy.dialects import postgresql

PROJECT_DIR = Path(__file__).resolve().parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from config import get_db_path, normalize_database_url, redact_database_url  # noqa: E402
from db_schema import (  # noqa: E402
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
from migrations_manager import backup_sqlite_database, run_safe_migrations  # noqa: E402

SERIAL_TABLES = (
    "users",
    "devices",
    "remote_agents",
    "system_metrics",
    "service_status",
    "alert_history",
)

ALL_DATA_TABLES = (
    "users",
    "devices",
    "remote_agents",
    "monitoring_config",
    "alert_states",
    "remote_snapshots",
    "user_sessions",
    "system_metrics",
    "service_status",
    "alert_history",
)


@dataclass
class MigrationSummary:
    """Structured report of records inspected, migrated, skipped, and verified."""

    sqlite_path: Path
    backup_path: Path | None
    target_url_redacted: str
    dry_run: bool
    source_counts: dict[str, int]
    inserted_counts: dict[str, int]
    skipped_counts: dict[str, int]
    target_counts_after: dict[str, int]
    warnings: list[str]
    id_remaps: dict[str, dict[int, int]]


def _open_sqlite_readonly(sqlite_path: Path) -> sqlite3.Connection:
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {sqlite_path}")
    conn = sqlite3.connect(f"file:{sqlite_path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _read_sqlite_table(src: sqlite3.Connection, table_name: str, order_by: str = "") -> list[dict[str, Any]]:
    exists = src.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    if not exists:
        return []
    clause = f" ORDER BY {order_by}" if order_by else ""
    rows = src.execute(f"SELECT * FROM {table_name}{clause}").fetchall()
    return [dict(r) for r in rows]


def inspect_sqlite_source(sqlite_path: Path) -> dict[str, int]:
    """Return read-only row counts for all SystemPulse tables in the SQLite file."""
    src = _open_sqlite_readonly(sqlite_path)
    try:
        counts: dict[str, int] = {}
        for tbl in ALL_DATA_TABLES:
            exists = src.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (tbl,),
            ).fetchone()
            counts[tbl] = int(src.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]) if exists else 0
        return counts
    finally:
        src.close()


def _create_pg_engine(database_url: str) -> Engine:
    from sqlalchemy import create_engine

    normalized = normalize_database_url(database_url)
    if not normalized.startswith("postgresql"):
        raise ValueError("Target --database-url must be a PostgreSQL connection string (postgresql://...).")
    return create_engine(normalized, pool_pre_ping=True, future=True)


def _sync_postgres_sequences(pg_conn: Any) -> None:
    """Advance PostgreSQL SERIAL sequences after explicit-ID inserts."""
    for tbl in SERIAL_TABLES:
        pg_conn.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {tbl}), 1), "
                f"(SELECT COUNT(*) > 0 FROM {tbl}))"
            )
        )


def _migrate_id_mapped_table(
    pg_conn: Any,
    table: Any,
    rows: list[dict[str, Any]],
    natural_key_fn: Callable[[dict[str, Any]], tuple[Any, ...]],
    transform_fn: Callable[[dict[str, Any]], dict[str, Any] | None],
    existing_natural_keys: dict[tuple[Any, ...], int],
    existing_ids: set[int],
    warnings: list[str],
) -> tuple[int, int, dict[int, int]]:
    """Insert rows preserving IDs when free, deduplicating by natural key, and mapping IDs."""
    inserted = 0
    skipped = 0
    id_map: dict[int, int] = {}

    for raw in rows:
        src_id = int(raw["id"])
        row = transform_fn(raw)
        if row is None:
            skipped += 1
            continue

        nat_key = natural_key_fn(row)
        if nat_key in existing_natural_keys:
            id_map[src_id] = existing_natural_keys[nat_key]
            skipped += 1
            continue

        payload = {col.name: row.get(col.name, col.default.arg if col.default and col.default.is_scalar else None)
                   for col in table.columns if col.name != "id" and col.name in row}

        if src_id not in existing_ids:
            payload_with_id = {"id": src_id, **payload}
            pg_conn.execute(postgresql.insert(table).values(**payload_with_id))
            target_id = src_id
        else:
            res = pg_conn.execute(postgresql.insert(table).values(**payload).returning(table.c.id))
            target_id = int(res.scalar_one())
            warnings.append(
                f"{table.name}: id={src_id} already occupied in PostgreSQL; "
                f"inserted as id={target_id} and remapped foreign keys."
            )

        existing_ids.add(target_id)
        existing_natural_keys[nat_key] = target_id
        id_map[src_id] = target_id
        inserted += 1

    return inserted, skipped, id_map


def _migrate_append_table(
    pg_conn: Any,
    table: Any,
    rows: list[dict[str, Any]],
    dedup_key_fn: Callable[[dict[str, Any]], tuple[Any, ...]],
    transform_fn: Callable[[dict[str, Any]], dict[str, Any] | None],
    existing_keys: set[tuple[Any, ...]],
    existing_ids: set[int],
) -> tuple[int, int]:
    """Insert child log/metric rows safely without duplicate imports."""
    inserted = 0
    skipped = 0

    for raw in rows:
        row = transform_fn(raw)
        if row is None:
            skipped += 1
            continue

        key = dedup_key_fn(row)
        if key in existing_keys:
            skipped += 1
            continue

        src_id = int(raw["id"])
        payload = {col.name: row[col.name] for col in table.columns if col.name != "id" and col.name in row}
        if src_id not in existing_ids:
            payload = {"id": src_id, **payload}
            pg_conn.execute(postgresql.insert(table).values(**payload))
            existing_ids.add(src_id)
        else:
            res = pg_conn.execute(postgresql.insert(table).values(**payload).returning(table.c.id))
            existing_ids.add(int(res.scalar_one()))

        existing_keys.add(key)
        inserted += 1

    return inserted, skipped


def _migrate_upsert_ignore_table(
    pg_conn: Any,
    table: Any,
    rows: list[dict[str, Any]],
    conflict_cols: list[str],
    transform_fn: Callable[[dict[str, Any]], dict[str, Any] | None],
) -> tuple[int, int]:
    """Insert composite/natural-PK config or state rows with ON CONFLICT DO NOTHING."""
    inserted = 0
    skipped = 0
    returning_col = getattr(table.c, conflict_cols[0])
    for raw in rows:
        row = transform_fn(raw)
        if row is None:
            skipped += 1
            continue
        payload = {col.name: row[col.name] for col in table.columns if col.name in row}
        stmt = (
            postgresql.insert(table)
            .values(**payload)
            .on_conflict_do_nothing(index_elements=conflict_cols)
            .returning(returning_col)
        )
        res = pg_conn.execute(stmt).first()
        if res is not None:
            inserted += 1
        else:
            skipped += 1
    return inserted, skipped


def run_sqlite_to_postgres_migration(
    sqlite_path: Path,
    database_url: str,
    *,
    backup_dir: Path | None = None,
    create_backup: bool = True,
    dry_run: bool = False,
) -> MigrationSummary:
    """Migrate all users, devices, agents, metrics, alerts, and configs to PostgreSQL."""
    sqlite_path = Path(sqlite_path).resolve()
    source_counts = inspect_sqlite_source(sqlite_path)
    redacted_url = redact_database_url(normalize_database_url(database_url))

    backup_path: Path | None = None
    if create_backup and not dry_run:
        backup_path = backup_sqlite_database(sqlite_path, backup_dir=backup_dir)

    inserted_counts = {t: 0 for t in ALL_DATA_TABLES}
    skipped_counts = {t: 0 for t in ALL_DATA_TABLES}
    warnings: list[str] = []

    pg_engine = _create_pg_engine(database_url)
    try:
        if dry_run:
            # Read-only compatibility preview
            target_counts = {}
            with pg_engine.connect() as conn:
                for tbl in ALL_DATA_TABLES:
                    exists = conn.execute(
                        text("SELECT to_regclass(:tname)"),
                        {"tname": f"public.{tbl}"},
                    ).scalar_one_or_none()
                    target_counts[tbl] = (
                        int(conn.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar_one()) if exists else 0
                    )
            return MigrationSummary(
                sqlite_path=sqlite_path,
                backup_path=None,
                target_url_redacted=redacted_url,
                dry_run=True,
                source_counts=source_counts,
                inserted_counts=inserted_counts,
                skipped_counts=skipped_counts,
                target_counts_after=target_counts,
                warnings=warnings,
                id_remaps={},
            )

        run_safe_migrations(pg_engine)

        src = _open_sqlite_readonly(sqlite_path)
        try:
            users_rows = _read_sqlite_table(src, "users", "id ASC")
            devices_rows = _read_sqlite_table(src, "devices", "id ASC")
            agents_rows = _read_sqlite_table(src, "remote_agents", "id ASC")
            config_rows = _read_sqlite_table(src, "monitoring_config", "user_id ASC")
            alert_state_rows = _read_sqlite_table(src, "alert_states")
            snapshot_rows = _read_sqlite_table(src, "remote_snapshots", "agent_id ASC")
            session_rows = _read_sqlite_table(src, "user_sessions")
            metrics_rows = _read_sqlite_table(src, "system_metrics", "id ASC")
            service_rows = _read_sqlite_table(src, "service_status", "id ASC")
            alert_rows = _read_sqlite_table(src, "alert_history", "id ASC")
        finally:
            src.close()

        with pg_engine.begin() as pg_conn:
            # 1. Users
            existing_users_by_email = {
                str(r.email).strip().lower(): int(r.id)
                for r in pg_conn.execute(select(users_table.c.id, users_table.c.email))
            }
            existing_user_ids = set(existing_users_by_email.values())
            ins, skp, user_id_map = _migrate_id_mapped_table(
                pg_conn,
                users_table,
                users_rows,
                natural_key_fn=lambda r: (str(r["email"]).strip().lower(),),
                transform_fn=lambda r: {**r, "email": str(r["email"]).strip().lower()},
                existing_natural_keys={(k,): v for k, v in existing_users_by_email.items()},
                existing_ids=existing_user_ids,
                warnings=warnings,
            )
            inserted_counts["users"], skipped_counts["users"] = ins, skp

            # 2. Devices
            existing_devices = pg_conn.execute(
                select(devices_table.c.id, devices_table.c.user_id, devices_table.c.hostname, devices_table.c.os_name)
            ).all()
            existing_device_keys = {(int(r.user_id), str(r.hostname), str(r.os_name)): int(r.id) for r in existing_devices}
            existing_device_ids = {int(r.id) for r in existing_devices}

            def _tx_device(r: dict[str, Any]) -> dict[str, Any] | None:
                uid = user_id_map.get(int(r["user_id"]))
                if uid is None:
                    return None
                return {**r, "user_id": uid}

            ins, skp, device_id_map = _migrate_id_mapped_table(
                pg_conn,
                devices_table,
                devices_rows,
                natural_key_fn=lambda r: (int(r["user_id"]), str(r["hostname"]), str(r["os_name"])),
                transform_fn=_tx_device,
                existing_natural_keys=existing_device_keys,
                existing_ids=existing_device_ids,
                warnings=warnings,
            )
            inserted_counts["devices"], skipped_counts["devices"] = ins, skp

            # 3. Remote Agents
            existing_agents = pg_conn.execute(
                select(remote_agents_table.c.id, remote_agents_table.c.token_hash)
            ).all()
            existing_agent_keys = {(str(r.token_hash),): int(r.id) for r in existing_agents}
            existing_agent_ids = {int(r.id) for r in existing_agents}

            def _tx_agent(r: dict[str, Any]) -> dict[str, Any] | None:
                uid = user_id_map.get(int(r["user_id"]))
                if uid is None:
                    return None
                raw_did = r.get("device_id")
                mapped_did = device_id_map.get(int(raw_did)) if raw_did is not None else None
                return {
                    **r,
                    "user_id": uid,
                    "device_id": mapped_did,
                    "machine_fingerprint": r.get("machine_fingerprint"),
                }

            ins, skp, agent_id_map = _migrate_id_mapped_table(
                pg_conn,
                remote_agents_table,
                agents_rows,
                natural_key_fn=lambda r: (str(r["token_hash"]),),
                transform_fn=_tx_agent,
                existing_natural_keys=existing_agent_keys,
                existing_ids=existing_agent_ids,
                warnings=warnings,
            )
            inserted_counts["remote_agents"], skipped_counts["remote_agents"] = ins, skp

            # 4. Monitoring Config
            ins, skp = _migrate_upsert_ignore_table(
                pg_conn,
                monitoring_config_table,
                config_rows,
                ["user_id"],
                lambda r: (
                    {**r, "user_id": user_id_map[int(r["user_id"])]}
                    if int(r["user_id"]) in user_id_map
                    else None
                ),
            )
            inserted_counts["monitoring_config"], skipped_counts["monitoring_config"] = ins, skp

            # 5. Alert States
            def _tx_alert_state(r: dict[str, Any]) -> dict[str, Any] | None:
                uid = user_id_map.get(int(r["user_id"]))
                did = device_id_map.get(int(r["device_id"]))
                if uid is None or did is None:
                    return None
                return {**r, "user_id": uid, "device_id": did}

            ins, skp = _migrate_upsert_ignore_table(
                pg_conn,
                alert_states_table,
                alert_state_rows,
                ["user_id", "device_id", "target_key"],
                _tx_alert_state,
            )
            inserted_counts["alert_states"], skipped_counts["alert_states"] = ins, skp

            # 6. Remote Snapshots
            def _tx_snapshot(r: dict[str, Any]) -> dict[str, Any] | None:
                aid = agent_id_map.get(int(r["agent_id"]))
                uid = user_id_map.get(int(r["user_id"]))
                did = device_id_map.get(int(r["device_id"]))
                if aid is None or uid is None or did is None:
                    return None
                return {**r, "agent_id": aid, "user_id": uid, "device_id": did}

            ins, skp = _migrate_upsert_ignore_table(
                pg_conn,
                remote_snapshots_table,
                snapshot_rows,
                ["agent_id"],
                _tx_snapshot,
            )
            inserted_counts["remote_snapshots"], skipped_counts["remote_snapshots"] = ins, skp

            # 7. User Sessions
            ins, skp = _migrate_upsert_ignore_table(
                pg_conn,
                user_sessions_table,
                session_rows,
                ["token_hash"],
                lambda r: (
                    {**r, "user_id": user_id_map[int(r["user_id"])]}
                    if int(r["user_id"]) in user_id_map
                    else None
                ),
            )
            inserted_counts["user_sessions"], skipped_counts["user_sessions"] = ins, skp

            # 8. System Metrics
            def _tx_user_dev(r: dict[str, Any]) -> dict[str, Any] | None:
                uid = user_id_map.get(int(r["user_id"]))
                did = device_id_map.get(int(r["device_id"]))
                if uid is None or did is None:
                    return None
                return {**r, "user_id": uid, "device_id": did}

            ex_metrics = pg_conn.execute(
                select(
                    system_metrics_table.c.id,
                    system_metrics_table.c.user_id,
                    system_metrics_table.c.device_id,
                    system_metrics_table.c.recorded_at,
                )
            ).all()
            ins, skp = _migrate_append_table(
                pg_conn,
                system_metrics_table,
                metrics_rows,
                dedup_key_fn=lambda r: (int(r["user_id"]), int(r["device_id"]), str(r["recorded_at"])),
                transform_fn=_tx_user_dev,
                existing_keys={(int(r.user_id), int(r.device_id), str(r.recorded_at)) for r in ex_metrics},
                existing_ids={int(r.id) for r in ex_metrics},
            )
            inserted_counts["system_metrics"], skipped_counts["system_metrics"] = ins, skp

            # 9. Service Status
            ex_services = pg_conn.execute(
                select(
                    service_status_table.c.id,
                    service_status_table.c.user_id,
                    service_status_table.c.device_id,
                    service_status_table.c.recorded_at,
                    service_status_table.c.service_name,
                )
            ).all()
            ins, skp = _migrate_append_table(
                pg_conn,
                service_status_table,
                service_rows,
                dedup_key_fn=lambda r: (
                    int(r["user_id"]),
                    int(r["device_id"]),
                    str(r["recorded_at"]),
                    str(r["service_name"]),
                ),
                transform_fn=_tx_user_dev,
                existing_keys={
                    (int(r.user_id), int(r.device_id), str(r.recorded_at), str(r.service_name))
                    for r in ex_services
                },
                existing_ids={int(r.id) for r in ex_services},
            )
            inserted_counts["service_status"], skipped_counts["service_status"] = ins, skp

            # 10. Alert History
            ex_alerts = pg_conn.execute(
                select(
                    alert_history_table.c.id,
                    alert_history_table.c.user_id,
                    alert_history_table.c.device_id,
                    alert_history_table.c.created_at,
                    alert_history_table.c.alert_type,
                    alert_history_table.c.metric_or_service,
                )
            ).all()
            ins, skp = _migrate_append_table(
                pg_conn,
                alert_history_table,
                alert_rows,
                dedup_key_fn=lambda r: (
                    int(r["user_id"]),
                    int(r["device_id"]),
                    str(r["created_at"]),
                    str(r["alert_type"]),
                    str(r["metric_or_service"]),
                ),
                transform_fn=_tx_user_dev,
                existing_keys={
                    (
                        int(r.user_id),
                        int(r.device_id),
                        str(r.created_at),
                        str(r.alert_type),
                        str(r.metric_or_service),
                    )
                    for r in ex_alerts
                },
                existing_ids={int(r.id) for r in ex_alerts},
            )
            inserted_counts["alert_history"], skipped_counts["alert_history"] = ins, skp

            _sync_postgres_sequences(pg_conn)

        # Verify target counts after commit
        target_counts_after: dict[str, int] = {}
        with pg_engine.connect() as conn:
            for tbl in ALL_DATA_TABLES:
                target_counts_after[tbl] = int(conn.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar_one())

        return MigrationSummary(
            sqlite_path=sqlite_path,
            backup_path=backup_path,
            target_url_redacted=redacted_url,
            dry_run=False,
            source_counts=source_counts,
            inserted_counts=inserted_counts,
            skipped_counts=skipped_counts,
            target_counts_after=target_counts_after,
            warnings=warnings,
            id_remaps={
                "users": user_id_map,
                "devices": device_id_map,
                "remote_agents": agent_id_map,
            },
        )
    finally:
        pg_engine.dispose()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safely migrate SystemPulse data from SQLite to PostgreSQL without losing IDs or password hashes."
    )
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=get_db_path(),
        help="Path to source SQLite database (default: resolved data/systempulse.db).",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="Target PostgreSQL DATABASE_URL (defaults to DATABASE_URL environment variable).",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=None,
        help="Optional directory to store verified pre-migration SQLite backup.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect source SQLite and target PostgreSQL counts without modifying anything.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Required explicit confirmation to execute writes against the target PostgreSQL database.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if not args.database_url:
        print("ERROR: Provide --database-url or set DATABASE_URL to a PostgreSQL database.", file=sys.stderr)
        return 2
    if not args.dry_run and not args.yes:
        print(
            "REFUSING WRITE: Pass --yes to confirm migration against the target PostgreSQL database, "
            "or --dry-run to inspect counts read-only.",
            file=sys.stderr,
        )
        return 2

    summary = run_sqlite_to_postgres_migration(
        args.sqlite_path,
        args.database_url,
        backup_dir=args.backup_dir,
        create_backup=not args.dry_run,
        dry_run=args.dry_run,
    )

    print(f"Source SQLite : {summary.sqlite_path}")
    print(f"Target DB     : {summary.target_url_redacted}")
    if summary.backup_path:
        print(f"Verified Backup: {summary.backup_path}")
    print(f"Mode          : {'DRY-RUN' if summary.dry_run else 'EXECUTED'}")
    for tbl in ALL_DATA_TABLES:
        print(
            f"  - {tbl:18s} | source={summary.source_counts[tbl]:4d} "
            f"| inserted={summary.inserted_counts[tbl]:4d} "
            f"| skipped={summary.skipped_counts[tbl]:4d} "
            f"| target_after={summary.target_counts_after[tbl]:4d}"
        )
    if summary.warnings:
        print("Warnings:")
        for w in summary.warnings:
            print(f"  ! {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
