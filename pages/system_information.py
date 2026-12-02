"""System Information page displaying detected host hardware and OS privileges."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from device_info import DEPLOYMENT_LIMITATION_NOTE
from pages import render_metric_card, show_dataframe


def render(context: dict[str, Any]) -> None:
    """Render automatic device detection details and privilege boundaries."""
    user = context["user"]
    info = context["device_info"]

    st.subheader("System Information")
    st.info(DEPLOYMENT_LIMITATION_NOTE)

    c1, c2, c3 = st.columns(3)
    with c1:
        render_metric_card(
            "Operating System User",
            info["os_username"],
            "OS account running the Python monitoring process",
        )
    with c2:
        render_metric_card(
            "Application Account",
            user["full_name"],
            f"Logged-in SystemPulse user ({user['email']})",
        )
    with c3:
        admin_text = "Administrator / Root" if info["is_admin"] else "Standard User"
        render_metric_card(
            "OS Process Privileges",
            admin_text,
            "Whether the monitoring server has elevated OS privileges",
            status="WARNING" if info["is_admin"] else "NORMAL",
        )

    st.markdown("#### Detected Hardware & Operating System Details")
    rows = [
        ("Device Hostname", info["hostname"]),
        ("Computer Manufacturer", info["manufacturer"]),
        ("Computer Model", info["model"]),
        ("Operating System", info["os_name"]),
        ("OS Version", info["os_version"]),
        ("OS Architecture", info["architecture"]),
        ("Processor", info["processor"]),
        ("CPU Cores (Logical / Physical)", f"{info['cpu_cores']} logical / {info['physical_cores']} physical"),
        ("Total Physical RAM", info["total_ram_formatted"]),
        ("System Boot Time (Local)", info["boot_time_local"]),
        ("System Boot Time (UTC)", info["boot_time_utc"]),
        ("System Uptime", info["uptime_formatted"]),
        ("OS Username", info["os_username"]),
        ("Application Account Name", f"{user['full_name']} ({user['email']})"),
        ("Administrator / Root Privileges", "Yes" if info["is_admin"] else "No"),
    ]
    show_dataframe(pd.DataFrame(rows, columns=["Property", "Detected Value"]))
