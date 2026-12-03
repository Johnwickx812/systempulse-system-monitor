"""Detailed CPU, RAM, Disk, and Network monitoring with historical charts and CSV export."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from views import (
    build_network_chart,
    build_usage_line_chart,
    fetch_context_metrics,
    render_metric_card,
    show_dataframe,
    show_plotly,
)
from reports import (
    export_cpu_csv,
    export_disk_csv,
    export_network_csv,
    export_ram_csv,
    generate_report_filename,
)

TIMEFRAME_OPTIONS = {
    "Last 1 Hour": 1,
    "Last 6 Hours": 6,
    "Last 24 Hours": 24,
    "Last 7 Days": 24 * 7,
    "All Stored History": None,
}


def render(context: dict[str, Any]) -> None:
    """Render detailed live metrics, historical charts, and CSV exports."""
    user = context["user"]
    device_id = context["device_id"]
    device_info = context["device_info"]
    snapshot = context["snapshot"]
    config = context["config"]

    st.subheader("Resource Monitoring")

    tf_label = st.selectbox(
        "Historical Chart & Export Timeframe",
        list(TIMEFRAME_OPTIONS.keys()),
        index=2,
    )
    hours = TIMEFRAME_OPTIONS[tf_label]
    history = fetch_context_metrics(context, hours=hours, limit=1000)

    # ---------------- CPU ----------------
    st.markdown("### CPU")
    cpu = snapshot["cpu"]
    c1, c2, c3 = st.columns(3)
    with c1:
        cpu_str = f"{cpu['usage_percent']:.1f}%" if cpu.get("usage_percent") is not None else "Not available"
        render_metric_card(
            "CPU Utilization",
            cpu_str,
            f"Warn {config['cpu_warning']:.0f}% / Crit {config['cpu_critical']:.0f}%",
            status=cpu["status"],
        )
    with c2:
        freq_str = f"{cpu['freq_mhz']:.0f} MHz" if cpu.get("freq_mhz") else "Not available"
        temp_c = cpu.get("temperature_c")
        temp_str = f"{temp_c:.1f} °C" if temp_c is not None else "Not supported"
        render_metric_card(
            "Cores, Frequency & Temp",
            f"{cpu.get('logical_cores', 0)} Logical / {cpu.get('physical_cores', 0)} Physical",
            f"Freq: {freq_str} | CPU Temp: {temp_str}",
        )
    with c3:
        load_str = (
            f"{cpu['load_avg'][0]} / {cpu['load_avg'][1]} / {cpu['load_avg'][2]}"
            if cpu.get("load_avg")
            else "Not available on this OS"
        )
        render_metric_card("Load Average (1m / 5m / 15m)", load_str, "Unix load average")

    if cpu["per_core_percent"]:
        fig_cores = go.Figure(
            go.Bar(
                x=[f"Core {i}" for i in range(len(cpu["per_core_percent"]))],
                y=cpu["per_core_percent"],
                marker_color="#38BDF8",
                text=[f"{v:.0f}%" for v in cpu["per_core_percent"]],
                textposition="auto",
            )
        )
        fig_cores.update_layout(
            title="Per-Core CPU Utilization (%)",
            template="plotly_dark",
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(15, 23, 42, 0.6)",
            height=240,
            margin={"l": 10, "r": 10, "t": 36, "b": 20},
            yaxis={"range": [0, 105], "title": "%"},
        )
        show_plotly(fig_cores)

    if history:
        show_plotly(
            build_usage_line_chart(
                history,
                field="cpu_percent",
                title=f"CPU Usage History ({tf_label})",
                line_color="#38BDF8",
                warning_threshold=config["cpu_warning"],
                critical_threshold=config["cpu_critical"],
            )
        )
    else:
        st.info("No historical CPU samples recorded for this timeframe yet.")

    # ---------------- RAM ----------------
    st.markdown("### RAM & Swap")
    ram = snapshot["ram"]
    r1, r2, r3 = st.columns(3)
    with r1:
        ram_str = f"{ram['percent']:.1f}%" if ram.get("percent") is not None else "Not available"
        render_metric_card(
            "RAM Usage",
            ram_str,
            f"Warn {config['ram_warning']:.0f}% / Crit {config['ram_critical']:.0f}%",
            status=ram["status"],
        )
    with r2:
        render_metric_card(
            "Used / Available",
            ram["used_formatted"],
            f"Available: {ram['available_formatted']} of {ram['total_formatted']}",
        )
    with r3:
        if ram.get("swap_available") is False or ram.get("swap_percent") is None:
            swap_val = "Not available"
            swap_sub = "Swap metrics restricted or unsupported in this environment"
        else:
            swap_val = f"{ram['swap_percent']:.1f}%"
            swap_sub = (
                f"{ram['swap_used_bytes'] / (1024**3):.2f} / {ram['swap_total_bytes'] / (1024**3):.2f} GB"
                if ram["swap_total_bytes"]
                else "No swap configured"
            )
        render_metric_card("Swap Usage", swap_val, swap_sub)

    if history:
        show_plotly(
            build_usage_line_chart(
                history,
                field="ram_percent",
                title=f"RAM Usage History ({tf_label})",
                line_color="#A78BFA",
                warning_threshold=config["ram_warning"],
                critical_threshold=config["ram_critical"],
            )
        )

    # ---------------- Disk ----------------
    st.markdown("### Disk Partitions")
    disk = snapshot["disk"]
    if disk["partitions"]:
        show_dataframe(
            pd.DataFrame(
                [
                    {
                        "Device": p["device"],
                        "Mountpoint": p["mountpoint"],
                        "Type": p["fstype"],
                        "Total": p["total_formatted"],
                        "Used": p["used_formatted"],
                        "Free": p["free_formatted"],
                        "Usage %": p["percent"],
                        "Status": p["status"],
                    }
                    for p in disk["partitions"]
                ]
            )
        )
    if history:
        show_plotly(
            build_usage_line_chart(
                history,
                field="disk_percent",
                title=f"Max Disk Partition Usage History ({tf_label})",
                line_color="#F59E0B",
                warning_threshold=config["disk_warning"],
                critical_threshold=config["disk_critical"],
            )
        )

    # ---------------- Network ----------------
    st.markdown("### Network")
    net = snapshot["network"]
    n1, n2, n3, n4 = st.columns(4)
    with n1:
        render_metric_card("Download Speed", net["download_formatted"], "Calculated from counter deltas")
    with n2:
        render_metric_card("Upload Speed", net["upload_formatted"], "Calculated from counter deltas")
    with n3:
        render_metric_card("Total Received", net["bytes_recv_formatted"], "Since last boot")
    with n4:
        render_metric_card("Total Sent", net["bytes_sent_formatted"], "Since last boot")

    if history:
        show_plotly(build_network_chart(history))

    if net["interfaces"]:
        st.markdown("#### Network Interfaces")
        show_dataframe(
            pd.DataFrame(
                [
                    {
                        "Interface": iface["name"],
                        "Role": iface.get("role", "Primary"),
                        "Up": "Yes" if iface["is_up"] else "No",
                        "Link Speed": f"{iface['speed_mbps']} Mbps" if iface["speed_mbps"] else "N/A",
                        "IPv4": iface["ipv4"],
                        "Sent": iface["bytes_sent"],
                        "Received": iface["bytes_recv"],
                    }
                    for iface in net["interfaces"]
                ]
            )
        )

    # ---------------- CSV Exports ----------------
    st.markdown("### Export Historical Resource Data (CSV)")
    if not history:
        st.info("Record at least one metric sample before exporting historical CSV reports.")
    else:
        hostname = device_info["hostname"]
        e1, e2, e3, e4 = st.columns(4)
        with e1:
            st.download_button(
                "Download CPU CSV",
                data=export_cpu_csv(history),
                file_name=generate_report_filename("cpu", hostname),
                mime="text/csv",
            )
        with e2:
            st.download_button(
                "Download RAM CSV",
                data=export_ram_csv(history),
                file_name=generate_report_filename("ram", hostname),
                mime="text/csv",
            )
        with e3:
            st.download_button(
                "Download Disk CSV",
                data=export_disk_csv(history),
                file_name=generate_report_filename("disk", hostname),
                mime="text/csv",
            )
        with e4:
            st.download_button(
                "Download Network CSV",
                data=export_network_csv(history),
                file_name=generate_report_filename("network", hostname),
                mime="text/csv",
            )
