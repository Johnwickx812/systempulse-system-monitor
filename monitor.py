"""Real-time system resource and process monitoring using psutil.

Collects CPU, RAM, swap, disk partitions, network counters/speeds, uptime,
and top CPU/RAM processes safely across Linux, Windows, and cloud containers
without exposing sensitive command-line arguments.
"""

from __future__ import annotations

import os
import platform
import time
from datetime import datetime, timezone
from typing import Any

import psutil

from config import STATUS_CRITICAL, STATUS_NORMAL, STATUS_UNAVAILABLE, STATUS_WARNING
from device_info import format_bytes, format_uptime

# Pseudo or read-only loop filesystems to skip when listing relevant disk partitions
IGNORED_FS_TYPES = {
    "squashfs",
    "tmpfs",
    "devtmpfs",
    "devfs",
    "proc",
    "sysfs",
    "cgroup",
    "cgroup2",
    "overlay",
    "autofs",
    "fuse.portal",
    "fuse.gvfsd-fuse",
}


def evaluate_threshold_status(
    value: float | None,
    warning_threshold: float,
    critical_threshold: float,
) -> str:
    """Evaluate a percentage metric against warning and critical thresholds."""
    if value is None:
        return STATUS_UNAVAILABLE
    if value >= critical_threshold:
        return STATUS_CRITICAL
    if value >= warning_threshold:
        return STATUS_WARNING
    return STATUS_NORMAL


def collect_cpu_temperature() -> tuple[float | None, str | None]:
    """Read Linux CPU package temperature in Celsius if exposed by psutil sensors."""
    if not hasattr(psutil, "sensors_temperatures"):
        return None, None
    try:
        temps = psutil.sensors_temperatures(fahrenheit=False) or {}
    except (NotImplementedError, OSError, RuntimeError, AttributeError):
        return None, None

    if not isinstance(temps, dict):
        return None, None

    preferred_chips = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "soc_thermal", "acpitz")
    for chip in preferred_chips:
        entries = temps.get(chip) or []
        valid = [e for e in entries if getattr(e, "current", None) is not None and -40.0 < float(e.current) < 150.0]
        if valid:
            # Prefer Package / Tctl reading if labeled, otherwise first valid sensor
            labeled = [e for e in valid if any(k in (e.label or "").lower() for k in ("package", "tctl", "tdie", "cpu"))]
            chosen = labeled[0] if labeled else valid[0]
            label = f"{chip}:{chosen.label}" if getattr(chosen, "label", "") else chip
            return round(float(chosen.current), 1), label
    return None, None


def collect_cpu_metrics(warning_threshold: float = 80.0, critical_threshold: float = 95.0) -> dict[str, Any]:
    """Collect synchronized CPU utilization, per-core usage, frequency, temp, and load average."""
    usage_percent: float | None = None
    per_core: list[float] = []
    try:
        per_core_raw = psutil.cpu_percent(interval=0.2, percpu=True)
        per_core = [round(float(x), 1) for x in per_core_raw]
        if per_core:
            usage_percent = round(sum(per_core) / len(per_core), 1)
        else:
            usage_percent = round(float(psutil.cpu_percent(interval=0.2)), 1)
    except (OSError, RuntimeError):
        usage_percent = None
        per_core = []

    try:
        logical_cores = psutil.cpu_count(logical=True) or 0
        physical_cores = psutil.cpu_count(logical=False) or 0
    except OSError:
        logical_cores = 0
        physical_cores = 0

    freq_mhz: float | None = None
    try:
        freq = psutil.cpu_freq()
        if freq and freq.current:
            freq_mhz = round(float(freq.current), 1)
    except (NotImplementedError, OSError, RuntimeError):
        freq_mhz = None

    load_avg: tuple[float, float, float] | None = None
    if hasattr(os, "getloadavg"):
        try:
            raw_load = os.getloadavg()
            load_avg = (round(raw_load[0], 2), round(raw_load[1], 2), round(raw_load[2], 2))
        except OSError:
            load_avg = None

    temp_c, temp_sensor = collect_cpu_temperature()

    return {
        "usage_percent": usage_percent,
        "per_core_percent": per_core,
        "logical_cores": logical_cores,
        "physical_cores": physical_cores,
        "freq_mhz": freq_mhz,
        "load_avg": load_avg,
        "temperature_c": temp_c,
        "temperature_sensor": temp_sensor,
        "status": evaluate_threshold_status(usage_percent, warning_threshold, critical_threshold),
    }


