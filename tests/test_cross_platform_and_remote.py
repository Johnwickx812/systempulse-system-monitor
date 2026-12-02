"""Tests for cross-platform detection, cloud/permission fallbacks, and remote agent ingestion."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

import config
import device_info
import monitor
import services
from agent.remote_agent import build_agent_payload, validate_ingest_url
from auth import register_user
from database import (
    create_remote_agent,
    get_remote_agent_snapshot,
    init_db,
    list_remote_agents,
    revoke_remote_agent,
)
from ingestion_server import process_ingest_payload


def test_cloud_environment_detection(monkeypatch) -> None:
    # Streamlit Community Cloud env marker
    monkeypatch.setenv("STREAMLIT_SHARING_MODE", "streamlit")
    env = device_info.detect_execution_environment()
    assert env["target_type"] == config.TARGET_CLOUD
    assert env["environment_label"] == "Streamlit Community Cloud"
    assert env["is_cloud"] is True
    assert env["is_ephemeral_storage"] is True
    monkeypatch.delenv("STREAMLIT_SHARING_MODE", raising=False)

    # Cloud VM DMI marker (e.g., AWS EC2)
    monkeypatch.setattr(device_info, "_is_container_environment", lambda: False)
    env_ec2 = device_info.detect_execution_environment(manufacturer="Amazon EC2", model="c5.large")
    assert env_ec2["target_type"] == config.TARGET_CLOUD
    assert env_ec2["is_cloud"] is True


def test_windows_system_detection_mocked(monkeypatch) -> None:
    monkeypatch.setattr(device_info.platform, "system", lambda: "Windows")
    monkeypatch.setattr(device_info.platform, "release", lambda: "11")
    monkeypatch.setattr(device_info.platform, "version", lambda: "10.0.22631")
    monkeypatch.setattr(device_info.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(device_info.platform, "architecture", lambda: ("64bit", "WindowsPE"))
    monkeypatch.setattr(device_info.platform, "processor", lambda: "AMD64 Family 25 Model 80")

    def fake_run(cmd, **kwargs):
        cmd_str = " ".join(cmd)
        if "Win32_ComputerSystem" in cmd_str:
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"Manufacturer": "Dell Inc.", "Model": "XPS 15 9530"}),
                stderr="",
            )
        if "Win32_Processor" in cmd_str:
            return SimpleNamespace(returncode=0, stdout="13th Gen Intel(R) Core(TM) i7-13700H\n", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    monkeypatch.setattr(device_info.subprocess, "run", fake_run)
    monkeypatch.setattr(device_info, "is_process_admin", lambda: False)
    monkeypatch.setattr(device_info, "detect_execution_environment", lambda **kw: {
        "target_type": config.TARGET_LOCAL,
        "environment_label": "Local Host",
        "is_cloud": False,
        "is_ephemeral_storage": False,
        "explanation": "Local Windows host",
    })

    info = device_info.collect_device_info()
    assert info["os_name"] == "Windows"
    assert "Windows 11" in info["os_version"]
    assert info["manufacturer"] == "Dell Inc."
    assert info["model"] == "XPS 15 9530"
    assert "i7-13700H" in info["processor"]
    assert info["environment"]["target_type"] == config.TARGET_LOCAL


def test_missing_hardware_info_returns_not_available(monkeypatch, tmp_path: Path) -> None:
    # Point DMI reads to empty missing path
    monkeypatch.setattr(device_info, "_read_first_line", lambda p: None)
    monkeypatch.setattr(device_info.platform, "system", lambda: "Linux")
    mfr, mdl = device_info.detect_hardware_vendor_model()
    assert mfr == "Not available"
    assert mdl == "Not available"


def test_missing_commands_and_permission_restrictions(monkeypatch) -> None:
    # Missing systemctl and journalctl
    monkeypatch.setattr(services.platform, "system", lambda: "Linux")
    monkeypatch.setattr(services.shutil, "which", lambda name: None)

    svc_res = services.check_services(["ssh", "cron"])
    assert all(s["status"] == "Unavailable" for s in svc_res)

    log_res = services.fetch_system_logs(limit=10)
    assert log_res["supported"] is False
    assert "not available" in (log_res["error"] or "").lower()

    # Permission error on journalctl
    monkeypatch.setattr(services.shutil, "which", lambda name: "/usr/bin/journalctl")
    monkeypatch.setattr(
        services.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr="No journal files were opened due to insufficient permissions."),
    )
    perm_res = services.fetch_system_logs(limit=10)
    assert perm_res["supported"] is True
    assert "systemd-journal" in (perm_res["error"] or "")


def test_windows_services_and_logs_mocked(monkeypatch) -> None:
    monkeypatch.setattr(services.platform, "system", lambda: "Windows")

    fake_svc = MagicMock()
    fake_svc.as_dict.return_value = {
        "status": "running",
        "display_name": "Windows Time",
        "start_type": "manual",
    }

    def fake_win_service_get(name: str):
        if name == "W32Time":
            return fake_svc
        raise services.psutil.NoSuchProcess(pid=0, name=name)

    monkeypatch.setattr(services.psutil, "win_service_get", fake_win_service_get, raising=False)
    res = services.check_services(["W32Time", "NonExistentWinSvc"])
    assert res[0]["status"] == "Running"
    assert res[1]["status"] == "Not Installed"

    monkeypatch.setattr(
        services.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(
            returncode=0,
            stdout=json.dumps([
                {
                    "TimeCreated": "2026-12-02 20:00:00",
                    "LevelDisplayName": "Information",
                    "ProviderName": "Service Control Manager",
                    "Id": 7036,
                    "Message": "Service entered running state.",
                }
            ]),
            stderr="",
        ),
    )
    win_logs = services.fetch_system_logs(limit=10)
    assert win_logs["supported"] is True
    assert len(win_logs["entries"]) == 1
    assert "Service Control Manager" in win_logs["entries"][0]


def test_restricted_container_metrics_do_not_crash(monkeypatch) -> None:
    monkeypatch.setattr(monitor.psutil, "swap_memory", MagicMock(side_effect=OSError("restricted")))
    ram = monitor.collect_ram_metrics()
    assert ram["swap_available"] is False
    assert ram["swap_percent"] is None

    monkeypatch.setattr(monitor.psutil, "net_io_counters", MagicMock(side_effect=OSError("restricted")))
    net = monitor.collect_network_metrics()
    assert net["available"] is False
    assert net["upload_formatted"] == "Not available"

    monkeypatch.setattr(monitor.psutil, "boot_time", MagicMock(side_effect=OSError("restricted")))
    up = monitor.collect_uptime_metrics()
    assert up["uptime_formatted"] == "Not available"

    # Disk permission error handling
    fake_part = SimpleNamespace(device="/dev/sda1", mountpoint="/restricted", fstype="ext4", opts="rw")
    monkeypatch.setattr(monitor.psutil, "disk_partitions", lambda all=False: [fake_part])
    monkeypatch.setattr(monitor.psutil, "disk_usage", MagicMock(side_effect=PermissionError("denied")))
    disk = monitor.collect_disk_metrics()
    assert disk["status"] == config.STATUS_UNAVAILABLE


def test_db_path_fallback_when_data_dir_not_writable(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("SYSTEMPULSE_DB_PATH", raising=False)
    monkeypatch.setattr(config, "_is_dir_writable", lambda path: False)
    resolved = config.get_db_path()
    assert "systempulse.db" in str(resolved)
    assert str(config.BASE_DIR / "data") not in str(resolved)


def test_remote_agent_url_validation_and_ingestion_flow(tmp_path: Path) -> None:
    # Remote URL must enforce HTTPS; localhost HTTP allowed for local dev
    assert validate_ingest_url("https://ingest.example.com/") == "https://ingest.example.com"
    assert validate_ingest_url("http://127.0.0.1:8765") == "http://127.0.0.1:8765"
    try:
        validate_ingest_url("http://remote.example.com:8765")
        assert False, "Expected ValueError for unencrypted remote HTTP URL"
    except ValueError:
        pass

    db_file = tmp_path / "remote_test.db"
    init_db(db_file)
    _, _, user_id = register_user("Remote Owner", "owner@example.com", "StrongPass123!", "StrongPass123!", db_path=db_file)
    assert user_id is not None

    agent_id, raw_token = create_remote_agent(user_id, "My Ubuntu Laptop", db_path=db_file)
    assert len(raw_token) > 20

    # Unauthenticated / invalid token rejected
    code_bad, _ = process_ingest_payload("invalid-token-123456", {}, db_path=db_file)
    assert code_bad == 401

    # Valid agent payload collected & ingested (including stripping sneaky cmdline if sent)
    payload, _ = build_agent_payload(services_to_check=["cron"])
    payload["processes"]["top_cpu"].append({"pid": 999, "name": "test", "cmdline": ["secret_arg"]})

    code_ok, resp = process_ingest_payload(raw_token, payload, db_path=db_file)
    assert code_ok == 200
    assert resp["status"] == "accepted"

    agents = list_remote_agents(user_id, db_path=db_file)
    assert len(agents) == 1
    assert agents[0]["connection_status"] == "Online"

    snap = get_remote_agent_snapshot(user_id, agent_id, db_path=db_file)
    assert snap is not None
    assert all("cmdline" not in p for p in snap["processes"]["top_cpu"])

    # Revoked token rejected
    assert revoke_remote_agent(user_id, agent_id, db_path=db_file) is True
    code_revoked, _ = process_ingest_payload(raw_token, payload, db_path=db_file)
    assert code_revoked == 401


def test_streamlit_ui_renders_remote_agent_and_cloud_mode(tmp_path: Path, monkeypatch) -> None:
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "ui_remote.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))
    init_db(db_file)

    _, _, user_id = register_user("Cloud Tester", "cloud@example.com", "StrongPass123!", "StrongPass123!", db_path=db_file)
    assert user_id is not None
    agent_id, raw_token = create_remote_agent(user_id, "Remote Ubuntu Node", db_path=db_file)
    payload, _ = build_agent_payload(services_to_check=["cron"])
    code_ok, _ = process_ingest_payload(raw_token, payload, db_path=db_file)
    assert code_ok == 200

    # Simulate Streamlit Community Cloud mode + switching to connected Remote Agent
    monkeypatch.setenv("STREAMLIT_SHARING_MODE", "streamlit")
    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
    at.session_state["authenticated_user"] = {
        "id": user_id,
        "full_name": "Cloud Tester",
        "email": "cloud@example.com",
        "created_at": "2026-12-02T00:00:00+00:00",
    }
    at.session_state["active_page"] = "Dashboard"
    at.run()
    assert not at.exception

    # Switch sidebar target to Remote Agent and visit Processes / System Logs / Settings
    at.session_state["selected_target"] = f"agent:{agent_id}"
    for pg in ["Dashboard", "System Information", "Resource Monitoring", "Processes", "Services", "System Logs", "Settings"]:
        at.session_state["active_page"] = pg
        at.run()
        assert not at.exception, f"Remote agent UI exception on {pg}: {at.exception}"

