"""Services page displaying read-only OS service availability and status."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from views import render_status_badge, show_dataframe


def render(context: dict[str, Any]) -> None:
    """Render monitored system services with clear Not Installed / Unavailable handling."""
    services = context["services"]
    device_info = context["device_info"]

    st.subheader("Service Monitoring")
    st.caption(
        f"Host OS: **{device_info['os_name']}** — Read-only inspection only. "
        "SystemPulse never executes commands that start, stop, or restart services."
    )

    if not services:
        st.info("No services are configured for monitoring. Add service names in **Settings**.")
        return

    cols = st.columns(min(len(services), 3))
    for idx, svc in enumerate(services):
        with cols[idx % len(cols)]:
            st.markdown(
                f"""
                <div class="sp-card">
                    <div class="sp-card-label">{svc['name']}</div>
                    <div style="margin:6px 0;">{render_status_badge(svc['status'])}</div>
                    <div class="sp-card-sub">Unit: <code>{svc['unit_checked']}</code></div>
                    <div class="sp-card-sub" style="margin-top:4px;">{svc['details']}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    st.markdown("#### Detailed Service Table")
    show_dataframe(
        pd.DataFrame(
            [
                {
                    "Configured Name": s["name"],
                    "Unit Checked": s["unit_checked"],
                    "Status": s["status"],
                    "Installed": "Yes" if s["installed"] else "No",
                    "Details": s["details"],
                }
                for s in services
            ]
        )
    )

    st.info(
        "Services that do not exist on this computer are labeled **Not Installed** rather than "
        "Stopped, and do not reduce the overall system health score. You can customize the "
        "monitored service list in **Settings**."
    )
