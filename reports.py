"""CSV report generation for SystemPulse historical metrics and alerts.

Exports only actual data stored in SQLite for the authenticated user.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pandas as pd

from database import format_utc_to_local


def generate_report_filename(prefix: str, hostname: str) -> str:
    """Create a clean, timestamped CSV filename."""
    safe_host = "".join(c if c.isalnum() or c in "-_" else "_" for c in (hostname or "host"))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"systempulse_{prefix}_{safe_host}_{ts}.csv"


def export_cpu_csv(metrics: list[dict[str, Any]]) -> bytes:
    """Build CSV bytes for historical CPU metrics."""
    rows = [
        {
            "recorded_at_utc": m["recorded_at"],
            "recorded_at_local": format_utc_to_local(m["recorded_at"]),
            "cpu_percent": m["cpu_percent"],
            "overall_status": m["overall_status"],
        }
        for m in metrics
    ]
    df = pd.DataFrame(rows, columns=["recorded_at_utc", "recorded_at_local", "cpu_percent", "overall_status"])
    return df.to_csv(index=False).encode("utf-8")


def export_ram_csv(metrics: list[dict[str, Any]]) -> bytes:
    """Build CSV bytes for historical RAM metrics."""
    rows = [
        {
            "recorded_at_utc": m["recorded_at"],
            "recorded_at_local": format_utc_to_local(m["recorded_at"]),
            "ram_percent": m["ram_percent"],
            "ram_used_bytes": m["ram_used_bytes"],
            "ram_total_bytes": m["ram_total_bytes"],
            "overall_status": m["overall_status"],
        }
        for m in metrics
    ]
    df = pd.DataFrame(
        rows,
        columns=[
            "recorded_at_utc",
            "recorded_at_local",
            "ram_percent",
            "ram_used_bytes",
            "ram_total_bytes",
            "overall_status",
        ],
    )
    return df.to_csv(index=False).encode("utf-8")


def export_disk_csv(metrics: list[dict[str, Any]]) -> bytes:
    """Build CSV bytes for historical disk metrics (including per-partition rows if present)."""
    rows: list[dict[str, Any]] = []
    for m in metrics:
        local_ts = format_utc_to_local(m["recorded_at"])
        details_raw = m.get("disk_details_json")
        partitions = []
        if details_raw:
            try:
                partitions = json.loads(details_raw)
            except (json.JSONDecodeError, TypeError):
                partitions = []

        if partitions:
            for p in partitions:
                rows.append(
                    {
                        "recorded_at_utc": m["recorded_at"],
                        "recorded_at_local": local_ts,
                        "mountpoint": p.get("mountpoint", ""),
                        "device": p.get("device", ""),
                        "fstype": p.get("fstype", ""),
                        "disk_percent": p.get("percent", m["disk_percent"]),
                        "used_bytes": p.get("used_bytes", ""),
                        "free_bytes": p.get("free_bytes", ""),
                        "total_bytes": p.get("total_bytes", ""),
                        "partition_status": p.get("status", m["overall_status"]),
                    }
                )
        else:
            rows.append(
                {
                    "recorded_at_utc": m["recorded_at"],
                    "recorded_at_local": local_ts,
                    "mountpoint": "overall",
                    "device": "",
                    "fstype": "",
                    "disk_percent": m["disk_percent"],
                    "used_bytes": "",
                    "free_bytes": "",
                    "total_bytes": "",
                    "partition_status": m["overall_status"],
                }
            )

    df = pd.DataFrame(
        rows,
        columns=[
            "recorded_at_utc",
            "recorded_at_local",
            "mountpoint",
            "device",
            "fstype",
            "disk_percent",
            "used_bytes",
            "free_bytes",
            "total_bytes",
            "partition_status",
        ],
    )
    return df.to_csv(index=False).encode("utf-8")


def export_network_csv(metrics: list[dict[str, Any]]) -> bytes:
    """Build CSV bytes for historical network counters and speeds."""
    rows = [
        {
            "recorded_at_utc": m["recorded_at"],
            "recorded_at_local": format_utc_to_local(m["recorded_at"]),
            "net_bytes_sent": m["net_bytes_sent"],
            "net_bytes_recv": m["net_bytes_recv"],
            "net_upload_bps": m["net_upload_bps"],
            "net_download_bps": m["net_download_bps"],
        }
        for m in metrics
    ]
    df = pd.DataFrame(
        rows,
        columns=[
            "recorded_at_utc",
            "recorded_at_local",
            "net_bytes_sent",
            "net_bytes_recv",
            "net_upload_bps",
            "net_download_bps",
        ],
    )
    return df.to_csv(index=False).encode("utf-8")


def export_alerts_csv(alerts: list[dict[str, Any]]) -> bytes:
    """Build CSV bytes for stored alert history."""
    rows = [
        {
            "created_at_utc": a["created_at"],
            "created_at_local": format_utc_to_local(a["created_at"]),
            "alert_type": a["alert_type"],
            "metric_or_service": a["metric_or_service"],
            "actual_value": a["actual_value"],
            "threshold_value": a["threshold_value"],
            "severity": a["severity"],
            "message": a["message"],
        }
        for a in alerts
    ]
    df = pd.DataFrame(
        rows,
        columns=[
            "created_at_utc",
            "created_at_local",
            "alert_type",
            "metric_or_service",
            "actual_value",
            "threshold_value",
            "severity",
            "message",
        ],
    )
    return df.to_csv(index=False).encode("utf-8")
