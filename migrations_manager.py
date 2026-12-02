"""Safe, versioned database migration and SQLite backup utilities.

Guarantees that schema upgrades never drop, reset, or overwrite existing user
records, password hashes, registered devices, or historical telemetry.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from sqlalchemy import Engine, inspect, select, text

from db_schema import metadata, schema_migrations_table


class MigrationError(Exception):
    """Raised when a backup check or schema migration fails."""


def backup_sqlite_database(db_path: Path, backup_dir: Path | None = None) -> Path | None:
    """Create and integrity-verify a non-destructive backup of an existing SQLite file.

    Returns the backup Path, or None if the source file does not exist or is empty.
    Never overwrites an existing backup file.
    """
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return None

    target_dir = backup_dir or (db_path.parent / "backups")
    target_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    candidate = target_dir / f"{db_path.stem}_backup_{ts}.db"
    counter = 1
    while candidate.exists():
        candidate = target_dir / f"{db_path.stem}_backup_{ts}_{counter}.db"
        counter += 1

    src_conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(str(candidate))
    try:
        src_conn.backup(dst_conn)
        check = dst_conn.execute("PRAGMA integrity_check;").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise MigrationError(f"Backup integrity verification failed for {candidate}: {check}")
    except sqlite3.Error as exc:
        raise MigrationError(f"SQLite backup failed: {exc}") from exc
    finally:
        src_conn.close()
        dst_conn.close()

    return candidate


def _migration_0001_initial_schema(engine: Engine) -> None:
    """Create any missing tables non-destructively (never drops existing tables)."""
    metadata.create_all(engine, checkfirst=True)


def _migration_0002_add_machine_fingerprint(engine: Engine) -> None:
    """Add remote_agents.machine_fingerprint safely if upgrading an older database."""
    with engine.begin() as conn:
        insp = inspect(conn)
        if "remote_agents" not in insp.get_table_names():
            return
        cols = {c["name"] for c in insp.get_columns("remote_agents")}
        if "machine_fingerprint" not in cols:
            conn.execute(text("ALTER TABLE remote_agents ADD COLUMN machine_fingerprint TEXT"))


def _migration_0003_ensure_indexes(engine: Engine) -> None:
    """Ensure performance indexes exist without disturbing stored rows."""
    metadata.create_all(engine, checkfirst=True)


MIGRATIONS: list[tuple[int, str, Callable[[Engine], None]]] = [
    (1, "0001_initial_schema", _migration_0001_initial_schema),
    (2, "0002_add_remote_agents_machine_fingerprint", _migration_0002_add_machine_fingerprint),
    (3, "0003_ensure_indexes", _migration_0003_ensure_indexes),
]


def get_applied_migration_versions(engine: Engine) -> set[int]:
    """Return the set of migration versions already recorded in schema_migrations."""
    with engine.connect() as conn:
        insp = inspect(conn)
        if "schema_migrations" not in insp.get_table_names():
            return set()
        rows = conn.execute(select(schema_migrations_table.c.version)).fetchall()
        return {int(r[0]) for r in rows}


def run_safe_migrations(engine: Engine, sqlite_path: Path | None = None) -> list[int]:
    """Apply pending versioned migrations safely, taking a verified SQLite backup first.

    Returns the list of newly applied migration version numbers.
    """
    applied = get_applied_migration_versions(engine)
    pending = [(ver, name, fn) for ver, name, fn in MIGRATIONS if ver not in applied]
    if not pending:
        return []

    # Back up existing non-empty SQLite databases before applying pending migrations
    if sqlite_path is not None and sqlite_path.is_file() and sqlite_path.stat().st_size > 0:
        backup_sqlite_database(sqlite_path)

    # Ensure schema_migrations table exists first without altering any existing user tables
    schema_migrations_table.create(engine, checkfirst=True)

    newly_applied: list[int] = []
    for ver, name, fn in pending:
        try:
            fn(engine)
            with engine.begin() as conn:
                conn.execute(
                    schema_migrations_table.insert().values(
                        version=ver,
                        name=name,
                        applied_at=datetime.now(timezone.utc).isoformat(),
                    )
                )
            newly_applied.append(ver)
        except Exception as exc:
            raise MigrationError(f"Migration {ver} ({name}) failed cleanly: {exc}") from exc

    return newly_applied
