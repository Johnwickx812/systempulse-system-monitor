"""Automatic device and OS environment detection for SystemPulse.

Detects information about the host computer running the Python monitoring
application (not the remote browser client when accessed over a network).
"""

from __future__ import annotations

import ctypes
import getpass
import json
import os
import platform
import socket
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil


DEPLOYMENT_LIMITATION_NOTE = (
    "SystemPulse detects hardware, OS, and privilege details of the machine "
    "running the Python monitoring server (for example, an AWS EC2 instance if "
    "deployed in the cloud) — not the remote browser user's personal laptop."
)


def format_bytes(num_bytes: int | float | None) -> str:
    """Convert raw bytes into a human-readable binary unit string."""
    if num_bytes is None or num_bytes < 0:
        return "Not available"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if value < 1024.0 or unit == "PB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.2f} PB"


def format_uptime(uptime_seconds: int | float | None) -> str:
    """Format an uptime duration in days, hours, and minutes."""
    if uptime_seconds is None or uptime_seconds < 0:
        return "Not available"
    total_minutes = int(uptime_seconds) // 60
    days, rem_minutes = divmod(total_minutes, 24 * 60)
    hours, minutes = divmod(rem_minutes, 60)
    return f"{days}d {hours}h {minutes}m"


def _read_first_line(path: Path) -> str | None:
    """Safely read a single-line sysfs/procfs value, returning None if inaccessible."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
        if not text or text.lower() in {"to be filled by o.e.m.", "default string", "none", "unknown"}:
            return None
        return text
    except OSError:
        return None


def _get_linux_distro_pretty_name() -> str | None:
    """Parse PRETTY_NAME from /etc/os-release on Linux systems."""
    os_release = Path("/etc/os-release")
    if not os_release.is_file():
        return None
    try:
        for line in os_release.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        return None
    return None


def _get_linux_cpu_model() -> str | None:
    """Read the processor model name from /proc/cpuinfo if available."""
    cpuinfo = Path("/proc/cpuinfo")
    if not cpuinfo.is_file():
        return None
    try:
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name") and ":" in line:
                value = line.split(":", 1)[1].strip()
                if value:
                    return value
    except OSError:
        return None
    return None


def _get_linux_hardware_vendor_model() -> tuple[str, str]:
    """Read manufacturer and model from /sys/class/dmi/id/ on Linux."""
    dmi_dir = Path("/sys/class/dmi/id")
    manufacturer = (
        _read_first_line(dmi_dir / "sys_vendor")
        or _read_first_line(dmi_dir / "board_vendor")
        or _read_first_line(dmi_dir / "chassis_vendor")
    )
    model = (
        _read_first_line(dmi_dir / "product_name")
        or _read_first_line(dmi_dir / "board_name")
    )
    return manufacturer or "Not available", model or "Not available"


def _get_windows_hardware_vendor_model() -> tuple[str, str]:
    """Query manufacturer and model safely via PowerShell CIM on Windows."""
    ps_command = (
        "Get-CimInstance -ClassName Win32_ComputerSystem | "
        "Select-Object Manufacturer,Model | ConvertTo-Json -Compress"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_command],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if result.returncode != 0 or not result.stdout.strip():
            return "Not available", "Not available"
        data = json.loads(result.stdout.strip())
        if isinstance(data, list) and data:
            data = data[0]
        if isinstance(data, dict):
            manufacturer = str(data.get("Manufacturer") or "").strip() or "Not available"
            model = str(data.get("Model") or "").strip() or "Not available"
            return manufacturer, model
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return "Not available", "Not available"


def detect_hardware_vendor_model() -> tuple[str, str]:
    """Detect computer manufacturer and model for the current OS."""
    system = platform.system().lower()
    if system == "linux":
        return _get_linux_hardware_vendor_model()
    if system == "windows":
        return _get_windows_hardware_vendor_model()
    return "Not available", "Not available"


def is_process_admin() -> bool:
    """Return True if the current Python process has root/administrator privileges."""
    system = platform.system().lower()
    if system == "windows":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def detect_os_username() -> str:
    """Safely detect the current operating system username running the process."""
    try:
        user = getpass.getuser()
        return user if user else "Not available"
    except Exception:
        return os.environ.get("USER") or os.environ.get("USERNAME") or "Not available"


def collect_device_info() -> dict[str, Any]:
    """Collect comprehensive, safe system and hardware information for the host."""
    system_name = platform.system() or "Not available"
    machine = platform.machine() or ""
    arch_bits = platform.architecture()[0] or "Not available"
    architecture = f"{arch_bits} ({machine})" if machine else arch_bits

    os_version = platform.version() or platform.release() or "Not available"
    if system_name.lower() == "linux":
        distro = _get_linux_distro_pretty_name()
        if distro:
            os_version = f"{distro} (Kernel {platform.release()})"
    elif system_name.lower() == "windows":
        os_version = f"Windows {platform.release()} (Build {platform.version()})"

    manufacturer, model = detect_hardware_vendor_model()

    processor = platform.processor().strip()
    if system_name.lower() == "linux":
        linux_cpu = _get_linux_cpu_model()
        if linux_cpu:
            processor = linux_cpu
    if not processor:
        processor = machine or "Not available"

    logical_cores = psutil.cpu_count(logical=True)
    physical_cores = psutil.cpu_count(logical=False)
    total_ram_bytes = int(psutil.virtual_memory().total)

    boot_ts = psutil.boot_time()
    boot_dt_utc = datetime.fromtimestamp(boot_ts, tz=timezone.utc)
    uptime_seconds = max(0, int(datetime.now(timezone.utc).timestamp() - boot_ts))

    try:
        hostname = socket.gethostname() or platform.node() or "Not available"
    except OSError:
        hostname = platform.node() or "Not available"

    return {
        "hostname": hostname,
        "manufacturer": manufacturer,
        "model": model,
        "os_name": system_name,
        "os_version": os_version,
        "architecture": architecture,
        "os_username": detect_os_username(),
        "is_admin": is_process_admin(),
        "processor": processor,
        "cpu_cores": logical_cores,
        "physical_cores": physical_cores,
        "total_ram_bytes": total_ram_bytes,
        "total_ram_formatted": format_bytes(total_ram_bytes),
        "boot_time_utc": boot_dt_utc.isoformat(),
        "boot_time_local": boot_dt_utc.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
        "uptime_seconds": uptime_seconds,
        "uptime_formatted": format_uptime(uptime_seconds),
    }
