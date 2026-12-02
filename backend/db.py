"""Backend database configuration and persistence helpers for SystemPulse.

Reuses the core SQLite schema in `database.py` while enforcing safe persistent
storage paths for cloud deployments such as Render.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from config import get_db_path
from database import init_db

logger = logging.getLogger("systempulse.backend.db")


def resolve_backend_db_path() -> Path:
    """Resolve the database path for the FastAPI backend.

    Supports:
      - `SYSTEMPULSE_DB_PATH` (recommended on Render Persistent Disk, e.g. `/var/data/systempulse.db`)
      - `RENDER_DISK_PATH` (if mounted without explicit SYSTEMPULSE_DB_PATH)
      - Local `data/systempulse.db` fallback for local development
    """
    if not os.environ.get("SYSTEMPULSE_DB_PATH") and os.environ.get("RENDER_DISK_PATH"):
        disk_dir = Path(os.environ["RENDER_DISK_PATH"])
        return disk_dir / "systempulse.db"
    return get_db_path()


def is_ephemeral_render_filesystem(db_path: Path) -> bool:
    """Detect if running on Render without a persistent disk mount."""
    on_render = bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"))
    if not on_render:
        return False
    # Render persistent disks are typically mounted under /var/data or RENDER_DISK_PATH
    disk_mount = os.environ.get("RENDER_DISK_PATH", "/var/data")
    try:
        return not str(db_path.resolve()).startswith(str(Path(disk_mount).resolve()))
    except OSError:
        return True


def initialize_backend_database() -> Path:
    """Initialize backend tables and warn if Render ephemeral storage is detected."""
    db_path = resolve_backend_db_path()
    if is_ephemeral_render_filesystem(db_path):
        logger.warning(
            "Running on Render without a persistent disk mount (%s). "
            "Render's temporary filesystem resets on redeploy/restart; configure "
            "SYSTEMPULSE_DB_PATH on a Render Persistent Disk (e.g. /var/data/systempulse.db) "
            "or attach an external persistent database.",
            db_path,
        )
    init_db(db_path)
    return db_path