def collect_ram_metrics(warning_threshold: float = 80.0, critical_threshold: float = 95.0) -> dict[str, Any]:
    """Collect physical memory and swap usage metrics."""
    try:
        vm = psutil.virtual_memory()
        total_bytes = int(vm.total)
        available_bytes = int(vm.available)
        used_bytes = int(vm.used)
        percent: float | None = round(float(vm.percent), 1)
    except (OSError, RuntimeError):
        total_bytes = 0
        available_bytes = 0
        used_bytes = 0
        percent = None

    swap_total = 0
    swap_used = 0
    swap_percent: float | None = None
    swap_available = False
    try:
        swap = psutil.swap_memory()
        swap_total = int(swap.total)
        swap_used = int(swap.used)
        swap_percent = round(float(swap.percent), 1)
        swap_available = True
    except (OSError, RuntimeError):
        swap_available = False

    return {
        "total_bytes": total_bytes,
        "available_bytes": available_bytes,
        "used_bytes": used_bytes,
        "percent": percent,
        "total_formatted": format_bytes(total_bytes) if percent is not None else "Not available",
        "available_formatted": format_bytes(available_bytes) if percent is not None else "Not available",
        "used_formatted": format_bytes(used_bytes) if percent is not None else "Not available",
        "swap_total_bytes": swap_total,
        "swap_used_bytes": swap_used,
        "swap_percent": swap_percent,
        "swap_available": swap_available,
        "status": evaluate_threshold_status(percent, warning_threshold, critical_threshold),
    }


def _is_relevant_partition(part: Any) -> bool:
    """Filter out pseudo-filesystems, optical drives, and snap loop mounts."""
    fstype = (part.fstype or "").lower()
    opts = (getattr(part, "opts", "") or "").lower()
    if fstype in IGNORED_FS_TYPES:
        return False
    if "cdrom" in opts:
        return False
    if part.mountpoint.startswith("/snap/") or part.mountpoint.startswith("/run/"):
        return False
    if platform.system().lower() == "linux" and part.device.startswith("/dev/loop"):
        return False
    return True


def collect_disk_metrics(warning_threshold: float = 80.0, critical_threshold: float = 95.0) -> dict[str, Any]:
    """Collect capacity and usage for all accessible relevant disk partitions."""
    try:
        all_parts = psutil.disk_partitions(all=False)
    except (OSError, RuntimeError):
        all_parts = []

    relevant_parts = [p for p in all_parts if _is_relevant_partition(p)]
    if not relevant_parts:
        relevant_parts = all_parts

    partitions: list[dict[str, Any]] = []
    seen_mounts: set[str] = set()
    seen_st_devs: set[int] = set()

    for part in relevant_parts:
        if part.mountpoint in seen_mounts:
            continue
        seen_mounts.add(part.mountpoint)

        try:
            usage = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            continue

        # Deduplicate Linux bind mounts pointing to the same underlying filesystem device ID
        try:
            st_dev = os.stat(part.mountpoint).st_dev
        except OSError:
            st_dev = None
        if st_dev is not None:
            if st_dev in seen_st_devs:
                continue
            seen_st_devs.add(st_dev)

        if usage.total <= 0:
            continue

        pct = round(float(usage.percent), 1)
        partitions.append(
            {
                "device": part.device,
                "mountpoint": part.mountpoint,
                "fstype": part.fstype or "Unknown",
                "total_bytes": int(usage.total),
                "used_bytes": int(usage.used),
                "free_bytes": int(usage.free),
                "total_formatted": format_bytes(usage.total),
                "used_formatted": format_bytes(usage.used),
                "free_formatted": format_bytes(usage.free),
                "percent": pct,
                "status": evaluate_threshold_status(pct, warning_threshold, critical_threshold),
            }
        )

    if not partitions:
        return {
            "partitions": [],
            "max_percent": None,
            "total_bytes": 0,
            "used_bytes": 0,
            "free_bytes": 0,
            "status": STATUS_UNAVAILABLE,
        }

    max_percent = max(p["percent"] for p in partitions)
    total_bytes = sum(p["total_bytes"] for p in partitions)
    used_bytes = sum(p["used_bytes"] for p in partitions)
    free_bytes = sum(p["free_bytes"] for p in partitions)

    return {
        "partitions": partitions,
        "max_percent": round(max_percent, 1),
        "total_bytes": total_bytes,
        "used_bytes": used_bytes,
        "free_bytes": free_bytes,
        "status": evaluate_threshold_status(max_percent, warning_threshold, critical_threshold),
    }


