"""Configuration settings and constants for SystemPulse.

This module centralizes file paths, default alert thresholds, refresh rates,
retention policies, monitoring target labels, and platform-specific defaults.
"""

from __future__ import annotations

import os
import platform
import tempfile
import urllib.parse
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

# Monitoring target labels
TARGET_LOCAL = "Local Machine"
TARGET_CLOUD = "Cloud Host"
TARGET_REMOTE = "Connected Remote Device"

# Remote agent online freshness window in seconds
REMOTE_AGENT_ONLINE_WINDOW_SEC = 120


def get_backend_url() -> str | None:
    """Return configured FastAPI backend base URL from env or Streamlit secrets, if any."""
    env_url = os.environ.get("SYSTEMPULSE_BACKEND_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    try:
        import streamlit as st

        secret_url = str(st.secrets.get("SYSTEMPULSE_BACKEND_URL", "")).strip()
        if secret_url:
            return secret_url.rstrip("/")
    except Exception:
        # Streamlit secrets may not exist in CLI/agent/test contexts
        pass
    return None


def _is_dir_writable(directory: Path) -> bool:
    """Return True if a directory exists (or can be created) and accepts writes."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".write_test.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def get_db_path() -> Path:
    """Resolve the SQLite database path across local, EC2, and cloud environments.

    Priority:
      1. SYSTEMPULSE_DB_PATH environment variable
      2. RENDER_DISK_PATH/systempulse.db (if Render persistent disk is mounted)
      3. Default local data/systempulse.db (if writable)
      4. OS temp directory fallback when deployed on read-only app mounts
    """
    env_db_path = os.environ.get("SYSTEMPULSE_DB_PATH")
    if env_db_path:
        path = Path(env_db_path)
        return path if path.is_absolute() else (BASE_DIR / path)

    render_disk = os.environ.get("RENDER_DISK_PATH")
    if render_disk:
        return Path(render_disk) / "systempulse.db"

    default_path = BASE_DIR / "data" / "systempulse.db"
    if _is_dir_writable(default_path.parent):
        return default_path

    return Path(tempfile.gettempdir()) / "systempulse" / "systempulse.db"


def get_configured_database_url() -> str | None:
    """Read DATABASE_URL from environment variables or Streamlit secrets without falling back to SQLite."""
    env_url = os.environ.get("DATABASE_URL", "").strip()
    if env_url:
        return env_url
    try:
        import streamlit as st

        secret_url = str(st.secrets.get("DATABASE_URL", "")).strip()
        if secret_url:
            return secret_url
    except Exception:
        pass
    return None


def normalize_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL and SQLite URLs for SQLAlchemy + psycopg v3."""
    url = raw_url.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def get_database_url(db_path: Path | str | None = None) -> str:
    """Return the active SQLAlchemy database URL.

    - If an explicit `db_path` (or URL) is passed, use it directly.
    - Otherwise, if `DATABASE_URL` is configured, use it (never silently fallback to SQLite).
    - Otherwise, use the resolved local SQLite path.
    """
    if db_path is not None:
        raw = str(db_path)
        if "://" in raw:
            return normalize_database_url(raw)
        resolved = Path(raw).resolve()
        return f"sqlite:///{resolved.as_posix()}"

    configured_url = get_configured_database_url()
    if configured_url:
        return normalize_database_url(configured_url)

    sqlite_path = get_db_path().resolve()
    return f"sqlite:///{sqlite_path.as_posix()}"


def redact_database_url(url: str) -> str:
    """Mask passwords in database URLs before logging or displaying."""
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.password:
            user = parsed.username or ""
            host = parsed.hostname or ""
            port = f":{parsed.port}" if parsed.port else ""
            netloc = f"{user}:***@{host}{port}"
            return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    except ValueError:
        pass
    return url


def get_database_backend_info() -> dict[str, object]:
    """Return non-sensitive metadata describing the active database configuration."""
    url = get_database_url()
    is_postgres = url.startswith("postgresql")
    return {
        "backend": "postgresql" if is_postgres else "sqlite",
        "target": redact_database_url(url),
        "is_postgresql": is_postgres,
    }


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


def default_services_for_os() -> list[str]:
    """Return the default service list matching the current operating system."""
    if platform.system().lower() == "windows":
        return list(DEFAULT_WINDOWS_SERVICES)
    return list(DEFAULT_LINUX_SERVICES)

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
