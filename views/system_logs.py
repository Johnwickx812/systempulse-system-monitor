"""System Logs page for safe, read-only viewing of recent OS logs."""

from __future__ import annotations

from typing import Any

import streamlit as st

from services import fetch_system_logs


def render(context: dict[str, Any]) -> None:
    """Render recent system log entries with permission and platform error handling."""
    st.subheader("System Logs (Read-Only)")

    if context.get("is_remote"):
        st.info(
            "Live OS log streaming is only available on the host running SystemPulse directly. "
            "Remote telemetry agents do not upload raw system logs for security and privacy."
        )
        return

    st.caption(
        "Safely displays recent system logs using native read-only facilities "
        "(`journalctl` on Linux, Windows Event Log on Windows). Arbitrary commands are not permitted."
    )

    c1, c2 = st.columns(2)
    with c1:
        limit = st.selectbox("Maximum log entries", [25, 50, 100, 150], index=1)
    with c2:
        severity_choice = st.selectbox(
            "Severity filter",
            [
                ("All recent entries", "all"),
                ("Warnings and errors", "warnings_and_errors"),
                ("Errors only", "errors_only"),
            ],
            format_func=lambda item: item[0],
        )[1]

    result = fetch_system_logs(limit=limit, severity_filter=severity_choice)

    st.caption(f"Log source: **{result['source']}**")

    if not result["supported"]:
        st.warning(result["error"] or "System logs are not supported on this platform.")
        return

    if result["error"]:
        st.error(result["error"])
        return

    entries = result["entries"]
    if not entries:
        st.info("No log entries matched the selected filter.")
        return

    st.text_area(
        f"Showing {len(entries)} newest log entries",
        value="\n".join(entries),
        height=440,
        disabled=True,
    )
