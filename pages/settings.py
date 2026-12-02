"""Settings page for alert thresholds, refresh rate, services, retention, and CSV exports."""

from __future__ import annotations

from typing import Any

import streamlit as st

from config import MAX_REFRESH_INTERVAL_SEC, MIN_REFRESH_INTERVAL_SEC
from database import (
    cleanup_old_records,
    get_alert_history,
    get_metrics_history,
    update_monitoring_config,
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
            update_monitoring_config(
                user["id"],
                {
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
                },
            )
            st.success("Monitoring settings saved to SQLite.")
            st.rerun()

    st.divider()
    st.markdown("#### Database Maintenance")
    if st.button("Clean Up Expired Historical Records Now"):
        deleted = cleanup_old_records(user["id"], int(cfg["retention_days"]))
        st.success(
            f"Cleanup complete (older than {cfg['retention_days']} days): "
            f"{deleted['system_metrics']} metric rows, "
            f"{deleted['service_status']} service rows, "
            f"{deleted['alert_history']} alert rows removed."
        )

    st.divider()
    st.markdown("#### Download Historical CSV Reports")
    metrics = get_metrics_history(user["id"], device_id=device_id, hours=None, limit=5000)
    alerts = get_alert_history(user["id"], device_id=device_id, limit=5000)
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
