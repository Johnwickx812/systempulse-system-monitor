"""Settings page for alert thresholds, refresh rate, services, retention, and CSV exports."""

from __future__ import annotations

from typing import Any

import streamlit as st

from config import MAX_REFRESH_INTERVAL_SEC, MIN_REFRESH_INTERVAL_SEC, get_backend_url
from database import (
    cleanup_old_records,
    format_utc_to_local,
    list_remote_agents,
    revoke_remote_agent,
    rotate_remote_agent_token,
    update_monitoring_config,
)
from views import (
    fetch_context_alerts,
    fetch_context_metrics,
    format_connection_status,
    render_linux_enrollment_card,
    render_status_badge,
)
from reports import (
    export_alerts_csv,
    export_cpu_csv,
    export_disk_csv,
    export_network_csv,
    export_ram_csv,
    generate_report_filename,
)
from services import validate_service_name


def render(context: dict[str, Any]) -> None:
    """Render monitoring configuration, retention management, and report exports."""
    user = context["user"]
    device_id = context["device_id"]
    device_info = context["device_info"]
    cfg = context["config"]

    st.subheader("Settings & Reports")

    with st.form("monitoring_settings_form"):
        st.markdown("#### Alert Thresholds (%)")
        t1, t2 = st.columns(2)
        with t1:
            cpu_warn = st.number_input("CPU Warning (%)", 1.0, 99.0, float(cfg["cpu_warning"]), step=1.0)
            ram_warn = st.number_input("RAM Warning (%)", 1.0, 99.0, float(cfg["ram_warning"]), step=1.0)
            disk_warn = st.number_input("Disk Warning (%)", 1.0, 99.0, float(cfg["disk_warning"]), step=1.0)
        with t2:
            cpu_crit = st.number_input("CPU Critical (%)", 2.0, 100.0, float(cfg["cpu_critical"]), step=1.0)
            ram_crit = st.number_input("RAM Critical (%)", 2.0, 100.0, float(cfg["ram_critical"]), step=1.0)
            disk_crit = st.number_input("Disk Critical (%)", 2.0, 100.0, float(cfg["disk_critical"]), step=1.0)

        st.markdown("#### Refresh & Historical Storage")
        r1, r2, r3 = st.columns(3)
        with r1:
            auto_refresh = st.checkbox("Enable automatic dashboard refresh", value=bool(cfg.get("auto_refresh", False)))
        with r2:
            refresh_interval = st.number_input(
                "Refresh / save interval (seconds)",
                min_value=MIN_REFRESH_INTERVAL_SEC,
                max_value=MAX_REFRESH_INTERVAL_SEC,
                value=int(cfg["refresh_interval_sec"]),
                step=5,
            )
        with r3:
            retention_days = st.number_input(
                "Data retention (days)",
                min_value=1,
                max_value=365,
                value=int(cfg["retention_days"]),
                step=1,
            )

        st.markdown("#### Monitored Services")
        services_str = st.text_input(
            "Comma-separated service names",
            value=", ".join(cfg.get("monitored_services", [])),
            help="Linux examples: ssh, cron, nginx, mysql | Windows examples: W32Time, Dnscache, Spooler, WinDefend",
        )

        submitted = st.form_submit_button("Save Settings", type="primary")

    if submitted:
        errors: list[str] = []
        if cpu_warn >= cpu_crit:
            errors.append("CPU Warning threshold must be lower than CPU Critical threshold.")
        if ram_warn >= ram_crit:
            errors.append("RAM Warning threshold must be lower than RAM Critical threshold.")
        if disk_warn >= disk_crit:
            errors.append("Disk Warning threshold must be lower than Disk Critical threshold.")

        parsed_services = [s.strip() for s in services_str.split(",") if s.strip()]
        invalid_services = [s for s in parsed_services if not validate_service_name(s)]
        if invalid_services:
            errors.append(
                f"Invalid service name(s): {', '.join(invalid_services)}. "
                "Only letters, numbers, dots, underscores, @, and hyphens are allowed."
            )

        if errors:
            for err in errors:
                st.error(err)
        else:
            payload = {
                "cpu_warning": cpu_warn,
                "cpu_critical": cpu_crit,
                "ram_warning": ram_warn,
                "ram_critical": ram_crit,
                "disk_warning": disk_warn,
                "disk_critical": disk_crit,
                "refresh_interval_sec": int(refresh_interval),
                "auto_refresh": auto_refresh,
                "retention_days": int(retention_days),
                "monitored_services": parsed_services,
            }
            backend_client = context.get("backend_client")
            backend_token = context.get("backend_token")
            if backend_client and backend_token:
                backend_client.update_config(backend_token, payload)
                st.success("Monitoring settings saved to Backend API.")
            else:
                update_monitoring_config(user["id"], payload)
                st.success("Monitoring settings saved to SQLite.")
            st.rerun()

    backend_client = context.get("backend_client")
    backend_token = context.get("backend_token")
    backend_url = get_backend_url() or "https://your-backend-host.example.com"

    st.divider()
    st.markdown("#### Remote Monitoring Devices (Linux)")
    render_linux_enrollment_card(backend_url, user["email"], key_prefix="settings")

    st.markdown("##### Registered Devices")
    agents = backend_client.list_agents(backend_token) if (backend_client and backend_token) else list_remote_agents(user["id"])
    if agents:
        for ag in agents:
            ui_status = format_connection_status(ag.get("connection_status"))
            col_a, col_b, col_c, col_d = st.columns([2.4, 1.2, 1.1, 0.9])
            with col_a:
                host_txt = f"{ag['hostname']} ({ag['os_name']})" if ag.get("hostname") else "Awaiting initial check-in"
                st.markdown(f"**{ag['agent_name']}** — {host_txt}")
                st.caption(
                    f"Credential ID: `{ag['token_prefix']}...` | "
                    f"Last update: {format_utc_to_local(ag.get('last_seen_at'))}"
                )
            with col_b:
                st.markdown(render_status_badge(ui_status), unsafe_allow_html=True)
            with col_c:
                if st.button("Rotate Key", key=f"rotate_agent_{ag['id']}"):
                    if backend_client and backend_token:
                        backend_client.rotate_agent(backend_token, ag["id"])
                    else:
                        rotate_remote_agent_token(user["id"], ag["id"])
                    st.session_state["rotated_notice"] = (
                        f"Credential rotated for '{ag['agent_name']}'. The previous credential is "
                        "now invalid (raw tokens are never displayed here). Run `python3 "
                        "~/.local/share/systempulse-agent/agent/remote_agent.py --rotate && "
                        "systemctl --user restart systempulse-agent` on that Linux machine."
                    )
                    st.rerun()
            with col_d:
                if st.button("Revoke", key=f"revoke_agent_{ag['id']}"):
                    if backend_client and backend_token:
                        backend_client.revoke_agent(backend_token, ag["id"])
                    else:
                        revoke_remote_agent(user["id"], ag["id"])
                    if st.session_state.get("selected_target") == f"agent:{ag['id']}":
                        st.session_state.pop("selected_target", None)
                    st.rerun()

        if st.session_state.get("rotated_notice"):
            st.info(st.session_state.pop("rotated_notice"))
    else:
        st.info("No Linux devices registered yet. Status: **Setup Required**.")

    st.caption(
        "To uninstall the agent from a Linux computer anytime: "
        "`bash ~/.local/share/systempulse-agent/scripts/uninstall_linux_agent.sh`"
    )

    st.divider()
    st.markdown("#### Database Maintenance")
    if st.button("Clean Up Expired Historical Records Now"):
        if backend_client and backend_token:
            res = backend_client.cleanup_retention(backend_token)
            deleted = res["deleted"]
        else:
            deleted = cleanup_old_records(user["id"], int(cfg["retention_days"]))
        st.success(
            f"Cleanup complete (older than {cfg['retention_days']} days): "
            f"{deleted['system_metrics']} metric rows, "
            f"{deleted['service_status']} service rows, "
            f"{deleted['alert_history']} alert rows removed."
        )

    st.divider()
    st.markdown("#### Download Historical CSV Reports")
    if device_id is None:
        st.info("Connect your Linux device to export device metric and alert reports.")
        return
    metrics = fetch_context_metrics(context, hours=None, limit=5000)
    alerts = fetch_context_alerts(context, limit=5000)
    hostname = device_info["hostname"]

    if not metrics and not alerts:
        st.info("No stored historical records available to export yet.")
        return

    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        st.download_button(
            "CPU CSV",
            data=export_cpu_csv(metrics),
            file_name=generate_report_filename("cpu", hostname),
            mime="text/csv",
            disabled=not bool(metrics),
        )
    with c2:
        st.download_button(
            "RAM CSV",
            data=export_ram_csv(metrics),
            file_name=generate_report_filename("ram", hostname),
            mime="text/csv",
            disabled=not bool(metrics),
        )
    with c3:
        st.download_button(
            "Disk CSV",
            data=export_disk_csv(metrics),
            file_name=generate_report_filename("disk", hostname),
            mime="text/csv",
            disabled=not bool(metrics),
        )
    with c4:
        st.download_button(
            "Network CSV",
            data=export_network_csv(metrics),
            file_name=generate_report_filename("network", hostname),
            mime="text/csv",
            disabled=not bool(metrics),
        )
    with c5:
        st.download_button(
            "Alerts CSV",
            data=export_alerts_csv(alerts),
            file_name=generate_report_filename("alerts", hostname),
            mime="text/csv",
            disabled=not bool(alerts),
        )