def calculate_network_speeds(
    current_bytes_sent: int,
    current_bytes_recv: int,
    current_timestamp: float,
    previous_reading: dict[str, Any] | None,
) -> tuple[float, float, bool]:
    """Calculate upload and download speeds in bytes/sec from successive counter readings.

    Returns:
        (upload_bps, download_bps, speed_ready)
        On the first reading or when counters reset, returns (0.0, 0.0, False).
    """
    if not previous_reading:
        return 0.0, 0.0, False

    prev_ts = previous_reading.get("timestamp")
    prev_sent = previous_reading.get("bytes_sent")
    prev_recv = previous_reading.get("bytes_recv")
    if prev_ts is None or prev_sent is None or prev_recv is None:
        return 0.0, 0.0, False

    elapsed = float(current_timestamp) - float(prev_ts)
    if elapsed <= 0.0:
        return 0.0, 0.0, False

    delta_sent = int(current_bytes_sent) - int(prev_sent)
    delta_recv = int(current_bytes_recv) - int(prev_recv)

    # Guard against counter resets or overflows
    if delta_sent < 0 or delta_recv < 0:
        return 0.0, 0.0, False

    upload_bps = round(delta_sent / elapsed, 2)
    download_bps = round(delta_recv / elapsed, 2)
    return upload_bps, download_bps, True


VIRTUAL_IFACE_PREFIXES = (
    "lo",
    "docker",
    "veth",
    "br-",
    "virbr",
    "cni",
    "flannel",
    "kube-ipvs",
    "loopback",
)


def _is_virtual_or_loopback_interface(iface_name: str) -> bool:
    """Return True for loopback or virtual container-bridge NICs that double-count traffic."""
    low = iface_name.strip().lower()
    if low in {"lo", "lo0"}:
        return True
    return any(low.startswith(prefix) for prefix in VIRTUAL_IFACE_PREFIXES if prefix != "lo") or low.startswith(
        "loopback"
    )


def collect_network_metrics(previous_reading: dict[str, Any] | None = None) -> dict[str, Any]:
    """Collect physical/primary network totals, calculated speeds, and interface information."""
    now_ts = time.monotonic()
    counters = None
    try:
        counters = psutil.net_io_counters()
    except (OSError, RuntimeError):
        counters = None

    if counters is None:
        return {
            "available": False,
            "bytes_sent": 0,
            "bytes_recv": 0,
            "bytes_sent_formatted": "Not available",
            "bytes_recv_formatted": "Not available",
            "upload_bps": 0.0,
            "download_bps": 0.0,
            "upload_formatted": "Not available",
            "download_formatted": "Not available",
            "speed_ready": False,
            "reading_marker": None,
            "interfaces": [],
        }

    per_nic: dict[str, Any] = {}
    try:
        per_nic = psutil.net_io_counters(pernic=True) or {}
    except (OSError, RuntimeError):
        per_nic = {}

    primary_nics = [io for name, io in per_nic.items() if not _is_virtual_or_loopback_interface(name)]
    if primary_nics:
        bytes_sent = sum(int(io.bytes_sent) for io in primary_nics)
        bytes_recv = sum(int(io.bytes_recv) for io in primary_nics)
    else:
        bytes_sent = int(counters.bytes_sent)
        bytes_recv = int(counters.bytes_recv)

    upload_bps, download_bps, speed_ready = calculate_network_speeds(
        current_bytes_sent=bytes_sent,
        current_bytes_recv=bytes_recv,
        current_timestamp=now_ts,
        previous_reading=previous_reading,
    )

    interfaces: list[dict[str, Any]] = []
    try:
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()

        for iface_name, iface_addrs in addrs.items():
            ipv4_list = []
            ipv6_list = []
            for addr in iface_addrs:
                family_name = getattr(addr.family, "name", str(addr.family))
                if "AF_INET6" in family_name:
                    ipv6_list.append(addr.address.split("%")[0])
                elif "AF_INET" in family_name:
                    ipv4_list.append(addr.address)

            iface_stat = stats.get(iface_name)
            nic_io = per_nic.get(iface_name)
            interfaces.append(
                {
                    "name": iface_name,
                    "role": "Loopback/Virtual" if _is_virtual_or_loopback_interface(iface_name) else "Primary",
                    "is_up": bool(iface_stat.isup) if iface_stat else False,
                    "speed_mbps": int(iface_stat.speed) if iface_stat and iface_stat.speed else 0,
                    "ipv4": ", ".join(ipv4_list) if ipv4_list else "—",
                    "ipv6": ", ".join(ipv6_list[:1]) if ipv6_list else "—",
                    "bytes_sent": format_bytes(nic_io.bytes_sent) if nic_io else "0 B",
                    "bytes_recv": format_bytes(nic_io.bytes_recv) if nic_io else "0 B",
                }
            )
    except (OSError, RuntimeError):
        interfaces = []

    return {
        "available": True,
        "bytes_sent": bytes_sent,
        "bytes_recv": bytes_recv,
        "bytes_sent_formatted": format_bytes(bytes_sent),
        "bytes_recv_formatted": format_bytes(bytes_recv),
        "upload_bps": upload_bps,
        "download_bps": download_bps,
        "upload_formatted": f"{format_bytes(upload_bps)}/s" if speed_ready else "Calculating...",
        "download_formatted": f"{format_bytes(download_bps)}/s" if speed_ready else "Calculating...",
        "speed_ready": speed_ready,
        "reading_marker": {
            "bytes_sent": bytes_sent,
            "bytes_recv": bytes_recv,
            "timestamp": now_ts,
        },
        "interfaces": interfaces,
    }


