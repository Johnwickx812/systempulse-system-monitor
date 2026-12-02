"""Main Dashboard overview page for SystemPulse."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from alerts import HEALTH_SCORING_DOCUMENTATION
from database import format_utc_to_local
from views import (
    build_usage_line_chart,
    fetch_context_alerts,
    fetch_context_metrics,
    format_connection_status,
    render_metric_card,
    render_status_badge,
    show_dataframe,
    show_plotly,
)


def render(context: dict[str, Any]) -> None:
    """Render the main SystemPulse monitoring dashboard."""
    user = context["user"]
    device_info = context["device_info"]
    device_id = context["device_id"]
    snapshot = context["snapshot"]
    services = context["services"]
    health = context["health"]
    config = context["config"]

    # Top header summary with visible Monitoring Target Indicator
    target_type = context["target_type"]
    env_info = device_info.get("environment") or {}
    env_label = env_info.get("environment_label", target_type)

    col_info, col_status = st.columns([3, 1.3])
    with col_info:
        st.markdown(
            f"### {device_info['hostname']} &nbsp; {render_status_badge(target_type)}",
            unsafe_allow_html=True,
        )
        st.caption(
            f"Target Environment: **{env_label}** | "
            f"OS: **{device_info['os_version']}** | "
            f"Last updated: **{format_utc_to_local(snapshot['recorded_at'])}**"
        )
    with col_status:
        st.markdown(
            f"""
            <div class="sp-card" style="text-align:center;">
                <div class="sp-card-label">Overall System Health</div>
                <div style="margin:6px 0;">{render_status_badge(health['overall_status'])}</div>
                <div class="sp-card-sub">Heuristic Score: <b>{health['health_score']}/100</b></div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    if context.get("is_remote"):
        conn_stat = format_connection_status(context.get("remote_connection_status"))
        msg_text = (
            f"Viewing **Connected Remote Device** (`{context.get('remote_agent_name')}`) — "
            f"Status: **{conn_stat}** "
            f"(last update: {format_utc_to_local(context.get('remote_last_seen_at'))})."
        )
        if conn_stat == "Disconnected":
            st.warning(msg_text + " Waiting for the Linux agent to reconnect automatically.")
        else:
            st.info(msg_text)
    elif env_info.get("is_cloud"):
        st.info(env_info.get("explanation", "Monitoring the cloud host running SystemPulse."))

    if health["reasons"]:
        st.warning("Attention needed: " + " • ".join(health["reasons"]))

    # Four primary metric cards
    cpu = snapshot["cpu"]
    ram = snapshot["ram"]
    disk = snapshot["disk"]
    net = snapshot["network"]

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        cpu_val = f"{cpu['usage_percent']:.1f}%" if cpu.get("usage_percent") is not None else "Not available"
        render_metric_card(
            "CPU Usage",
            cpu_val,
            f"{cpu.get('logical_cores', 0)} logical cores ({cpu.get('physical_cores', 0)} physical)",
            status=cpu["status"],
        )
    with c2:
        ram_val = f"{ram['percent']:.1f}%" if ram.get("percent") is not None else "Not available"
        render_metric_card(
            "RAM Usage",
            ram_val,
            f"{ram['used_formatted']} / {ram['total_formatted']}",
            status=ram["status"],
        )
    with c3:
        disk_pct = f"{disk['max_percent']:.1f}%" if disk.get("max_percent") is not None else "Not available"
        render_metric_card(
            "Disk Usage (Max)",
            disk_pct,
            f"{len(disk['partitions'])} partition(s) monitored",
            status=disk["status"],
        )
    with c4:
        if net.get("available") is False:
            speed_line = "Not available"
            net_sub = "Network counters restricted in this environment"
        else:
            speed_line = (
                f"↓ {net['download_formatted']} | ↑ {net['upload_formatted']}"
                if net["speed_ready"]
                else "Capturing baseline speed..."
            )
            net_sub = f"Total: ↓ {net['bytes_recv_formatted']} / ↑ {net['bytes_sent_formatted']}"
        render_metric_card(
            "Network Activity",
            speed_line,
            net_sub,
        )

    # Historical CPU and RAM charts
    history = fetch_context_metrics(context, hours=24, limit=300)

    chart_col1, chart_col2 = st.columns(2)
    with chart_col1:
        if history:
            fig_cpu = build_usage_line_chart(
                history,
                field="cpu_percent",
                title="CPU Usage Over Time (Last 24h)",
                line_color="#38BDF8",
                warning_threshold=config["cpu_warning"],
                critical_threshold=config["cpu_critical"],
            )
            show_plotly(fig_cpu)
        else:
            st.info("CPU history will appear as samples are recorded.")

    with chart_col2:
        if history:
            fig_ram = build_usage_line_chart(
                history,
                field="ram_percent",
                title="RAM Usage Over Time (Last 24h)",
                line_color="#A78BFA",
                warning_threshold=config["ram_warning"],
                critical_threshold=config["ram_critical"],
            )
            show_plotly(fig_ram)
        else:
            st.info("RAM history will appear as samples are recorded.")

    # Disk partition usage & Service status
    mid_col1, mid_col2 = st.columns([1.4, 1])
    with mid_col1:
        st.markdown("#### Disk Partition Usage")
        if disk["partitions"]:
            part_df = pd.DataFrame(
                [
                    {
                        "Mount": p["mountpoint"],
                        "Filesystem": p["fstype"],
                        "Used": p["used_formatted"],
                        "Free": p["free_formatted"],
                        "Total": p["total_formatted"],
                        "Usage %": p["percent"],
                        "Status": p["status"],
                    }
                    for p in disk["partitions"]
                ]
            )
            show_dataframe(part_df)

            fig_disk = go.Figure(
                go.Bar(
                    x=[p["percent"] for p in disk["partitions"]],
                    y=[p["mountpoint"] for p in disk["partitions"]],
                    orientation="h",
                    marker_color=[
                        "#EF4444"
                        if p["status"] == "CRITICAL"
                        else "#F59E0B"
                        if p["status"] == "WARNING"
                        else "#10B981"
                        for p in disk["partitions"]
                    ],
                    text=[f"{p['percent']:.1f}%" for p in disk["partitions"]],
                    textposition="auto",
                )
            )
            fig_disk.update_layout(
                template="plotly_dark",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(15, 23, 42, 0.6)",
                height=max(180, 50 * len(disk["partitions"]) + 60),
                margin={"l": 10, "r": 10, "t": 10, "b": 20},
                xaxis={"range": [0, 105], "title": "Used (%)"},
            )
            show_plotly(fig_disk)
        else:
            st.warning("No accessible disk partitions detected.")

    with mid_col2:
        st.markdown("#### Service Status")
        if services:
            for svc in services:
                st.markdown(
                    f"""
                    <div class="sp-card" style="padding:10px 14px;display:flex;justify-content:space-between;align-items:center;">
                        <div>
                            <div style="font-weight:600;color:#F8FAFC;">{svc['name']}</div>
                            <div style="font-size:0.78rem;color:#94A3B8;">Unit: {svc['unit_checked']}</div>
                        </div>
                        <div>{render_status_badge(svc['status'])}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
        else:
            st.info("No services configured. Add services in Settings.")

    # Top Processes & Recent Alerts
    bot_col1, bot_col2 = st.columns(2)
    with bot_col1:
        st.markdown("#### Top Processes")
        top_procs = context["processes"]
        tab_cpu, tab_ram = st.tabs(["Top CPU", "Top RAM"])
        with tab_cpu:
            if top_procs["top_cpu"]:
                show_dataframe(
                    pd.DataFrame(
                        [
                            {
                                "PID": p["pid"],
                                "Name": p["name"],
                                "CPU %": p["cpu_percent"],
                                "RAM %": p["memory_percent"],
                                "Status": p["status"],
                            }
                            for p in top_procs["top_cpu"][:5]
                        ]
                    )
                )
            else:
                st.info("No process data available.")
        with tab_ram:
            if top_procs["top_ram"]:
                show_dataframe(
                    pd.DataFrame(
                        [
                            {
                                "PID": p["pid"],
                                "Name": p["name"],
                                "RAM %": p["memory_percent"],
                                "RSS": p["memory_rss"],
                                "Status": p["status"],
                            }
                            for p in top_procs["top_ram"][:5]
                        ]
                    )
                )
            else:
                st.info("No process data available.")

    with bot_col2:
        st.markdown("#### Recent Alerts")
        recent_alerts = fetch_context_alerts(context, limit=8)
        if recent_alerts:
            alert_df = pd.DataFrame(
                [
                    {
                        "Time (Local)": format_utc_to_local(a["created_at"]),
                        "Target": a["metric_or_service"],
                        "Value": a["actual_value"],
                        "Severity": a["severity"],
                    }
                    for a in recent_alerts
                ]
            )
            show_dataframe(alert_df)
        else:
            st.success("No alerts recorded yet for this device.")

    # System Information Summary
    st.markdown("#### System Information Summary")
    summary_cols = st.columns(4)
    summary_items = [
        ("Manufacturer / Model", f"{device_info['manufacturer']} — {device_info['model']}"),
        ("OS Username / App Account", f"OS: {device_info['os_username']} | App: {user['full_name']}"),
        ("Admin / Root Process", "Yes (Elevated)" if device_info["is_admin"] else "No (Standard User)"),
        ("System Uptime", f"{device_info['uptime_formatted']} (Boot: {device_info['boot_time_local']})"),
    ]
    for idx, (label, val) in enumerate(summary_items):
        with summary_cols[idx]:
            render_metric_card(label, "", val)

    st.caption(f"Health score note: {HEALTH_SCORING_DOCUMENTATION}")
