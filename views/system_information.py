"""System Information page displaying detected host hardware, environment, and privileges."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from device_info import DEPLOYMENT_LIMITATION_NOTE
from views import render_metric_card, render_status_badge, show_dataframe


def render(context: dict[str, Any]) -> None:
    """Render automatic device detection details and privilege boundaries."""
    user = context["user"]
    info = context["device_info"]
    target_type = context["target_type"]
    env_info = info.get("environment") or {}

    st.markdown(
        f"### System Information &nbsp; {render_status_badge(target_type)}",
        unsafe_allow_html=True,
    )
    st.info(DEPLOYMENT_LIMITATION_NOTE)

    if env_info:
        st.caption(
            f"Execution Environment: **{env_info.get('environment_label', target_type)}** — "
            f"{env_info.get('explanation', '')}"
        )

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
            "Whether the monitoring process has elevated OS privileges",
            status="WARNING" if info["is_admin"] else "NORMAL",
        )

    cores_text = (
        f"{info['cpu_cores']} logical / {info['physical_cores']} physical"
        if info.get("cpu_cores") is not None
        else "Not available"
    )

    st.markdown("#### Detected Hardware & Operating System Details")
    rows = [
        ("Monitoring Target", target_type),
        ("Environment Classification", env_info.get("environment_label", target_type)),
        ("Device Hostname", info["hostname"]),
        ("Computer Manufacturer", info["manufacturer"]),
        ("Computer Model", info["model"]),
        ("Operating System", info["os_name"]),
        ("OS Version", info["os_version"]),
        ("OS Architecture", info["architecture"]),
        ("Processor", info["processor"]),
        ("CPU Cores (Logical / Physical)", cores_text),
        ("Total Physical RAM", info["total_ram_formatted"]),
        ("System Boot Time (Local)", info["boot_time_local"]),
        ("System Boot Time (UTC)", info.get("boot_time_utc") or "Not available"),
        ("System Uptime", info["uptime_formatted"]),
        ("OS Username", info["os_username"]),
        ("Application Account Name", f"{user['full_name']} ({user['email']})"),
        ("Administrator / Root Privileges", "Yes" if info["is_admin"] else "No"),
    ]
    show_dataframe(pd.DataFrame(rows, columns=["Property", "Detected Value"]))
