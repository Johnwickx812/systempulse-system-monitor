"""Configuration settings and constants for SystemPulse.

This module centralizes file paths, default alert thresholds, refresh rates,
retention policies, and platform-specific default service lists.
"""

from __future__ import annotations

import os
from pathlib import Path

# Base directory of the SystemPulse project
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"


def _load_env_file(env_path: Path) -> None:
    """Load simple KEY=VALUE pairs from a .env file if present.

    Existing environment variables are preserved and never overwritten.
    """
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        # Non-fatal: fall back to built-in defaults if .env cannot be read
        pass


_load_env_file(BASE_DIR / ".env")

APP_NAME = "SystemPulse"
APP_SUBTITLE = "Cross-Platform System Health Monitoring Dashboard"

def get_db_path() -> Path:
    """Resolve the SQLite database path dynamically from environment or default."""
    env_db_path = os.environ.get("SYSTEMPULSE_DB_PATH", "data/systempulse.db")
    path = Path(env_db_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


# Default DB path resolved at import time (use get_db_path() for dynamic overrides)
DB_PATH = get_db_path()

# Status constants used across monitoring, services, and alerts
STATUS_NORMAL = "NORMAL"
STATUS_WARNING = "WARNING"
STATUS_CRITICAL = "CRITICAL"
STATUS_UNAVAILABLE = "UNAVAILABLE"

# Default warning and critical percentage thresholds
DEFAULT_THRESHOLDS = {
    "cpu_warning": 80.0,
    "cpu_critical": 95.0,
    "ram_warning": 80.0,
    "ram_critical": 95.0,
    "disk_warning": 80.0,
    "disk_critical": 95.0,
}


def _get_int_env(name: str, default: int, minimum: int = 1) -> int:
    """Safely parse an integer environment variable with a lower bound."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        parsed = int(raw)
        return max(parsed, minimum)
    except ValueError:
        return default


DEFAULT_REFRESH_INTERVAL_SEC = _get_int_env("SYSTEMPULSE_SAMPLE_INTERVAL", 15, minimum=5)
MIN_REFRESH_INTERVAL_SEC = 5
MAX_REFRESH_INTERVAL_SEC = 300

DEFAULT_RETENTION_DAYS = _get_int_env("SYSTEMPULSE_RETENTION_DAYS", 30, minimum=1)

# Default services monitored per OS family
_default_linux_svcs = os.environ.get("SYSTEMPULSE_LINUX_SERVICES", "ssh,cron,nginx,mysql")
DEFAULT_LINUX_SERVICES = [s.strip() for s in _default_linux_svcs.split(",") if s.strip()]

_default_windows_svcs = os.environ.get(
    "SYSTEMPULSE_WINDOWS_SERVICES", "W32Time,Dnscache,Spooler,WinDefend"
)
DEFAULT_WINDOWS_SERVICES = [s.strip() for s in _default_windows_svcs.split(",") if s.strip()]

# Password hashing parameters (Python standard library hashlib.pbkdf2_hmac)
PBKDF2_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 200_000
SALT_BYTES = 16
MIN_PASSWORD_LENGTH = 8

# Navigation pages shown in the sidebar after authentication
NAV_PAGES = [
    "Dashboard",
    "System Information",
    "Resource Monitoring",
    "Processes",
    "Services",
    "System Logs",
    "Alert History",
    "Settings",
]
