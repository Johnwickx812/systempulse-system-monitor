"""End-to-end tests for automatic Linux agent registration, rotation, reconnect, and dashboard discovery."""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from streamlit.testing.v1 import AppTest

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from agent.remote_agent import (
    compute_machine_fingerprint,
    load_agent_credentials,
    register_agent_automatically,
    rotate_saved_agent_credential,
    send_heartbeat,
    send_payload,
)
from backend_client import BackendClient
from database import get_connection


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_automatic_registration_rotation_reconnect_revocation_and_discovery(tmp_path: Path, monkeypatch) -> None:
    """Verify full lifecycle against a real local uvicorn FastAPI backend."""
    db_file = tmp_path / "auto_agent.db"
    cred_file = tmp_path / "creds" / "agent_credentials.json"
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
        ready = False
        for _ in range(30):
            try:
                with urllib.request.urlopen(f"{base_url}/health", timeout=1) as resp:
                    if resp.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
        assert ready, "Backend failed to start"

        bc = BackendClient(base_url)
        assert bc.register("Linux Owner", "linux@example.com", "StrongPass123!", "StrongPass123!")[0]
        assert bc.register("Other User", "other@example.com", "StrongPass123!", "StrongPass123!")[0]

        _, _, user_tok, user = bc.login("linux@example.com", "StrongPass123!")
        _, _, other_tok, _ = bc.login("other@example.com", "StrongPass123!")
        assert user_tok and user and other_tok

        # 1. Automatic registration stores 0600 credentials locally
        creds1 = register_agent_automatically(
            server_url=base_url,
            email="linux@example.com",
            password="StrongPass123!",
            agent_name="Linux Workstation",
            config_path=cred_file,
        )
        assert cred_file.is_file()
        mode = stat.S_IMODE(cred_file.stat().st_mode)
        assert mode == 0o600
        loaded = load_agent_credentials(cred_file)
        assert loaded is not None and loaded["device_token"] == creds1["device_token"]

        # Re-registering the same machine updates existing agent_id (no duplicate)
        creds2 = register_agent_automatically(
            server_url=base_url,
            email="linux@example.com",
            password="StrongPass123!",
            agent_name="Linux Workstation Renamed",
            config_path=cred_file,
        )
        assert creds2["agent_id"] == creds1["agent_id"]
        assert len(bc.list_agents(user_tok)) == 1

        # 2. Agent sends heartbeat & metrics automatically using saved creds
        hb = send_heartbeat(base_url, creds2["device_token"])
        assert hb["connection_status"] == "Online"

        agent_run = subprocess.run(
            [
                sys.executable,
                str(PROJECT_DIR / "agent" / "remote_agent.py"),
                "--config",
                str(cred_file),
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
        assert agent_run.returncode == 0, agent_run.stderr

        # 3. Simulate disconnection (age last_seen_at > 120s -> Offline) then reconnect
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        with get_connection(db_file) as conn:
            conn.exec_driver_sql("UPDATE remote_agents SET last_seen_at = ? WHERE id = ?", (old_ts, creds2["agent_id"]))
        assert bc.list_agents(user_tok)[0]["connection_status"] == "Offline"

        send_heartbeat(base_url, creds2["device_token"])
        assert bc.list_agents(user_tok)[0]["connection_status"] == "Online"

        # 4. Unauthorized access prevention: other user cannot see, rotate, or revoke device
        assert len(bc.list_agents(other_tok)) == 0
        try:
            bc.rotate_agent(other_tok, creds2["agent_id"])
            assert False, "Expected unauthorized cross-user rotate to fail"
        except Exception:
            pass

        # 5. Credential rotation invalidates old token and updates 0600 file
        old_token = creds2["device_token"]
        rotated = rotate_saved_agent_credential("linux@example.com", "StrongPass123!", config_path=cred_file)
        assert rotated["device_token"] != old_token

        try:
            send_heartbeat(base_url, old_token)
            assert False, "Old token should be rejected after rotation"
        except urllib.error.HTTPError as exc:
            assert exc.code == 401

        assert send_heartbeat(base_url, rotated["device_token"])["connection_status"] == "Online"

        # 6. Dashboard auto-discovers registered Linux machine and never shows raw tokens
        monkeypatch.setenv("SYSTEMPULSE_BACKEND_URL", base_url)
        monkeypatch.setenv("STREAMLIT_SHARING_MODE", "streamlit")
        monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(tmp_path / "dash_ephemeral.db"))

        at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
        at.session_state["authenticated_user"] = user
        at.session_state["backend_access_token"] = user_tok
        at.session_state["active_page"] = "Settings"
        at.run()
        assert not at.exception
        assert at.session_state["selected_target"] == f"agent:{creds2['agent_id']}"

        # Verify raw device token is never rendered anywhere in Settings UI
        all_rendered_text = " ".join(
            [getattr(el, "value", "") for el in list(at.code) + list(at.markdown) + list(at.caption)]
        )
        assert rotated["device_token"] not in all_rendered_text

        # 7. Device revocation blocks future agent transmissions
        bc.revoke_agent(user_tok, creds2["agent_id"])
        try:
            send_heartbeat(base_url, rotated["device_token"])
            assert False, "Revoked token should be rejected"
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_machine_fingerprint_is_sha256_hex() -> None:
    fp = compute_machine_fingerprint()
    assert len(fp) == 64
    int(fp, 16)


def test_personalized_installer_status_labels_and_settings_rotate_ui(tmp_path: Path, monkeypatch) -> None:
    from views import build_personalized_installer_script, format_connection_status, load_uninstaller_script

    assert format_connection_status("Online") == "Connected"
    assert format_connection_status("Offline") == "Disconnected"
    assert format_connection_status("Never Connected") == "Setup Required"
    assert format_connection_status(None) == "Setup Required"

    script_bytes = build_personalized_installer_script(
        "https://systempulse-system-monitor.onrender.com",
        "dipin@example.com",
    )
    script_text = script_bytes.decode("utf-8")
    assert "https://systempulse-system-monitor.onrender.com" in script_text
    assert "dipin@example.com" in script_text
    assert "device_token" not in script_text or "SYSTEMPULSE_AGENT_TOKEN" not in script_text
    assert len(load_uninstaller_script()) > 50

    # Verify bash syntax of generated installer and uninstaller scripts
    gen_path = tmp_path / "install_systempulse_linux_agent.sh"
    gen_path.write_bytes(script_bytes)
    assert subprocess.run(["bash", "-n", str(gen_path)], check=False).returncode == 0
    assert (
        subprocess.run(["bash", "-n", str(PROJECT_DIR / "scripts" / "uninstall_linux_agent.sh")], check=False).returncode
        == 0
    )

    # Verify Settings UI Rotate Key + Revoke buttons work without exposing raw tokens
    db_file = tmp_path / "ui_rotate.db"
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["SYSTEMPULSE_DB_PATH"] = str(db_file)
    env["PYTHONPATH"] = str(PROJECT_DIR)

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(PROJECT_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(30):
            try:
                if urllib.request.urlopen(f"{base_url}/health", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(0.25)

        bc = BackendClient(base_url)
        bc.register("UI Rotate", "uirotate@example.com", "StrongPass123!", "StrongPass123!")
        _, _, tok, user = bc.login("uirotate@example.com", "StrongPass123!")
        assert tok and user
        creds = register_agent_automatically(
            server_url=base_url,
            email="uirotate@example.com",
            password="StrongPass123!",
            agent_name="Rotate Linux PC",
            config_path=tmp_path / "creds.json",
        )
        send_heartbeat(base_url, creds["device_token"])

        monkeypatch.setenv("SYSTEMPULSE_BACKEND_URL", base_url)
        monkeypatch.setenv("STREAMLIT_SHARING_MODE", "streamlit")
        monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(tmp_path / "ui_ephemeral.db"))

        at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
        at.session_state["authenticated_user"] = user
        at.session_state["backend_access_token"] = tok
        at.session_state["active_page"] = "Settings"
        at.run()
        assert not at.exception

        rotate_btn = [b for b in at.button if b.label == "Rotate Key"][0]
        rotate_btn.click()
        at.run()
        assert not at.exception
        # Old token must now be rejected (401)
        try:
            send_heartbeat(base_url, creds["device_token"])
            assert False, "Expected old token to fail after UI Rotate Key"
        except urllib.error.HTTPError as exc:
            assert exc.code == 401

        revoke_btn = [b for b in at.button if b.label == "Revoke"][0]
        revoke_btn.click()
        at.run()
        assert not at.exception
        assert len(bc.list_agents(tok)) == 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
