"""Unit tests for SQLite persistence and user/device isolation."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from auth import register_user
from database import (
    cleanup_old_records,
    get_alert_history,
    get_alert_states,
    get_metrics_history,
    get_monitoring_config,
    init_db,
    insert_alert,
    insert_system_metric,
    update_monitoring_config,
    upsert_alert_state,
    upsert_device,
)


def test_device_upsert_avoids_duplicates(tmp_path: Path) -> None:
    db_file = tmp_path / "test_db.db"
    init_db(db_file)
    _, _, user_id = register_user("Dana", "dana@example.com", "Pass12345!", "Pass12345!", db_path=db_file)
    assert user_id is not None

    device_payload = {
        "hostname": "dev-laptop",
        "os_name": "Linux",
        "os_version": "Ubuntu 24.04",
        "architecture": "64-bit",
        "manufacturer": "HP",
        "model": "Victus",
        "processor": "x86_64",
        "cpu_cores": 8,
        "total_ram_bytes": 16_000_000_000,
        "os_username": "dana",
        "is_admin": False,
        "boot_time_utc": datetime.now(timezone.utc).isoformat(),
    }

    dev_id_1 = upsert_device(user_id, device_payload, db_path=db_file)
    dev_id_2 = upsert_device(user_id, device_payload, db_path=db_file)
    assert dev_id_1 == dev_id_2


def test_metrics_and_alerts_persistence_and_isolation(tmp_path: Path) -> None:
    db_file = tmp_path / "test_persist.db"
    init_db(db_file)

    _, _, u1 = register_user("User One", "u1@example.com", "Pass12345!", "Pass12345!", db_path=db_file)
    _, _, u2 = register_user("User Two", "u2@example.com", "Pass12345!", "Pass12345!", db_path=db_file)
    assert u1 is not None and u2 is not None

    d1 = upsert_device(u1, {"hostname": "host-a", "os_name": "Linux"}, db_path=db_file)

    insert_system_metric(
        u1,
        d1,
        {
            "cpu_percent": 42.5,
            "ram_percent": 61.0,
            "ram_used_bytes": 8_000_000_000,
            "ram_total_bytes": 16_000_000_000,
            "disk_percent": 55.0,
            "disk_partitions": [{"mountpoint": "/", "percent": 55.0}],
            "net_bytes_sent": 1024,
            "net_bytes_recv": 2048,
            "net_upload_bps": 100.0,
            "net_download_bps": 200.0,
            "uptime_seconds": 3600,
            "overall_status": "NORMAL",
        },
        db_path=db_file,
    )

    u1_metrics = get_metrics_history(u1, d1, hours=24, db_path=db_file)
    u2_metrics = get_metrics_history(u2, hours=24, db_path=db_file)
    assert len(u1_metrics) == 1
    assert u1_metrics[0]["cpu_percent"] == 42.5
    assert len(u2_metrics) == 0

    upsert_alert_state(u1, d1, "CPU", "WARNING", db_path=db_file)
    assert get_alert_states(u1, d1, db_path=db_file)["CPU"] == "WARNING"

    insert_alert(
        u1,
        d1,
        {
            "alert_type": "THRESHOLD",
            "metric_or_service": "CPU",
            "actual_value": "85.0%",
            "threshold_value": "80.0%",
            "severity": "WARNING",
            "message": "CPU usage exceeded warning threshold.",
        },
        db_path=db_file,
    )
    alerts = get_alert_history(u1, d1, db_path=db_file)
    assert len(alerts) == 1
    assert alerts[0]["severity"] == "WARNING"
    assert len(get_alert_history(u2, db_path=db_file)) == 0


def test_config_update_and_retention_cleanup(tmp_path: Path) -> None:
    db_file = tmp_path / "test_cleanup.db"
    init_db(db_file)
    _, _, user_id = register_user("Eve", "eve@example.com", "Pass12345!", "Pass12345!", db_path=db_file)
    assert user_id is not None

    cfg = get_monitoring_config(user_id, db_path=db_file)
    assert cfg["cpu_warning"] == 80.0
    cfg["cpu_warning"] = 75.0
    cfg["monitored_services"] = ["ssh", "cron"]
    update_monitoring_config(user_id, cfg, db_path=db_file)

    updated = get_monitoring_config(user_id, db_path=db_file)
    assert updated["cpu_warning"] == 75.0
    assert updated["monitored_services"] == ["ssh", "cron"]

    dev_id = upsert_device(user_id, {"hostname": "host-b", "os_name": "Linux"}, db_path=db_file)
    old_ts = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    insert_system_metric(
        user_id,
        dev_id,
        {
            "recorded_at": old_ts,
            "cpu_percent": 10.0,
            "ram_percent": 20.0,
            "ram_used_bytes": 100,
            "ram_total_bytes": 500,
            "disk_percent": 30.0,
            "disk_partitions": [],
            "net_bytes_sent": 10,
            "net_bytes_recv": 20,
            "net_upload_bps": 0.0,
            "net_download_bps": 0.0,
            "uptime_seconds": 60,
            "overall_status": "NORMAL",
        },
        db_path=db_file,
    )

    deleted = cleanup_old_records(user_id, retention_days=30, db_path=db_file)
    assert deleted["system_metrics"] == 1
    assert len(get_metrics_history(user_id, dev_id, hours=None, db_path=db_file)) == 0
