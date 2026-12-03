"""Comprehensive metric-accuracy, validation, persistence, and dashboard display tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

import monitor  # noqa: E402
from agent.remote_agent import build_agent_payload  # noqa: E402
from alerts import compute_overall_health  # noqa: E402
from auth import register_user  # noqa: E402
from backend.main import create_app  # noqa: E402
from database import (  # noqa: E402
    create_remote_agent,
    get_alert_history,
    get_metrics_history,
    get_monitoring_config,
    get_remote_agent_snapshot,
    init_db,
    update_monitoring_config,
)
from device_info import format_bytes  # noqa: E402
from ingestion_server import process_ingest_payload  # noqa: E402
from views import build_network_chart  # noqa: E402


def _make_valid_payload(
    *,
    cpu_pct: float = 18.5,
    ram_pct: float = 62.7,
    ram_used: int = 4_436_516_864,
    ram_total: int = 7_077_707_776,
    disk_pct: float = 87.5,
    disk_status: str = "WARNING",
    up_bps: float = 12_288.0,
    down_bps: float = 49_152.0,
    bytes_sent: int = 53_230_000,
    bytes_recv: int = 80_650_000,
    uptime_sec: int = 1888,
    temp_c: float | None = 64.5,
    services: list[dict] | None = None,
) -> dict:
    return {
        "device_info": {
            "hostname": "dipin-dev",
            "os_name": "Linux",
            "os_version": "Ubuntu 26.04.1 LTS",
            "architecture": "64bit",
            "manufacturer": "LENOVO",
            "model": "IdeaPad",
            "processor": "AMD Ryzen 5",
            "cpu_cores": 12,
            "physical_cores": 6,
            "total_ram_bytes": ram_total,
            "total_ram_formatted": format_bytes(ram_total),
            "os_username": "dipin-dev-d",
            "is_admin": False,
            "boot_time_utc": "2026-12-03T01:56:04+00:00",
            "boot_time_local": "2026-12-03 07:26:04 IST",
            "uptime_formatted": "0d 0h 31m",
            "environment": {"target_type": "Connected Remote Device", "environment_label": "Local Machine", "is_cloud": False},
        },
        "snapshot": {
            "recorded_at": "2026-12-03T02:27:00+00:00",
            "cpu": {
                "usage_percent": cpu_pct,
                "per_core_percent": [cpu_pct] * 4,
                "logical_cores": 12,
                "physical_cores": 6,
                "freq_mhz": 2000.0,
                "load_avg": [0.7, 0.62, 0.5],
                "temperature_c": temp_c,
                "temperature_sensor": "k10temp:Tctl" if temp_c is not None else None,
                "status": "NORMAL" if cpu_pct < 80 else "WARNING",
            },
            "ram": {
                "total_bytes": ram_total,
                "available_bytes": ram_total - ram_used,
                "used_bytes": ram_used,
                "percent": ram_pct,
                "total_formatted": format_bytes(ram_total),
                "available_formatted": format_bytes(ram_total - ram_used),
                "used_formatted": format_bytes(ram_used),
                "swap_total_bytes": 4_294_963_200,
                "swap_used_bytes": 558_002_176,
                "swap_percent": 13.0,
                "swap_available": True,
                "status": "NORMAL" if ram_pct < 80 else "WARNING",
            },
            "disk": {
                "partitions": [
                    {
                        "device": "/dev/nvme0n1p6",
                        "mountpoint": "/",
                        "fstype": "ext4",
                        "total_bytes": 115_808_759_808,
                        "used_bytes": 96_135_344_128,
                        "free_bytes": 13_763_801_088,
                        "total_formatted": format_bytes(115_808_759_808),
                        "used_formatted": format_bytes(96_135_344_128),
                        "free_formatted": format_bytes(13_763_801_088),
                        "percent": disk_pct,
                        "status": disk_status,
                    }
                ],
                "max_percent": disk_pct,
                "total_bytes": 115_808_759_808,
                "used_bytes": 96_135_344_128,
                "free_bytes": 13_763_801_088,
                "status": disk_status,
            },
            "network": {
                "available": True,
                "bytes_sent": bytes_sent,
                "bytes_recv": bytes_recv,
                "bytes_sent_formatted": format_bytes(bytes_sent),
                "bytes_recv_formatted": format_bytes(bytes_recv),
                "upload_bps": up_bps,
                "download_bps": down_bps,
                "upload_formatted": f"{format_bytes(up_bps)}/s",
                "download_formatted": f"{format_bytes(down_bps)}/s",
                "speed_ready": True,
                "interfaces": [],
            },
            "uptime": {
                "boot_time_utc": "2026-12-03T01:56:04+00:00",
                "boot_time_local": "2026-12-03 07:26:04 IST",
                "uptime_seconds": uptime_sec,
                "uptime_formatted": "0d 0h 31m",
            },
        },
        "services": services
        if services is not None
        else [
            {"name": "ssh", "unit_checked": "ssh", "status": "Stopped", "details": "inactive/dead", "installed": True},
            {"name": "cron", "unit_checked": "cron", "status": "Running", "details": "active/running", "installed": True},
        ],
        "processes": {"total_count": 426, "top_cpu": [], "top_ram": []},
    }


def test_cpu_synchronized_per_core_and_temperature_collection(monkeypatch) -> None:
    monkeypatch.setattr(monitor.psutil, "cpu_percent", lambda interval=None, percpu=False: [10.0, 20.0, 30.0, 40.0])
    monkeypatch.setattr(monitor.psutil, "cpu_count", lambda logical=True: 4 if logical else 2)
    monkeypatch.setattr(monitor.psutil, "cpu_freq", lambda: SimpleNamespace(current=2450.26))
    monkeypatch.setattr(monitor.os, "getloadavg", lambda: (0.701, 0.624, 0.499), raising=False)
    monkeypatch.setattr(
        monitor.psutil,
        "sensors_temperatures",
        lambda fahrenheit=False: {
            "nvme": [SimpleNamespace(label="Composite", current=44.0)],
            "k10temp": [SimpleNamespace(label="Tctl", current=64.54)],
        },
        raising=False,
    )

    cpu = monitor.collect_cpu_metrics()
    assert cpu["per_core_percent"] == [10.0, 20.0, 30.0, 40.0]
    assert cpu["usage_percent"] == 25.0  # Exact mean of synchronized cores
    assert cpu["logical_cores"] == 4
    assert cpu["physical_cores"] == 2
    assert cpu["freq_mhz"] == 2450.3
    assert cpu["load_avg"] == (0.7, 0.62, 0.5)
    assert cpu["temperature_c"] == 64.5
    assert cpu["temperature_sensor"] == "k10temp:Tctl"


def test_ram_and_swap_calculations_and_units(monkeypatch) -> None:
    monkeypatch.setattr(
        monitor.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=8 * 1024**3, available=3 * 1024**3, used=5 * 1024**3, percent=62.54),
    )
    monkeypatch.setattr(
        monitor.psutil,
        "swap_memory",
        lambda: SimpleNamespace(total=4 * 1024**3, used=1 * 1024**3, percent=25.04),
    )

    ram = monitor.collect_ram_metrics()
    assert ram["total_bytes"] == 8 * 1024**3
    assert ram["used_bytes"] == 5 * 1024**3
    assert ram["available_bytes"] == 3 * 1024**3
    assert ram["percent"] == 62.5
    assert ram["total_formatted"] == "8.00 GB"
    assert ram["used_formatted"] == "5.00 GB"
    assert ram["available_formatted"] == "3.00 GB"
    assert ram["swap_total_bytes"] == 4 * 1024**3
    assert ram["swap_used_bytes"] == 1 * 1024**3
    assert ram["swap_percent"] == 25.0


def test_disk_unit_conversion_and_bind_mount_st_dev_deduplication(monkeypatch) -> None:
    parts = [
        SimpleNamespace(device="/dev/nvme0n1p6", mountpoint="/", fstype="ext4", opts="rw"),
        SimpleNamespace(device="/dev/nvme0n1p6", mountpoint="/var/home_bind", fstype="ext4", opts="rw"),
        SimpleNamespace(device="/dev/nvme0n1p1", mountpoint="/boot/efi", fstype="vfat", opts="rw"),
        SimpleNamespace(device="/dev/loop0", mountpoint="/snap/core/1", fstype="squashfs", opts="ro"),
    ]
    monkeypatch.setattr(monitor.psutil, "disk_partitions", lambda all=False: parts)

    def _usage(mp: str):
        if mp in ("/", "/var/home_bind"):
            return SimpleNamespace(total=100 * 1024**3, used=88 * 1024**3, free=12 * 1024**3, percent=88.0)
        return SimpleNamespace(total=256 * 1024**2, used=128 * 1024**2, free=128 * 1024**2, percent=50.0)

    monkeypatch.setattr(monitor.psutil, "disk_usage", _usage)
    monkeypatch.setattr(
        monitor.os,
        "stat",
        lambda mp: SimpleNamespace(st_dev=66308 if mp in ("/", "/var/home_bind") else 66305),
    )

    disk = monitor.collect_disk_metrics(warning_threshold=80.0, critical_threshold=95.0)
    assert len(disk["partitions"]) == 2  # Bind mount deduplicated, /boot/efi preserved, /snap filtered
    assert disk["total_bytes"] == 100 * 1024**3 + 256 * 1024**2
    assert disk["max_percent"] == 88.0
    assert disk["status"] == "WARNING"


def test_network_excludes_loopback_and_virtual_bridges_and_handles_resets(monkeypatch) -> None:
    agg_counters = SimpleNamespace(bytes_sent=1_000_000, bytes_recv=2_000_000)
    per_nic_data = {
        "lo": SimpleNamespace(bytes_sent=400_000, bytes_recv=400_000),
        "docker0": SimpleNamespace(bytes_sent=100_000, bytes_recv=100_000),
        "veth123": SimpleNamespace(bytes_sent=100_000, bytes_recv=100_000),
        "wlo1": SimpleNamespace(bytes_sent=400_000, bytes_recv=1_400_000),
    }
    monkeypatch.setattr(monitor.psutil, "net_io_counters", lambda pernic=False: per_nic_data if pernic else agg_counters)
    monkeypatch.setattr(monitor.psutil, "net_if_addrs", lambda: {})
    monkeypatch.setattr(monitor.psutil, "net_if_stats", lambda: {})
    monkeypatch.setattr(monitor.time, "monotonic", lambda: 100.0)

    first = monitor.collect_network_metrics(previous_reading=None)
    assert first["bytes_sent"] == 400_000  # Excludes lo, docker0, veth123
    assert first["bytes_recv"] == 1_400_000
    assert first["speed_ready"] is False

    # Advance 10 seconds with delta (+100_000 sent, +500_000 recv on wlo1)
    per_nic_data["wlo1"] = SimpleNamespace(bytes_sent=500_000, bytes_recv=1_900_000)
    monkeypatch.setattr(monitor.time, "monotonic", lambda: 110.0)
    second = monitor.collect_network_metrics(previous_reading=first["reading_marker"])
    assert second["speed_ready"] is True
    assert second["upload_bps"] == 10_000.0
    assert second["download_bps"] == 50_000.0

    # Simulate interface counter reset (values dropped below baseline) -> no negative speeds
    per_nic_data["wlo1"] = SimpleNamespace(bytes_sent=10_000, bytes_recv=20_000)
    monkeypatch.setattr(monitor.time, "monotonic", lambda: 120.0)
    reset_snap = monitor.collect_network_metrics(previous_reading=second["reading_marker"])
    assert reset_snap["speed_ready"] is False
    assert reset_snap["upload_bps"] == 0.0
    assert reset_snap["download_bps"] == 0.0


def test_missing_sensors_and_missing_linux_metrics_do_not_crash(monkeypatch) -> None:
    monkeypatch.setattr(monitor.psutil, "sensors_temperatures", lambda fahrenheit=False: {}, raising=False)
    monkeypatch.delattr(monitor.os, "getloadavg", raising=False)
    monkeypatch.setattr(monitor.psutil, "cpu_percent", lambda interval=None, percpu=False: [12.0])
    monkeypatch.setattr(monitor.psutil, "cpu_count", lambda logical=True: 1)
    monkeypatch.setattr(monitor.psutil, "cpu_freq", lambda: (_ for _ in ()).throw(NotImplementedError()))
    monkeypatch.setattr(monitor.psutil, "boot_time", lambda: (_ for _ in ()).throw(OSError("denied")))

    cpu = monitor.collect_cpu_metrics()
    up = monitor.collect_uptime_metrics()
    assert cpu["temperature_c"] is None
    assert cpu["freq_mhz"] is None
    assert cpu["load_avg"] is None
    assert up["uptime_seconds"] is None
    assert up["uptime_formatted"] == "Not available"


def test_invalid_or_negative_metrics_rejected_at_api_and_ingestion(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "validation.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))
    init_db(db_file)
    _, _, uid = register_user("Val", "val@example.com", "StrongPass123!", "StrongPass123!", db_path=db_file)
    assert uid is not None
    _, dev_tok = create_remote_agent(uid, "dipin-dev", db_path=db_file)

    bad_cpu = _make_valid_payload(cpu_pct=-5.0)
    code, err = process_ingest_payload(dev_tok, bad_cpu, db_path=db_file)
    assert code == 400 and "between 0 and 100" in err["error"]

    bad_net = _make_valid_payload(bytes_recv=-100)
    code2, err2 = process_ingest_payload(dev_tok, bad_net, db_path=db_file)
    assert code2 == 400 and "non-negative" in err2["error"]

    with TestClient(create_app()) as client:
        r_422 = client.post("/api/metrics", json=bad_cpu, headers={"Authorization": f"Bearer {dev_tok}"})
        assert r_422.status_code == 422


def test_warning_persistence_threshold_reevaluation_and_dashboard_math(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "warning_audit.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))
    init_db(db_file)
    _, _, uid = register_user("Dipin", "dipin@example.com", "StrongPass123!", "StrongPass123!", db_path=db_file)
    assert uid is not None
    aid, dev_tok = create_remote_agent(uid, "dipin-dev", db_path=db_file)

    # Real scenario: Disk 87.5% (>=80% warn) + ssh service Stopped -> WARNING (score = 75)
    payload = _make_valid_payload(disk_pct=87.5, disk_status="WARNING")
    with TestClient(create_app()) as client:
        res = client.post("/api/metrics", json=payload, headers={"Authorization": f"Bearer {dev_tok}"})
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "accepted"
        assert body["overall_status"] == "WARNING"
        device_id = body["device_id"]

    # Stored history matches exact transmitted bytes & units
    metrics = get_metrics_history(uid, device_id=device_id, db_path=db_file)
    assert len(metrics) == 1
    row = metrics[0]
    assert row["ram_total_bytes"] == 7_077_707_776
    assert row["ram_used_bytes"] == 4_436_516_864
    assert row["net_upload_bps"] == 12_288.0
    assert row["net_download_bps"] == 49_152.0
    assert row["overall_status"] == "WARNING"

    # Snapshot preserves WARNING & alert reasons
    snap_row = get_remote_agent_snapshot(uid, aid, db_path=db_file)
    assert snap_row is not None
    assert snap_row["health"]["overall_status"] == "WARNING"
    assert snap_row["health"]["health_score"] == 75
    assert "Disk is WARNING" in snap_row["health"]["reasons"]
    assert "Stopped services: ssh" in snap_row["health"]["reasons"]

    # Network chart converts bytes/sec cleanly to KB/s (/1024)
    fig = build_network_chart(metrics)
    assert fig.data[0].y[0] == 48.0  # 49152 / 1024 KB/s download
    assert fig.data[1].y[0] == 12.0  # 12288 / 1024 KB/s upload

    # Alerts recorded cleanly
    alerts = get_alert_history(uid, device_id=device_id, db_path=db_file)
    assert any(a["severity"] == "WARNING" and "Disk" in a["metric_or_service"] for a in alerts)

    # Custom user thresholds re-evaluated server-side (raise disk_warning to 90%)
    cfg = get_monitoring_config(uid, db_path=db_file)
    cfg["disk_warning"] = 90.0
    update_monitoring_config(uid, cfg, db_path=db_file)
    ok_svcs_payload = _make_valid_payload(
        disk_pct=87.5,
        disk_status="WARNING",  # Even if agent defaulted to 80% warn
        services=[{"name": "cron", "unit_checked": "cron", "status": "Running", "details": "ok", "installed": True}],
    )
    code, res2 = process_ingest_payload(dev_tok, ok_svcs_payload, db_path=db_file)
    assert code == 200
    assert res2["overall_status"] == "NORMAL"


def test_streamlit_dashboard_and_resource_monitoring_display_values(tmp_path: Path, monkeypatch) -> None:
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "ui_display.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))
    monkeypatch.setenv("STREAMLIT_SHARING_MODE", "streamlit")
    init_db(db_file)
    _, _, uid = register_user("UI User", "ui@example.com", "StrongPass123!", "StrongPass123!", db_path=db_file)
    assert uid is not None
    _, dev_tok = create_remote_agent(uid, "dipin-dev", db_path=db_file)

    payload = _make_valid_payload(cpu_pct=21.4, ram_pct=62.7, disk_pct=87.5, temp_c=64.5)
    code, _ = process_ingest_payload(dev_tok, payload, db_path=db_file)
    assert code == 200

    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
    at.run()
    at.text_input[0].set_value("ui@example.com")
    at.text_input[1].set_value("StrongPass123!")
    at.button[0].click()
    at.run()
    assert not at.exception

    # Verify Dashboard displays WARNING explanation and formatted card metrics cleanly
    warning_texts = " ".join(w.value for w in at.warning)
    assert "Disk is WARNING" in warning_texts
    assert "Stopped services: ssh" in warning_texts
    markdown_blob = " ".join(m.value for m in at.markdown)
    assert "21.4%" in markdown_blob
    assert "62.7%" in markdown_blob
    assert "87.5%" in markdown_blob
    assert "4.13 GB / 6.59 GB" in markdown_blob

    # Navigate to Resource Monitoring -> verifies Swap used/total + CPU Temp
    at.sidebar.radio[0].set_value("Resource Monitoring")
    at.run()
    assert not at.exception
    res_md = " ".join(m.value for m in at.markdown)
    assert "64.5 °C" in res_md
    assert "0.52 / 4.00 GB" in res_md