def collect_uptime_metrics() -> dict[str, Any]:
    """Collect host boot time and uptime safely."""
    try:
        boot_ts = psutil.boot_time()
        boot_dt_utc = datetime.fromtimestamp(boot_ts, tz=timezone.utc)
        uptime_seconds = max(0, int(datetime.now(timezone.utc).timestamp() - boot_ts))
        return {
            "boot_time_utc": boot_dt_utc.isoformat(),
            "boot_time_local": boot_dt_utc.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
            "uptime_seconds": uptime_seconds,
            "uptime_formatted": format_uptime(uptime_seconds),
        }
    except (OSError, RuntimeError, OverflowError, ValueError):
        return {
            "boot_time_utc": None,
            "boot_time_local": "Not available",
            "uptime_seconds": None,
            "uptime_formatted": "Not available",
        }


def collect_top_processes(limit: int = 10) -> dict[str, Any]:
    """Collect top CPU and RAM consuming processes without exposing cmdline arguments."""
    attrs = ["pid", "name", "cpu_percent", "memory_percent", "memory_info", "status"]
    processes: list[dict[str, Any]] = []

    primed = []
    try:
        for proc in psutil.process_iter(attrs):
            try:
                info = proc.info
                primed.append((proc, info))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    except (OSError, RuntimeError):
        return {"total_count": 0, "top_cpu": [], "top_ram": [], "error": "Process listing restricted in this environment."}

    if primed and all((info.get("cpu_percent") or 0.0) == 0.0 for _, info in primed):
        time.sleep(0.15)
        refreshed = []
        for proc, _ in primed:
            try:
                mem_info = proc.memory_info()
                refreshed.append(
                    {
                        "pid": proc.pid,
                        "name": proc.name() or f"PID {proc.pid}",
                        "cpu_percent": round(float(proc.cpu_percent(interval=None)), 1),
                        "memory_percent": round(float(proc.memory_percent() or 0.0), 2),
                        "memory_rss_bytes": int(mem_info.rss) if mem_info else 0,
                        "memory_rss": format_bytes(mem_info.rss) if mem_info else "0 B",
                        "status": proc.status(),
                    }
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        processes = refreshed
    else:
        for _, info in primed:
            mem_info = info.get("memory_info")
            rss = int(mem_info.rss) if mem_info else 0
            processes.append(
                {
                    "pid": info.get("pid"),
                    "name": info.get("name") or f"PID {info.get('pid')}",
                    "cpu_percent": round(float(info.get("cpu_percent") or 0.0), 1),
                    "memory_percent": round(float(info.get("memory_percent") or 0.0), 2),
                    "memory_rss_bytes": rss,
                    "memory_rss": format_bytes(rss),
                    "status": info.get("status") or "unknown",
                }
            )

    top_cpu = sorted(processes, key=lambda p: p["cpu_percent"], reverse=True)[:limit]
    top_ram = sorted(processes, key=lambda p: p["memory_percent"], reverse=True)[:limit]

    return {
        "total_count": len(processes),
        "top_cpu": top_cpu,
        "top_ram": top_ram,
    }


def collect_system_snapshot(
    thresholds: dict[str, float],
    previous_net_reading: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Collect a complete point-in-time snapshot of CPU, RAM, Disk, Network, and Uptime."""
    cpu = collect_cpu_metrics(
        warning_threshold=float(thresholds.get("cpu_warning", 80.0)),
        critical_threshold=float(thresholds.get("cpu_critical", 95.0)),
    )
    ram = collect_ram_metrics(
        warning_threshold=float(thresholds.get("ram_warning", 80.0)),
        critical_threshold=float(thresholds.get("ram_critical", 95.0)),
    )
    disk = collect_disk_metrics(
        warning_threshold=float(thresholds.get("disk_warning", 80.0)),
        critical_threshold=float(thresholds.get("disk_critical", 95.0)),
    )
    network = collect_network_metrics(previous_reading=previous_net_reading)
    uptime = collect_uptime_metrics()

    return {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "cpu": cpu,
        "ram": ram,
        "disk": disk,
        "network": network,
        "uptime": uptime,
    }
