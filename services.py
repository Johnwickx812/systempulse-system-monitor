"""Cross-platform read-only service status and system log inspection.

Never executes arbitrary user-supplied commands and never modifies service state.
"""

from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
from typing import Any

import psutil

SERVICE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")

# Common unit name aliases across Ubuntu/Debian/RHEL/Kali distributions
LINUX_SERVICE_ALIASES: dict[str, list[str]] = {
    "ssh": ["ssh", "sshd"],
    "sshd": ["sshd", "ssh"],
    "cron": ["cron", "crond"],
    "crond": ["crond", "cron"],
    "mysql": ["mysql", "mysqld", "mariadb"],
    "mariadb": ["mariadb", "mysql"],
    "nginx": ["nginx"],
}


def validate_service_name(name: str) -> bool:
    """Ensure service names contain only safe, expected unit characters."""
    return bool(SERVICE_NAME_PATTERN.match(name.strip()))


def _check_linux_systemd_unit(unit_name: str) -> dict[str, str]:
    """Query a single systemd unit using read-only `systemctl show`."""
    try:
        result = subprocess.run(
            [
                "systemctl",
                "show",
                unit_name,
                "--property=LoadState,ActiveState,SubState,Description",
                "--no-pager",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except FileNotFoundError:
        return {
            "load_state": "unavailable",
            "active_state": "unavailable",
            "sub_state": "unavailable",
            "description": "systemctl not available on this host",
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "load_state": "unavailable",
            "active_state": "unavailable",
            "sub_state": "unavailable",
            "description": f"Error querying systemctl: {exc}",
        }

    props: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()

    return {
        "load_state": props.get("LoadState", "unknown"),
        "active_state": props.get("ActiveState", "unknown"),
        "sub_state": props.get("SubState", "unknown"),
        "description": props.get("Description", unit_name),
    }


def _check_linux_service(service_name: str) -> dict[str, Any]:
    """Check service status on Linux without falsely marking missing services as stopped."""
    if not shutil.which("systemctl"):
        return {
            "name": service_name,
            "unit_checked": service_name,
            "status": "Unavailable",
            "details": "systemd (systemctl) is not available in this Linux environment.",
            "installed": False,
        }

    candidates = LINUX_SERVICE_ALIASES.get(service_name.lower(), [service_name])
    last_info: dict[str, str] | None = None

    for candidate in candidates:
        info = _check_linux_systemd_unit(candidate)
        last_info = info
        load_state = info["load_state"]
        active_state = info["active_state"]
        sub_state = info["sub_state"]

        if load_state == "unavailable":
            return {
                "name": service_name,
                "unit_checked": candidate,
                "status": "Unavailable",
                "details": info["description"],
                "installed": False,
            }

        if load_state == "not-found":
            continue

        if load_state == "masked":
            return {
                "name": service_name,
                "unit_checked": candidate,
                "status": "Stopped",
                "details": f"{info['description']} (unit is masked)",
                "installed": True,
            }

        if active_state == "active":
            return {
                "name": service_name,
                "unit_checked": candidate,
                "status": "Running",
                "details": f"{info['description']} ({active_state}/{sub_state})",
                "installed": True,
            }

        return {
            "name": service_name,
            "unit_checked": candidate,
            "status": "Stopped",
            "details": f"{info['description']} ({active_state}/{sub_state})",
            "installed": True,
        }

    return {
        "name": service_name,
        "unit_checked": candidates[0],
        "status": "Not Installed",
        "details": (last_info or {}).get("description") or "Service unit not found on this host.",
        "installed": False,
    }


def _check_windows_service(service_name: str) -> dict[str, Any]:
    """Check service status on Windows using psutil's read-only win_service_get."""
    if not hasattr(psutil, "win_service_get"):
        return {
            "name": service_name,
            "unit_checked": service_name,
            "status": "Unavailable",
            "details": "Windows service API is unavailable.",
            "installed": False,
        }

    try:
        svc = psutil.win_service_get(service_name)
        info = svc.as_dict()
        raw_status = str(info.get("status", "")).lower()
        display_name = info.get("display_name") or service_name
        start_type = info.get("start_type") or "unknown"

        if raw_status == "running":
            status = "Running"
        elif raw_status in {"stopped", "paused", "stop_pending", "start_pending"}:
            status = "Stopped"
        else:
            status = raw_status.title() if raw_status else "Unavailable"

        return {
            "name": service_name,
            "unit_checked": service_name,
            "status": status,
            "details": f"{display_name} (Start: {start_type}, State: {raw_status})",
            "installed": True,
        }
    except psutil.NoSuchProcess:
        return {
            "name": service_name,
            "unit_checked": service_name,
            "status": "Not Installed",
            "details": "Windows service is not installed on this host.",
            "installed": False,
        }
    except (psutil.AccessDenied, OSError) as exc:
        return {
            "name": service_name,
            "unit_checked": service_name,
            "status": "Unavailable",
            "details": f"Permission denied or error reading service: {exc}",
            "installed": False,
        }


def check_services(service_names: list[str]) -> list[dict[str, Any]]:
    """Check status of configured services on the current operating system."""
    system = platform.system().lower()
    results: list[dict[str, Any]] = []

    for raw_name in service_names:
        name = raw_name.strip()
        if not name:
            continue
        if not validate_service_name(name):
            results.append(
                {
                    "name": name,
                    "unit_checked": name,
                    "status": "Unavailable",
                    "details": "Skipped: invalid characters in service name.",
                    "installed": False,
                }
            )
            continue

        if system == "linux":
            results.append(_check_linux_service(name))
        elif system == "windows":
            results.append(_check_windows_service(name))
        else:
            results.append(
                {
                    "name": name,
                    "unit_checked": name,
                    "status": "Unavailable",
                    "details": f"Service monitoring is not implemented for {platform.system()}.",
                    "installed": False,
                }
            )

    return results


def fetch_system_logs(limit: int = 50, severity_filter: str = "all") -> dict[str, Any]:
    """Safely read recent system logs on Linux (journalctl) or Windows (Event Log).

    Returns a dictionary containing:
        - supported (bool)
        - source (str)
        - entries (list[str])
        - error (str | None)
    """
    safe_limit = max(10, min(int(limit), 200))
    system = platform.system().lower()

    if system == "linux":
        if not shutil.which("journalctl"):
            return {
                "supported": False,
                "source": "journalctl",
                "entries": [],
                "error": "journalctl is not available on this Linux host.",
            }

        cmd = ["journalctl", "-n", str(safe_limit), "--no-pager", "-o", "short-iso"]
        if severity_filter == "warnings_and_errors":
            cmd.extend(["-p", "warning..emerg"])
        elif severity_filter == "errors_only":
            cmd.extend(["-p", "err..emerg"])

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return {
                "supported": True,
                "source": "journalctl",
                "entries": [],
                "error": f"Failed to read journalctl logs: {exc}",
            }

        if result.returncode != 0:
            err_msg = result.stderr.strip() or f"journalctl exited with status {result.returncode}."
            return {
                "supported": True,
                "source": "journalctl",
                "entries": [],
                "error": (
                    f"Unable to read system logs ({err_msg}). "
                    "On Linux, reading system-wide logs may require membership in the "
                    "'systemd-journal' or 'adm' group."
                ),
            }

        lines = [line for line in result.stdout.splitlines() if line.strip()]
        if not lines or (len(lines) == 1 and lines[0].startswith("-- No entries --")):
            return {
                "supported": True,
                "source": "journalctl",
                "entries": [],
                "error": None,
            }

        return {
            "supported": True,
            "source": "journalctl (read-only)",
            "entries": list(reversed(lines)),
            "error": None,
        }

    if system == "windows":
        log_name = "System"
        level_clause = ""
        if severity_filter == "warnings_and_errors":
            level_clause = " -FilterXPath '*[System[(Level=1 or Level=2 or Level=3)]]'"
        elif severity_filter == "errors_only":
            level_clause = " -FilterXPath '*[System[(Level=1 or Level=2)]]'"

        ps_cmd = (
            f"Get-WinEvent -LogName {log_name}{level_clause} -MaxEvents {safe_limit} | "
            "Select-Object @{Name='TimeCreated';Expression={$_.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss')}},"
            "LevelDisplayName,ProviderName,Id,Message | "
            "ConvertTo-Json -Compress"
        )
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if result.returncode != 0:
                err_msg = result.stderr.strip() or "Unable to query Windows Event Log."
                return {
                    "supported": True,
                    "source": "Windows Event Log (System)",
                    "entries": [],
                    "error": err_msg,
                }
            raw = result.stdout.strip()
            if not raw:
                return {
                    "supported": True,
                    "source": "Windows Event Log (System)",
                    "entries": [],
                    "error": None,
                }
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [data]
            entries = []
            for ev in data:
                ts = str(ev.get("TimeCreated") or "")
                lvl = str(ev.get("LevelDisplayName") or "Info")
                src = str(ev.get("ProviderName") or "System")
                eid = ev.get("Id", "")
                msg = str(ev.get("Message") or "").replace("\r", " ").replace("\n", " ")[:220]
                entries.append(f"[{ts}] [{lvl}] {src} (ID {eid}): {msg}")
            return {
                "supported": True,
                "source": "Windows Event Log (System, read-only)",
                "entries": entries,
                "error": None,
            }
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            return {
                "supported": True,
                "source": "Windows Event Log (System)",
                "entries": [],
                "error": f"Unable to read Windows Event Log: {exc}",
            }

    return {
        "supported": False,
        "source": platform.system(),
        "entries": [],
        "error": f"System log viewing is only supported on Linux (journalctl) and Windows (Event Log).",
    }
