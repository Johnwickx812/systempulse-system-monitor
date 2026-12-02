"""Processes page displaying top CPU and RAM consuming processes."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from monitor import collect_top_processes
from views import render_metric_card, show_dataframe


def render(context: dict[str, Any]) -> None:
    """Render top CPU and RAM processes without exposing command-line arguments."""
    st.subheader("Process Monitoring")
    st.caption(
        "Displays process name, PID, CPU usage, RAM usage, and status. "
        "Command-line arguments are intentionally hidden for security."
    )

    c_limit, c_filter = st.columns([1, 2])
    with c_limit:
        top_n = st.selectbox("Rows to display", [5, 10, 20, 30], index=1)
    with c_filter:
        name_filter = st.text_input("Filter by process name (optional)", placeholder="e.g. python, chrome").strip().lower()

    if context.get("is_remote"):
        procs = context["processes"]
    else:
        procs = collect_top_processes(limit=50 if name_filter else top_n)

    if procs.get("error"):
        st.warning(procs["error"])

    render_metric_card("Active Accessible Processes", str(procs["total_count"]), "Processes visible to the monitoring user")

    def _filter_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not name_filter:
            return items[:top_n]
        return [p for p in items if name_filter in str(p["name"]).lower()][:top_n]

    top_cpu = _filter_rows(procs["top_cpu"])
    top_ram = _filter_rows(procs["top_ram"])

    col1, col2 = st.columns(2)
    with col1:
        st.markdown("#### Top CPU-Consuming Processes")
        if top_cpu:
            show_dataframe(
                pd.DataFrame(
                    [
                        {
                            "PID": p["pid"],
                            "Process Name": p["name"],
                            "CPU %": p["cpu_percent"],
                            "RAM %": p["memory_percent"],
                            "RSS Memory": p["memory_rss"],
                            "Status": p["status"],
                        }
                        for p in top_cpu
                    ]
                )
            )
        else:
            st.info("No matching processes found.")

    with col2:
        st.markdown("#### Top RAM-Consuming Processes")
        if top_ram:
            show_dataframe(
                pd.DataFrame(
                    [
                        {
                            "PID": p["pid"],
                            "Process Name": p["name"],
                            "RAM %": p["memory_percent"],
                            "RSS Memory": p["memory_rss"],
                            "CPU %": p["cpu_percent"],
                            "Status": p["status"],
                        }
                        for p in top_ram
                    ]
                )
            )
        else:
            st.info("No matching processes found.")
