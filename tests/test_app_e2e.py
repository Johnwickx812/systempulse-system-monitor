"""End-to-end Streamlit AppTest verification for SystemPulse UI flows."""

from __future__ import annotations

import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))


def test_streamlit_auth_navigation_and_logout(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "e2e_ui.db"
    monkeypatch.setenv("SYSTEMPULSE_DB_PATH", str(db_file))

    import database

    database.init_db()

    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
    at.run()
    assert not at.exception

    # Unauthenticated view must not show sidebar navigation
    assert len(at.sidebar) == 0

    # Fill out registration form (text_input indices: 0=login email, 1=login pw, 2=full_name, 3=reg_email, 4=reg_pw, 5=confirm_pw)
    at.text_input[2].set_value("UI Tester")
    at.text_input[3].set_value("uitester@example.com")
    at.text_input[4].set_value("StrongPass123!")
    at.text_input[5].set_value("StrongPass123!")
    at.button[1].click()  # Create Account form submit
    at.run()
    assert not at.exception
    assert any("registered successfully" in s.value.lower() for s in at.success)

    # Incorrect login must be rejected
    at.text_input[0].set_value("uitester@example.com")
    at.text_input[1].set_value("WrongPassword!")
    at.button[0].click()  # Log In form submit
    at.run()
    assert not at.exception
    assert any("invalid" in e.value.lower() for e in at.error)

    # Correct login succeeds and lands on Dashboard
    at.text_input[0].set_value("uitester@example.com")
    at.text_input[1].set_value("StrongPass123!")
    at.button[0].click()
    at.run()
    assert not at.exception
    assert "authenticated_user" in at.session_state

    # Navigate across all pages via sidebar radio
    nav_options = [
        "Dashboard",
        "System Information",
        "Resource Monitoring",
        "Processes",
        "Services",
        "System Logs",
        "Alert History",
        "Settings",
    ]
    for page in nav_options:
        at.sidebar.radio[0].set_value(page)
        at.run()
        assert not at.exception, f"Exception rendering {page}: {at.exception}"

    # Verify logout clears session state and returns to auth screen
    logout_btn = [b for b in at.sidebar.button if b.label == "Log Out"][0]
    logout_btn.click()
    at.run()
    assert not at.exception
    assert "authenticated_user" not in at.session_state
    assert len(at.sidebar) == 0
