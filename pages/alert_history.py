"""Alert History page displaying stored threshold and service alerts."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from alerts import HEALTH_SCORING_DOCUMENTATION
from config import STATUS_CRITICAL, STATUS_NORMAL, STATUS_WARNING
from database import format_utc_to_local, get_alert_history
from reports import export_alerts_csv, generate_report_filename
from pages import show_dataframe


def render(context: dict[str, Any]) -> None:
    """Render persisted alert history, severity filters, and CSV export."""
    user = context["user"]
    device_id = context["device_id"]
    device_info = context["device_info"]

    st.subheader("Alert History")
    st.info(HEALTH_SCORING_DOCUMENTATION)

    severity_filter = st.selectbox(
        "Filter by severity",
        ["ALL", STATUS_CRITICAL, STATUS_WARNING, STATUS_NORMAL],
    )

    alerts = get_alert_history(
        user_id=user["id"],
        device_id=device_id,
        severity=severity_filter,
        limit=300,
    )

    if not alerts:
        st.success("No stored alerts match the selected filter.")
        return

    df = pd.DataFrame(
        [
            {
                "Date & Time (Local)": format_utc_to_local(a["created_at"]),
                "Alert Type": a["alert_type"],
                "Metric / Service": a["metric_or_service"],
                "Actual Value": a["actual_value"],
                "Threshold": a["threshold_value"],
                "Severity": a["severity"],
                "Message": a["message"],
            }
            for a in alerts
        ]
    )
    show_dataframe(df)

    st.download_button(
        "Download Alert History CSV",
        data=export_alerts_csv(alerts),
        file_name=generate_report_filename("alerts", device_info["hostname"]),
        mime="text/csv",
    )
