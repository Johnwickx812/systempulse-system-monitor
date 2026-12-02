"""SystemPulse — Cross-Platform System Health Monitoring Dashboard.

Main Streamlit entrypoint handling authentication, session state, sidebar
navigation, controlled SQLite metric persistence, and optional auto-refresh.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import streamlit as st

from alerts import compute_overall_health, evaluate_and_record_alerts
from auth import authenticate_user, register_user
from config import APP_NAME, APP_SUBTITLE, NAV_PAGES
from database import (
    DatabaseError,
    cleanup_old_records,
    get_latest_metric_timestamp,
    get_monitoring_config,
    init_db,
    insert_service_statuses,
    insert_system_metric,
    upsert_device,
)
from device_info import collect_device_info
from monitor import collect_system_snapshot, collect_top_processes
from pages import (
    alert_history,
    dashboard,
    inject_custom_css,
    processes,
    resource_monitoring,
    services as services_page,
    settings,
    system_information,
    system_logs,
)
from services import check_services

PAGE_RENDERERS = {
    "Dashboard": dashboard.render,
    "System Information": system_information.render,
    "Resource Monitoring": resource_monitoring.render,
    "Processes": processes.render,
    "Services": services_page.render,
    "System Logs": system_logs.render,
    "Alert History": alert_history.render,
    "Settings": settings.render,
}

LIVE_AUTO_REFRESH_PAGES = {"Dashboard", "Resource Monitoring", "Processes", "Services"}


def _clear_session_auth() -> None:
    """Clear authentication and cached monitoring state on logout."""
    for key in (
        "authenticated_user",
        "device_id",
        "prev_net_reading",
        "active_page",
        "retention_checked_for_user",
    ):
        st.session_state.pop(key, None)


def _render_auth_screen() -> None:
    """Render the login and registration interface for unauthenticated users."""
    _, center_col, _ = st.columns([1, 1.4, 1])
    with center_col:
        st.markdown(f"# {APP_NAME}")
        st.caption(APP_SUBTITLE)
        st.info(
            "Sign in or create an account to monitor the host system, view historical "
            "performance charts, inspect service health, and export CSV reports."
        )

        login_tab, register_tab = st.tabs(["Login", "Register"])

        with login_tab:
            with st.form("login_form"):
                email = st.text_input("Email Address", placeholder="you@example.com")
                password = st.text_input("Password", type="password")
                login_submitted = st.form_submit_button("Log In", type="primary")

            if login_submitted:
                ok, msg, user = authenticate_user(email=email, password=password)
                if ok and user is not None:
                    st.session_state["authenticated_user"] = user
                    st.session_state["active_page"] = "Dashboard"
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

        with register_tab:
            with st.form("register_form"):
                full_name = st.text_input("Full Name", placeholder="Alex Morgan")
                reg_email = st.text_input("Email Address", placeholder="alex@example.com")
                reg_password = st.text_input("Password (minimum 8 characters)", type="password")
                confirm_password = st.text_input("Confirm Password", type="password")
                reg_submitted = st.form_submit_button("Create Account", type="primary")

            if reg_submitted:
                ok, msg, _ = register_user(
                    full_name=full_name,
                    email=reg_email,
                    password=reg_password,
                    confirm_password=confirm_password,
                )
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)

        st.caption(
            "Security note: Passwords are salted and hashed with PBKDF2-HMAC-SHA256. "
            "Unauthenticated visitors cannot access monitoring pages or stored history."
        )


def _collect_and_persist_context(
    user: dict[str, Any],
    active_page: str,
    force_db_write: bool = False,
) -> dict[str, Any]:
    """Collect current host data and persist historical metrics at a controlled interval."""
    config = get_monitoring_config(user["id"])
    dev_info = collect_device_info()
    device_id = upsert_device(user["id"], dev_info)
    st.session_state["device_id"] = device_id

    # Run retention cleanup once per login session to keep SQLite size bounded
    if st.session_state.get("retention_checked_for_user") != user["id"]:
        cleanup_old_records(user["id"], int(config["retention_days"]))
        st.session_state["retention_checked_for_user"] = user["id"]

    prev_net = st.session_state.get("prev_net_reading")
    snapshot = collect_system_snapshot(thresholds=config, previous_net_reading=prev_net)
    st.session_state["prev_net_reading"] = snapshot["network"]["reading_marker"]

    svc_results = check_services(config.get("monitored_services", []))
    health = compute_overall_health(snapshot, svc_results)

    # Rate-limit SQLite writes so page clicks/reruns do not flood the database
    interval_sec = int(config["refresh_interval_sec"])
    last_saved = get_latest_metric_timestamp(user["id"], device_id)
    now_utc = datetime.now(timezone.utc)
    should_save = force_db_write or last_saved is None or (now_utc - last_saved).total_seconds() >= interval_sec

    if should_save:
        insert_system_metric(
            user["id"],
            device_id,
            {
                "recorded_at": snapshot["recorded_at"],
                "cpu_percent": snapshot["cpu"]["usage_percent"],
                "ram_percent": snapshot["ram"]["percent"],
                "ram_used_bytes": snapshot["ram"]["used_bytes"],
                "ram_total_bytes": snapshot["ram"]["total_bytes"],
                "disk_percent": snapshot["disk"]["max_percent"],
                "disk_partitions": snapshot["disk"]["partitions"],
                "net_bytes_sent": snapshot["network"]["bytes_sent"],
                "net_bytes_recv": snapshot["network"]["bytes_recv"],
                "net_upload_bps": snapshot["network"]["upload_bps"],
                "net_download_bps": snapshot["network"]["download_bps"],
                "uptime_seconds": snapshot["uptime"]["uptime_seconds"],
                "overall_status": health["overall_status"],
            },
        )
        insert_service_statuses(
            user["id"],
            device_id,
            svc_results,
            recorded_at=snapshot["recorded_at"],
        )
        evaluate_and_record_alerts(
            user_id=user["id"],
            device_id=device_id,
            snapshot=snapshot,
            services=svc_results,
            thresholds=config,
        )

    proc_data = (
        collect_top_processes(limit=10)
        if active_page in ("Dashboard", "Processes")
        else {"total_count": 0, "top_cpu": [], "top_ram": []}
    )

    return {
        "user": user,
        "device_id": device_id,
        "device_info": dev_info,
        "config": config,
        "snapshot": snapshot,
        "services": svc_results,
        "health": health,
        "processes": proc_data,
    }


def _render_authenticated_app(user: dict[str, Any]) -> None:
    """Render sidebar navigation and the selected authenticated page."""
    config = get_monitoring_config(user["id"])

    with st.sidebar:
        st.markdown(f"## {APP_NAME}")
        st.caption(APP_SUBTITLE)
        st.divider()

        current_page = st.session_state.get("active_page", "Dashboard")
        if current_page not in NAV_PAGES:
            current_page = "Dashboard"

        selected_page = st.radio(
            "Navigation",
            NAV_PAGES,
            index=NAV_PAGES.index(current_page),
            label_visibility="collapsed",
        )
        st.session_state["active_page"] = selected_page

        st.divider()
        refresh_clicked = st.button("Refresh Now", type="primary", use_container_width=True)

        auto_enabled = bool(config.get("auto_refresh", False))
        interval = int(config["refresh_interval_sec"])
        if auto_enabled and selected_page in LIVE_AUTO_REFRESH_PAGES:
            st.caption(f"Auto-refresh: **ON** (every {interval}s)")
        elif auto_enabled:
            st.caption("Auto-refresh: **Paused** on static/form view")
        else:
            st.caption("Auto-refresh: **OFF** (configure in Settings)")

        st.divider()
        st.markdown("#### Account Details")
        st.write(f"**{user['full_name']}**")
        st.caption(user["email"])

        if st.button("Log Out", use_container_width=True):
            _clear_session_auth()
            st.rerun()

    renderer = PAGE_RENDERERS[selected_page]

    # Use Streamlit's native timed fragment only on live monitoring pages when enabled
    if auto_enabled and selected_page in LIVE_AUTO_REFRESH_PAGES and not refresh_clicked:

        @st.fragment(run_every=interval)
        def _live_fragment() -> None:
            ctx = _collect_and_persist_context(user, selected_page, force_db_write=False)
            renderer(ctx)

        _live_fragment()
    else:
        ctx = _collect_and_persist_context(user, selected_page, force_db_write=refresh_clicked)
        renderer(ctx)


def main() -> None:
    """Application entrypoint."""
    st.set_page_config(
        page_title=f"{APP_NAME} — System Health Monitor",
        page_icon="🩺",
        layout="wide",
        initial_sidebar_state="auto",
    )
    inject_custom_css()

    try:
        init_db()
    except DatabaseError as exc:
        st.error(f"Database initialization error: {exc}")
        st.stop()

    user = st.session_state.get("authenticated_user")
    if not user:
        _render_auth_screen()
        return

    _render_authenticated_app(user)


if __name__ == "__main__":
    main()
