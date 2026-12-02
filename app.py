"""SystemPulse — Cross-Platform Dual-Mode System Health Monitoring Dashboard.

Supports:
  - Mode 1 (Local Monitoring): Direct monitoring on Ubuntu/Windows with local SQLite.
  - Mode 2 (Remote Monitoring): Connects via HTTPS to the SystemPulse FastAPI Backend
    to manage and view registered Ubuntu/Windows remote agents (including from Streamlit Cloud).
  - Mode 3 (Cloud Host Monitoring): When running on Streamlit Cloud with no remote device
    connected/selected, clearly labels and monitors the Cloud Host itself.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import streamlit as st

from alerts import compute_overall_health, evaluate_and_record_alerts
from auth import authenticate_user, register_user
from backend_client import BackendAPIError, BackendClient
from config import (
    APP_NAME,
    APP_SUBTITLE,
    NAV_PAGES,
    TARGET_CLOUD,
    TARGET_LOCAL,
    TARGET_REMOTE,
    get_backend_url,
)
from database import (
    DatabaseError,
    cleanup_old_records,
    get_latest_metric_timestamp,
    get_monitoring_config,
    get_remote_agent_snapshot,
    init_db,
    insert_service_statuses,
    insert_system_metric,
    list_remote_agents,
    upsert_device,
)
from device_info import collect_device_info, detect_execution_environment
from monitor import collect_system_snapshot, collect_top_processes
from pages import (
    alert_history,
    dashboard,
    inject_custom_css,
    processes,
    render_status_badge,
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


def _get_backend_client() -> BackendClient | None:
    """Instantiate BackendClient if SYSTEMPULSE_BACKEND_URL is configured."""
    url = get_backend_url()
    if not url:
        return None
    try:
        return BackendClient(url)
    except BackendAPIError as exc:
        st.error(f"Invalid backend URL configuration: {exc}")
        return None


def _clear_session_auth() -> None:
    """Clear authentication and cached monitoring state on logout."""
    for key in (
        "authenticated_user",
        "backend_access_token",
        "device_id",
        "prev_net_reading",
        "active_page",
        "retention_checked_for_user",
        "selected_target",
        "newly_created_agent_token",
    ):
        st.session_state.pop(key, None)


def _render_auth_screen(backend_client: BackendClient | None) -> None:
    """Render the login and registration interface for unauthenticated users."""
    _, center_col, _ = st.columns([1, 1.4, 1])
    with center_col:
        st.markdown(f"# {APP_NAME}")
        st.caption(APP_SUBTITLE)
        if backend_client is not None:
            st.info(
                "Connected to Remote Backend API. Sign in or create an account to manage "
                "registered remote devices and view monitoring telemetry."
            )
        else:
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
                if backend_client is not None:
                    ok, msg, access_token, user = backend_client.login(email=email, password=password)
                    if ok and user is not None and access_token:
                        st.session_state["authenticated_user"] = user
                        st.session_state["backend_access_token"] = access_token
                        st.session_state["active_page"] = "Dashboard"
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)
                else:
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
                if backend_client is not None:
                    ok, msg = backend_client.register(
                        full_name=full_name,
                        email=reg_email,
                        password=reg_password,
                        confirm_password=confirm_password,
                    )
                else:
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
    config: dict[str, Any],
    backend_client: BackendClient | None = None,
    backend_token: str | None = None,
    selected_target: str = "host",
    force_db_write: bool = False,
) -> dict[str, Any]:
    """Collect host data or load a connected remote device snapshot."""
    if selected_target.startswith("agent:"):
        try:
            agent_id = int(selected_target.split(":", 1)[1])
        except ValueError:
            agent_id = -1

        remote_data = None
        if agent_id > 0:
            if backend_client and backend_token:
                remote_data = backend_client.get_agent_snapshot(backend_token, agent_id)
            else:
                remote_data = get_remote_agent_snapshot(user["id"], agent_id)

        if remote_data is not None:
            return {
                "user": user,
                "device_id": remote_data["device_id"],
                "device_info": remote_data["device_info"],
                "config": config,
                "snapshot": remote_data["snapshot"],
                "services": remote_data["services"],
                "health": remote_data["health"],
                "processes": remote_data["processes"],
                "target_type": TARGET_REMOTE,
                "is_remote": True,
                "remote_agent_name": remote_data["agent_name"],
                "remote_connection_status": remote_data["connection_status"],
                "remote_last_seen_at": remote_data["last_seen_at"],
                "backend_client": backend_client,
                "backend_token": backend_token,
            }

    dev_info = collect_device_info()
    # In Remote Backend Mode while viewing Cloud Host, keep host samples in local SQLite (ephemeral)
    local_user_id = user["id"] if not backend_client else 1
    if backend_client:
        # Ensure local ephemeral SQLite has a placeholder host owner only if needed for local charts
        from database import get_user_by_id, create_user

        if get_user_by_id(user["id"]) is None:
            try:
                create_user(user["full_name"], user["email"], "backend-managed", "00" * 16)
            except DatabaseError:
                pass
        existing_local = get_user_by_id(user["id"])
        local_user_id = existing_local["id"] if existing_local else 1

    device_id = upsert_device(local_user_id, dev_info)
    st.session_state["device_id"] = device_id

    if st.session_state.get("retention_checked_for_user") != local_user_id:
        cleanup_old_records(local_user_id, int(config["retention_days"]))
        st.session_state["retention_checked_for_user"] = local_user_id

    prev_net = st.session_state.get("prev_net_reading")
    snapshot = collect_system_snapshot(thresholds=config, previous_net_reading=prev_net)
    st.session_state["prev_net_reading"] = snapshot["network"]["reading_marker"]

    svc_results = check_services(config.get("monitored_services", []))
    health = compute_overall_health(snapshot, svc_results)

    interval_sec = int(config["refresh_interval_sec"])
    last_saved = get_latest_metric_timestamp(local_user_id, device_id)
    now_utc = datetime.now(timezone.utc)
    should_save = force_db_write or last_saved is None or (now_utc - last_saved).total_seconds() >= interval_sec

    if should_save:
        insert_system_metric(
            local_user_id,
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
            local_user_id,
            device_id,
            svc_results,
            recorded_at=snapshot["recorded_at"],
        )
        evaluate_and_record_alerts(
            user_id=local_user_id,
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
    env_info = dev_info.get("environment") or {}
    target_type = env_info.get("target_type", TARGET_LOCAL)

    return {
        "user": {"id": local_user_id, **{k: v for k, v in user.items() if k != "id"}},
        "device_id": device_id,
        "device_info": dev_info,
        "config": config,
        "snapshot": snapshot,
        "services": svc_results,
        "health": health,
        "processes": proc_data,
        "target_type": target_type,
        "is_remote": False,
        "backend_client": backend_client,
        "backend_token": backend_token,
    }


def _render_authenticated_app(
    user: dict[str, Any],
    backend_client: BackendClient | None,
    backend_token: str | None,
) -> None:
    """Render sidebar navigation and the selected authenticated page."""
    try:
        if backend_client and backend_token:
            config = backend_client.get_config(backend_token)
            all_agents = backend_client.list_agents(backend_token)
        else:
            config = get_monitoring_config(user["id"])
            all_agents = list_remote_agents(user["id"])
    except BackendAPIError as exc:
        if exc.status_code == 401:
            st.warning("Your session has expired. Please log in again.")
            _clear_session_auth()
            st.rerun()
        st.error(f"Backend communication error: {exc}")
        st.stop()

    host_env = detect_execution_environment()
    host_target_type = host_env.get("target_type", TARGET_LOCAL)
    connected_agents = [ag for ag in all_agents if ag.get("last_seen_at")]

    target_options: list[tuple[str, str]] = [("host", f"This Host ({host_target_type})")]
    for ag in connected_agents:
        host_label = ag.get("hostname") or ag["agent_name"]
        target_options.append((f"agent:{ag['id']}", f"Remote: {host_label} ({ag['connection_status']})"))

    option_keys = [opt[0] for opt in target_options]
    option_labels = {opt[0]: opt[1] for opt in target_options}

    if "selected_target" not in st.session_state:
        if host_target_type == TARGET_CLOUD and connected_agents:
            st.session_state["selected_target"] = f"agent:{connected_agents[0]['id']}"
        else:
            st.session_state["selected_target"] = "host"

    current_target = st.session_state["selected_target"]
    if current_target not in option_keys:
        current_target = "host"
        st.session_state["selected_target"] = "host"

    active_badge = TARGET_REMOTE if current_target.startswith("agent:") else host_target_type

    with st.sidebar:
        st.markdown(f"## {APP_NAME}")
        st.caption(APP_SUBTITLE)
        st.markdown(
            f"Monitoring Target: {render_status_badge(active_badge)}",
            unsafe_allow_html=True,
        )

        if len(target_options) > 1:
            selected_target = st.selectbox(
                "Switch Target",
                options=option_keys,
                index=option_keys.index(current_target),
                format_func=lambda k: option_labels[k],
            )
            st.session_state["selected_target"] = selected_target
        else:
            selected_target = "host"

        if host_target_type == TARGET_CLOUD and not selected_target.startswith("agent:"):
            st.caption(f"Host type: **{host_env['environment_label']}**")
            if all_agents and not connected_agents:
                st.caption("Remote device registered — waiting for agent heartbeat.")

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
            if backend_client and backend_token:
                backend_client.logout(backend_token)
            _clear_session_auth()
            st.rerun()

    renderer = PAGE_RENDERERS[selected_page]

    if auto_enabled and selected_page in LIVE_AUTO_REFRESH_PAGES and not refresh_clicked:

        @st.fragment(run_every=interval)
        def _live_fragment() -> None:
            ctx = _collect_and_persist_context(
                user,
                selected_page,
                config=config,
                backend_client=backend_client,
                backend_token=backend_token,
                selected_target=selected_target,
                force_db_write=False,
            )
            renderer(ctx)

        _live_fragment()
    else:
        ctx = _collect_and_persist_context(
            user,
            selected_page,
            config=config,
            backend_client=backend_client,
            backend_token=backend_token,
            selected_target=selected_target,
            force_db_write=refresh_clicked,
        )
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

    backend_client = _get_backend_client()
    user = st.session_state.get("authenticated_user")
    backend_token = st.session_state.get("backend_access_token")

    if not user or (backend_client is not None and not backend_token):
        _render_auth_screen(backend_client)
        return

    _render_authenticated_app(user, backend_client=backend_client, backend_token=backend_token)


if __name__ == "__main__":
    main()
