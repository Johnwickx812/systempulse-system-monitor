"""Backend database configuration and persistence helpers for SystemPulse.

Supports persistent external PostgreSQL via `DATABASE_URL` (recommended for
Render + Streamlit Cloud), Render Persistent Disk SQLite (`RENDER_DISK_PATH`),
and local SQLite for development.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from config import (
    get_configured_database_url,
    get_database_backend_info,
    get_database_url,
    get_db_path,
    redact_database_url,
)
from database import init_db

logger = logging.getLogger("systempulse.backend.db")


def resolve_backend_db_path() -> Path:
    """Resolve the local SQLite database path for the FastAPI backend.

    Supports:
      - `SYSTEMPULSE_DB_PATH` (recommended on Render Persistent Disk, e.g. `/var/data/systempulse.db`)
      - `RENDER_DISK_PATH` (if mounted without explicit SYSTEMPULSE_DB_PATH)
      - Local `data/systempulse.db` fallback for local development
    """
    if not os.environ.get("SYSTEMPULSE_DB_PATH") and os.environ.get("RENDER_DISK_PATH"):
        disk_dir = Path(os.environ["RENDER_DISK_PATH"])
        return disk_dir / "systempulse.db"
    return get_db_path()


def resolve_backend_db_target() -> str | Path:
    """Resolve the active database target (PostgreSQL URL if configured, else SQLite Path)."""
    if get_configured_database_url() is not None:
        return get_database_url()
    return resolve_backend_db_path()


def is_ephemeral_render_filesystem(db_target: Path | str | None = None) -> bool:
    """Detect if running on Render without external PostgreSQL or a persistent disk mount."""
    if db_target is None:
        db_target = resolve_backend_db_target()

    if isinstance(db_target, str):
        if "://" in db_target:
            return db_target.startswith("sqlite:") and _is_ephemeral_render_sqlite_path(
                Path(db_target.replace("sqlite:///", "", 1))
            )
        db_target = Path(db_target)

    return _is_ephemeral_render_sqlite_path(db_target)


def _is_ephemeral_render_sqlite_path(db_path: Path) -> bool:
    """Return True if running in a Render environment using a non-disk SQLite path."""
    on_render = bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
    if not on_render:
        return False
    disk_mount = os.environ.get("RENDER_DISK_PATH", "/var/data")
    try:
        return not str(db_path.resolve()).startswith(str(Path(disk_mount).resolve()))
    except OSError:
        return True


def _is_persistent_disk_path(db_target: Path | str) -> bool:
    """Return True if db_target resolves inside a configured persistent disk mount."""
    if isinstance(db_target, str):
        if db_target.startswith("postgresql"):
            return True
        raw_path = db_target.replace("sqlite:///", "", 1) if db_target.startswith("sqlite:///") else db_target
        target_path = Path(raw_path)
    else:
        target_path = db_target

    disk_mount = os.environ.get("RENDER_DISK_PATH")
    if not disk_mount:
        return False
    try:
        return str(target_path.resolve()).startswith(str(Path(disk_mount).resolve()))
    except OSError:
        return False


def initialize_backend_database() -> str | Path:
    """Initialize backend schema/migrations safely and enforce persistent storage when required."""
    db_target = resolve_backend_db_target()
    is_postgres = isinstance(db_target, str) and db_target.startswith("postgresql")
    ephemeral = is_ephemeral_render_filesystem(db_target)
    require_persistent = os.environ.get("SYSTEMPULSE_REQUIRE_PERSISTENT_DB", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    if require_persistent and not is_postgres and (ephemeral or not _is_persistent_disk_path(db_target)):
        raise RuntimeError(
            "SYSTEMPULSE_REQUIRE_PERSISTENT_DB is enabled, but neither DATABASE_URL (PostgreSQL) "
            "nor a persistent disk mount (RENDER_DISK_PATH) is configured."
        )

    if ephemeral:
        logger.warning(
            "Running on Render without PostgreSQL DATABASE_URL or a persistent disk mount (%s). "
            "Render's temporary filesystem resets on redeploy/restart; configure DATABASE_URL "
            "(PostgreSQL) or mount a Render Persistent Disk under /var/data.",
            db_target,
        )
    else:
        backend_info = get_database_backend_info()
        logger.info(
            "Initializing backend database (%s: %s)",
            backend_info["backend"],
            redact_database_url(str(db_target)),
        )

    init_db(db_target)
    return db_target
