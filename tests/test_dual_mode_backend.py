"""End-to-end tests for the FastAPI Backend API, BackendClient, and Dual-Mode Streamlit UI."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from agent.remote_agent import build_agent_payload
from backend.main import create_app
from backend_client import BackendAPIError, BackendClient, validate_backend_url
from database import init_db


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_fastapi_auth_multi_device_and_isolation(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "fastapi_test.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))
    init_db(db_file)

    client = TestClient(create_app())

    assert client.get("/health").json()["status"] == "ok"

    # Register two separate users
    r1 = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Alice User",
            "email": "alice@example.com",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
        },
    )
    assert r1.status_code == 201

    r2 = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Bob User",
            "email": "bob@example.com",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
        },
    )
    assert r2.status_code == 201

    # Login Alice & Bob
    tok_a = client.post("/api/v1/auth/login", json={"email": "alice@example.com", "password": "StrongPass123!"}).json()["access_token"]
    tok_b = client.post("/api/v1/auth/login", json={"email": "bob@example.com", "password": "StrongPass123!"}).json()["access_token"]

    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    # Unauthenticated access rejected
    assert client.get("/api/v1/agents").status_code == 401

    # Alice registers two devices
    dev1 = client.post("/api/v1/agents", json={"agent_name": "Alice Ubuntu"}, headers=hdr_a).json()
    dev2 = client.post("/api/v1/agents", json={"agent_name": "Alice Windows"}, headers=hdr_a).json()

    payload1, _ = build_agent_payload(services_to_check=["cron"])
    payload2, _ = build_agent_payload(services_to_check=["cron"])
    payload2["device_info"]["hostname"] = "alice-win11"
    payload2["device_info"]["os_name"] = "Windows"

    # Reject invalid ingest token
    assert client.post("/api/v1/ingest", json=payload1, headers={"Authorization": "Bearer badtoken12345678"}).status_code == 401

    # Ingest both devices
    res1 = client.post("/api/v1/ingest", json=payload1, headers={"Authorization": f"Bearer {dev1['token']}"})
    res2 = client.post("/api/v1/ingest", json=payload2, headers={"Authorization": f"Bearer {dev2['token']}"})
    assert res1.status_code == 200 and res2.status_code == 200

    # Alice sees both devices; Bob sees 0 and cannot access Alice's device snapshot/metrics
    agents_a = client.get("/api/v1/agents", headers=hdr_a).json()["agents"]
    assert len(agents_a) == 2
    assert all(a["connection_status"] == "Online" for a in agents_a)

    assert len(client.get("/api/v1/agents", headers=hdr_b).json()["agents"]) == 0
    assert client.get(f"/api/v1/agents/{dev1['agent_id']}/snapshot", headers=hdr_b).status_code == 404
    alice_dev_id = res1.json()["device_id"]
    assert client.get(f"/api/v1/devices/{alice_dev_id}/metrics", headers=hdr_b).status_code == 404

    # Alice retrieves her device metrics & alerts
    metrics = client.get(f"/api/v1/devices/{alice_dev_id}/metrics", headers=hdr_a).json()["metrics"]
    assert len(metrics) == 1

    # Logout invalidates session token
    assert client.post("/api/v1/auth/logout", headers=hdr_a).status_code == 200
    assert client.get("/api/v1/auth/me", headers=hdr_a).status_code == 401


def test_backend_client_https_enforcement() -> None:
    assert validate_backend_url("https://api.example.com/") == "https://api.example.com"
    assert validate_backend_url("http://127.0.0.1:8000") == "http://127.0.0.1:8000"
    try:
        validate_backend_url("http://api.example.com")
        assert False, "Expected BackendAPIError for remote HTTP URL"
    except BackendAPIError:
        pass


def test_live_end_to_end_agent_to_fastapi_to_streamlit(tmp_path: Path, monkeypatch) -> None:
    """Start a real FastAPI server, run remote_agent.py subprocess, and verify Streamlit Cloud mode UI."""
    db_file = tmp_path / "live_e2e.db"
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["SYSTEMPULSE_DB_PATH"] = str(db_file)
    env["PYTHONPATH"] = str(PROJECT_DIR)

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(PROJECT_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    try:
        # Wait for live FastAPI server health endpoint
        ready = False
        for _ in range(30):
            try:
                with urllib.request.urlopen(f"{base_url}/health", timeout=1) as resp:
                    if resp.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
        assert ready, "FastAPI server failed to start in time"

        # Use BackendClient to register, log in, and create a device token
        bc = BackendClient(base_url)
        ok_reg, msg_reg = bc.register("Live E2E User", "live@example.com", "StrongPass123!", "StrongPass123!")
        assert ok_reg, msg_reg

        ok_login, msg_login, access_token, user = bc.login("live@example.com", "StrongPass123!")
        assert ok_login and access_token and user is not None, msg_login

        agent_id, device_token = bc.create_agent(access_token, "Live Local Laptop")

        # Run real local agent script once against live FastAPI backend
        agent_run = subprocess.run(
            [
                sys.executable,
                str(PROJECT_DIR / "agent" / "remote_agent.py"),
                "--server",
                base_url,
                "--token",
                device_token,
                "--services",
                "cron",
                "--once",
            ],
            cwd=str(PROJECT_DIR),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert agent_run.returncode == 0, f"Agent failed: {agent_run.stderr}"
        assert "Sent OK" in agent_run.stdout

        # Verify Streamlit UI running in simulated Streamlit Cloud + Remote Backend Mode
        monkeypatch.setenv("SYSTEMPULSE_BACKEND_URL", base_url)
        monkeypatch.setenv("STREAMLIT_SHARING_MODE", "streamlit")
        # Separate ephemeral local DB for Cloud Host fallback test
        monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(tmp_path / "cloud_ephemeral.db"))

        at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
        at.session_state["authenticated_user"] = user
        at.session_state["backend_access_token"] = access_token
        at.session_state["active_page"] = "Dashboard"
        at.run()
        assert not at.exception

        # Should auto-select the connected remote device on Cloud Host and render all pages
        assert at.session_state["selected_target"] == f"agent:{agent_id}"
        for page_name in ["Dashboard", "System Information", "Resource Monitoring", "Processes", "Services", "Alert History", "Settings"]:
            at.session_state["active_page"] = page_name
            at.run()
            assert not at.exception, f"Exception on Remote Mode page {page_name}: {at.exception}"

        # Also verify onboarding screen renders cleanly when no remote device is registered
        bc.revoke_agent(access_token, agent_id)
        at.session_state["active_page"] = "Dashboard"
        at.run()
        assert not at.exception
        assert any("one-time linux agent" in s.value.lower() for s in at.subheader)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
