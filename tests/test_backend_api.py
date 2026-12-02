"""Tests covering all required FastAPI backend endpoints, security, and Render DB config."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from agent.remote_agent import build_agent_payload
from backend.db import is_ephemeral_render_filesystem, resolve_backend_db_path
from backend.main import create_app
from database import init_db


def test_backend_startup_health_and_render_db_detection(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "backend_api.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))
    init_db(db_file)

    with TestClient(create_app()) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
        assert resp.json()["storage_mode"] == "persistent"

    # Simulate Render without persistent disk mount -> should flag ephemeral_warning
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_DISK_PATH", "/var/data")
    assert is_ephemeral_render_filesystem(db_file) is True
    assert is_ephemeral_render_filesystem(Path("/var/data/systempulse.db")) is False

    # Simulate RENDER_DISK_PATH resolution when SYSTEMPULSE_DB_PATH is unset
    monkeypatch.delenv("SYSTEMPULSE_DB_PATH", raising=False)
    assert resolve_backend_db_path() == Path("/var/data/systempulse.db")


def test_required_device_register_heartbeat_metrics_and_invalid_tokens(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "devices_api.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))
    init_db(db_file)

    with TestClient(create_app()) as client:
        # Register & login user
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Backend Tester",
                "email": "backend@example.com",
                "password": "StrongPass123!",
                "confirm_password": "StrongPass123!",
            },
        )
        assert reg.status_code == 201

        login = client.post(
            "/api/v1/auth/login",
            json={"email": "backend@example.com", "password": "StrongPass123!"},
        )
        assert login.status_code == 200
        user_token = login.json()["access_token"]
        user_headers = {"Authorization": f"Bearer {user_token}"}

        # Unauthenticated / invalid user token checks
        assert client.get("/api/devices").status_code == 401
        assert client.get("/api/devices", headers={"Authorization": "Bearer wrong-session-token-123"}).status_code == 401

        # POST /api/devices/register
        dev_resp = client.post(
            "/api/devices/register",
            json={"agent_name": "Dipin Ubuntu Box"},
            headers=user_headers,
        )
        assert dev_resp.status_code == 201
        dev_data = dev_resp.json()
        device_token = dev_data["token"]
        agent_id = dev_data["agent_id"]

        # GET /api/devices must never expose raw token or token_hash
        list_before = client.get("/api/devices", headers=user_headers)
        assert list_before.status_code == 200
        devices = list_before.json()["devices"]
        assert len(devices) == 1
        assert devices[0]["connection_status"] == "Never Connected"
        assert "token" not in devices[0]
        assert "token_hash" not in devices[0]

        # POST /api/devices/heartbeat with invalid token -> 401
        assert (
            client.post("/api/devices/heartbeat", headers={"Authorization": "Bearer bad-device-token-000"}).status_code
            == 401
        )

        # POST /api/devices/heartbeat with valid device token -> 200 Online
        hb = client.post("/api/devices/heartbeat", headers={"Authorization": f"Bearer {device_token}"})
        assert hb.status_code == 200
        assert hb.json()["connection_status"] == "Online"
        assert hb.json()["agent_id"] == agent_id

        # POST /api/metrics with invalid token -> 401
        payload, _ = build_agent_payload(services_to_check=["cron"])
        assert (
            client.post("/api/metrics", json=payload, headers={"Authorization": "Bearer bad-device-token-000"}).status_code
            == 401
        )

        # POST /api/metrics with invalid payload -> 422 validation error
        assert (
            client.post("/api/metrics", json={"bad": "data"}, headers={"Authorization": f"Bearer {device_token}"}).status_code
            == 422
        )

        # POST /api/metrics with valid device token -> 200
        post_metrics = client.post(
            "/api/metrics",
            json=payload,
            headers={"Authorization": f"Bearer {device_token}"},
        )
        assert post_metrics.status_code == 200
        device_id = post_metrics.json()["device_id"]

        # GET /api/devices/{device_id}/metrics -> returns stored metrics
        get_metrics = client.get(f"/api/devices/{device_id}/metrics", headers=user_headers)
        assert get_metrics.status_code == 200
        rows = get_metrics.json()["metrics"]
        assert len(rows) == 1
        assert rows[0]["device_id"] == device_id

        # GET /api/devices shows updated Online connection status and hostname
        list_after = client.get("/api/devices", headers=user_headers).json()["devices"]
        assert list_after[0]["connection_status"] == "Online"
        assert list_after[0]["hostname"] == payload["device_info"]["hostname"]
