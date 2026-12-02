"""Unit tests for monitoring, network speed math, services, alerts, and CSV exports."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alerts import compute_overall_health, evaluate_and_record_alerts
from auth import register_user
from config import DEFAULT_THRESHOLDS, STATUS_CRITICAL, STATUS_NORMAL, STATUS_WARNING
from database import get_alert_history, get_metrics_history, init_db, insert_system_metric, upsert_device
from monitor import (
    calculate_network_speeds,
    collect_cpu_metrics,
    collect_disk_metrics,
    collect_ram_metrics,
    collect_system_snapshot,
    collect_top_processes,
    evaluate_threshold_status,
)
from reports import export_alerts_csv, export_cpu_csv, export_disk_csv, export_network_csv, export_ram_csv
from services import check_services, fetch_system_logs


def test_threshold_evaluation() -> None:
    assert evaluate_threshold_status(50.0, 80.0, 95.0) == STATUS_NORMAL
    assert evaluate_threshold_status(80.0, 80.0, 95.0) == STATUS_WARNING
    assert evaluate_threshold_status(95.0, 80.0, 95.0) == STATUS_CRITICAL


def test_collect_cpu_ram_disk_real_metrics() -> None:
    cpu = collect_cpu_metrics()
    ram = collect_ram_metrics()
    disk = collect_disk_metrics()

    assert 0.0 <= cpu["usage_percent"] <= 100.0
    assert cpu["logical_cores"] >= 1
    assert ram["total_bytes"] > 0
    assert 0.0 <= ram["percent"] <= 100.0
    assert len(disk["partitions"]) >= 1
    assert disk["max_percent"] is not None


def test_network_speed_calculation() -> None:
    # First reading returns 0 and speed_ready=False
    up, down, ready = calculate_network_speeds(1000, 2000, 100.0, None)
    assert up == 0.0 and down == 0.0 and ready is False

    # Normal successive reading after 2 seconds
    prev = {"bytes_sent": 1000, "bytes_recv": 2000, "timestamp": 100.0}
    up2, down2, ready2 = calculate_network_speeds(3000, 10000, 102.0, prev)
    assert ready2 is True
    assert up2 == 1000.0
    assert down2 == 4000.0

    # Counter reset returns 0 and ready=False
    up3, down3, ready3 = calculate_network_speeds(500, 1000, 104.0, prev)
    assert up3 == 0.0 and down3 == 0.0 and ready3 is False


def test_process_monitoring_excludes_cmdline() -> None:
    procs = collect_top_processes(limit=5)
    assert procs["total_count"] > 0
    assert len(procs["top_cpu"]) <= 5
    assert len(procs["top_ram"]) <= 5
    for p in procs["top_cpu"] + procs["top_ram"]:
        assert "cmdline" not in p
        assert "pid" in p and "name" in p


def test_service_checks_and_nonexistent_handling() -> None:
    results = check_services(["definitely_not_a_real_service_xyz", "bad;service"])
    assert len(results) == 2
    assert results[0]["status"] in ("Not Installed", "Unavailable")
    assert results[1]["status"] == "Unavailable"


def test_health_and_alert_deduplication(tmp_path: Path) -> None:
    db_file = tmp_path / "test_alerts.db"
    init_db(db_file)
    _, _, user_id = register_user("Tester", "tester@example.com", "Pass12345!", "Pass12345!", db_path=db_file)
    assert user_id is not None
    dev_id = upsert_device(user_id, {"hostname": "test-node", "os_name": "Linux"}, db_path=db_file)

    snapshot_warn = {
        "recorded_at": "2026-12-02T10:00:00+00:00",
        "cpu": {"usage_percent": 85.0, "status": STATUS_WARNING},
        "ram": {"percent": 40.0, "status": STATUS_NORMAL},
        "disk": {"max_percent": 50.0, "status": STATUS_NORMAL},
    }
    svcs = [{"name": "nginx", "status": "Not Installed", "installed": False}]

    health = compute_overall_health(snapshot_warn, svcs)
    assert health["overall_status"] == STATUS_WARNING
    assert health["health_score"] == 80

    # First WARNING creates 1 alert
    alerts1 = evaluate_and_record_alerts(user_id, dev_id, snapshot_warn, svcs, DEFAULT_THRESHOLDS, db_path=db_file)
    assert len(alerts1) == 1
    assert alerts1[0]["severity"] == STATUS_WARNING

    # Repeated WARNING does NOT duplicate alert
    alerts2 = evaluate_and_record_alerts(user_id, dev_id, snapshot_warn, svcs, DEFAULT_THRESHOLDS, db_path=db_file)
    assert len(alerts2) == 0

    # Escalation to CRITICAL creates a new alert
    snapshot_crit = {
        "recorded_at": "2026-12-02T10:01:00+00:00",
        "cpu": {"usage_percent": 97.0, "status": STATUS_CRITICAL},
        "ram": {"percent": 40.0, "status": STATUS_NORMAL},
        "disk": {"max_percent": 50.0, "status": STATUS_NORMAL},
    }
    alerts3 = evaluate_and_record_alerts(user_id, dev_id, snapshot_crit, svcs, DEFAULT_THRESHOLDS, db_path=db_file)
    assert len(alerts3) == 1
    assert alerts3[0]["severity"] == STATUS_CRITICAL

    # Recovery to NORMAL records a RECOVERY event
    snapshot_ok = {
        "recorded_at": "2026-12-02T10:02:00+00:00",
        "cpu": {"usage_percent": 25.0, "status": STATUS_NORMAL},
        "ram": {"percent": 40.0, "status": STATUS_NORMAL},
        "disk": {"max_percent": 50.0, "status": STATUS_NORMAL},
    }
    alerts4 = evaluate_and_record_alerts(user_id, dev_id, snapshot_ok, svcs, DEFAULT_THRESHOLDS, db_path=db_file)
    assert len(alerts4) == 1
    assert alerts4[0]["alert_type"] == "RECOVERY"

    stored = get_alert_history(user_id, dev_id, db_path=db_file)
    assert len(stored) == 3


def test_csv_exports(tmp_path: Path) -> None:
    db_file = tmp_path / "test_csv.db"
    init_db(db_file)
    _, _, user_id = register_user("CSV User", "csv@example.com", "Pass12345!", "Pass12345!", db_path=db_file)
    assert user_id is not None
    dev_id = upsert_device(user_id, {"hostname": "csv-host", "os_name": "Linux"}, db_path=db_file)

    snap = collect_system_snapshot(DEFAULT_THRESHOLDS)
    insert_system_metric(
        user_id,
        dev_id,
        {
            "recorded_at": snap["recorded_at"],
            "cpu_percent": snap["cpu"]["usage_percent"],
            "ram_percent": snap["ram"]["percent"],
            "ram_used_bytes": snap["ram"]["used_bytes"],
            "ram_total_bytes": snap["ram"]["total_bytes"],
            "disk_percent": snap["disk"]["max_percent"],
            "disk_partitions": snap["disk"]["partitions"],
            "net_bytes_sent": snap["network"]["bytes_sent"],
            "net_bytes_recv": snap["network"]["bytes_recv"],
            "net_upload_bps": snap["network"]["upload_bps"],
            "net_download_bps": snap["network"]["download_bps"],
            "uptime_seconds": snap["uptime"]["uptime_seconds"],
            "overall_status": STATUS_NORMAL,
        },
        db_path=db_file,
    )

    metrics = get_metrics_history(user_id, dev_id, hours=24, db_path=db_file)
    assert b"cpu_percent" in export_cpu_csv(metrics)
    assert b"ram_percent" in export_ram_csv(metrics)
    assert b"mountpoint" in export_disk_csv(metrics)
    assert b"net_upload_bps" in export_network_csv(metrics)
    assert b"severity" in export_alerts_csv([])


def test_system_logs_safe_read() -> None:
    logs = fetch_system_logs(limit=10)
    assert "supported" in logs
    assert "entries" in logs
