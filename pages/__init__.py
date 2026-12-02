"""Shared UI helpers, status badges, and Plotly chart builders for SystemPulse pages."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import shlex
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config import (
    BASE_DIR,
    STATUS_CRITICAL,
    STATUS_NORMAL,
    STATUS_UNAVAILABLE,
    STATUS_WARNING,
    TARGET_CLOUD,
    TARGET_LOCAL,
    TARGET_REMOTE,
)
from database import get_alert_history, get_metrics_history

STATUS_COLORS: dict[str, tuple[str, str]] = {
    STATUS_NORMAL: ("#10B981", "rgba(16, 185, 129, 0.14)"),
    "Running": ("#10B981", "rgba(16, 185, 129, 0.14)"),
    "Online": ("#10B981", "rgba(16, 185, 129, 0.14)"),
    "Connected": ("#10B981", "rgba(16, 185, 129, 0.14)"),
    STATUS_WARNING: ("#F59E0B", "rgba(245, 158, 11, 0.16)"),
    "Stopped": ("#F59E0B", "rgba(245, 158, 11, 0.16)"),
    "Offline": ("#F59E0B", "rgba(245, 158, 11, 0.16)"),
    "Disconnected": ("#F59E0B", "rgba(245, 158, 11, 0.16)"),
    STATUS_CRITICAL: ("#EF4444", "rgba(239, 68, 68, 0.16)"),
    STATUS_UNAVAILABLE: ("#94A3B8", "rgba(148, 163, 184, 0.14)"),
    "Unavailable": ("#94A3B8", "rgba(148, 163, 184, 0.14)"),
    "Not Installed": ("#94A3B8", "rgba(148, 163, 184, 0.14)"),
    "Never Connected": ("#94A3B8", "rgba(148, 163, 184, 0.14)"),
    "Setup Required": ("#94A3B8", "rgba(148, 163, 184, 0.14)"),
    TARGET_LOCAL: ("#38BDF8", "rgba(56, 189, 248, 0.15)"),
    TARGET_CLOUD: ("#A78BFA", "rgba(167, 139, 250, 0.16)"),
    TARGET_REMOTE: ("#2DD4BF", "rgba(45, 212, 191, 0.16)"),
}


def format_connection_status(raw_status: str | None) -> str:
    """Map backend connection states to user-friendly dashboard labels."""
    mapping = {
        "Online": "Connected",
        "Connected": "Connected",
        "Offline": "Disconnected",
        "Disconnected": "Disconnected",
        "Never Connected": "Setup Required",
        "Setup Required": "Setup Required",
    }
    return mapping.get(str(raw_status or ""), "Setup Required")


def render_status_badge(status: str) -> str:
    """Return an HTML badge span styled for the given health or service status."""
    fg, bg = STATUS_COLORS.get(status, ("#94A3B8", "rgba(148, 163, 184, 0.14)"))
    return (
        f'<span style="display:inline-block;padding:2px 10px;border-radius:999px;'
        f'font-size:0.78rem;font-weight:600;color:{fg};background:{bg};'
        f'border:1px solid {fg};">{status}</span>'
    )


def inject_custom_css() -> None:
    """Apply clean, responsive dashboard CSS suitable for desktop and mobile browsers."""
    st.markdown(
        """
        <style>
        .sp-card {
            background-color: #1E293B;
            border: 1px solid #334155;
            border-radius: 12px;
            padding: 14px 16px;
            margin-bottom: 10px;
        }
        .sp-card-label {
            color: #94A3B8;
            font-size: 0.80rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            margin-bottom: 4px;
        }
        .sp-card-value {
            color: #F8FAFC;
            font-size: 1.55rem;
            font-weight: 700;
            line-height: 1.2;
            margin-bottom: 6px;
        }
        .sp-card-sub {
            color: #CBD5E1;
            font-size: 0.82rem;
        }
        @media (max-width: 768px) {
            .sp-card-value {
                font-size: 1.3rem;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_metric_card(title: str, value: str, subtitle: str, status: str | None = None) -> None:
    """Render a responsive summary card with optional status badge."""
    badge_html = f"&nbsp;&nbsp;{render_status_badge(status)}" if status else ""
    st.markdown(
        f"""
        <div class="sp-card">
            <div class="sp-card-label">{title}{badge_html}</div>
            <div class="sp-card-value">{value}</div>
            <div class="sp-card-sub">{subtitle}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def utc_series_to_local(iso_timestamps: list[str]) -> list[datetime]:
    """Convert a list of UTC ISO strings to naive local datetimes for Plotly axes."""
    converted: list[datetime] = []
    for raw in iso_timestamps:
        try:
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            converted.append(dt.astimezone().replace(tzinfo=None))
        except ValueError:
            converted.append(datetime.now())
    return converted


def build_usage_line_chart(
    history: list[dict[str, Any]],
    field: str,
    title: str,
    line_color: str,
    warning_threshold: float | None = None,
    critical_threshold: float | None = None,
) -> go.Figure:
    """Create a responsive Plotly time-series chart for CPU, RAM, or Disk %."""
    fig = go.Figure()
    if history:
        times = utc_series_to_local([m["recorded_at"] for m in history])
        values = [m.get(field) for m in history]
        fig.add_trace(
            go.Scatter(
                x=times,
                y=values,
                mode="lines+markers",
                name=title,
                line={"color": line_color, "width": 2.5},
                marker={"size": 4},
                fill="tozeroy",
                fillcolor="rgba(56, 189, 248, 0.08)",
            )
        )

    if warning_threshold is not None:
        fig.add_hline(
            y=warning_threshold,
            line_dash="dash",
            line_color="#F59E0B",
            annotation_text=f"Warn {warning_threshold:.0f}%",
            annotation_position="top left",
        )
    if critical_threshold is not None:
        fig.add_hline(
            y=critical_threshold,
            line_dash="dot",
            line_color="#EF4444",
            annotation_text=f"Crit {critical_threshold:.0f}%",
            annotation_position="top left",
        )

    fig.update_layout(
        title=title,
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(15, 23, 42, 0.6)",
        height=290,
        margin={"l": 12, "r": 12, "t": 40, "b": 20},
        yaxis={"range": [0, 105], "title": "Usage (%)", "gridcolor": "#334155"},
        xaxis={"title": "Local Time", "gridcolor": "#334155"},
        showlegend=False,
    )
    return fig


def build_network_chart(history: list[dict[str, Any]]) -> go.Figure:
    """Create a Plotly time-series chart showing upload and download speeds in KB/s."""
    fig = go.Figure()
    if history:
        times = utc_series_to_local([m["recorded_at"] for m in history])
        down_kbps = [round((m.get("net_download_bps") or 0.0) / 1024.0, 2) for m in history]
        up_kbps = [round((m.get("net_upload_bps") or 0.0) / 1024.0, 2) for m in history]

        fig.add_trace(
            go.Scatter(
                x=times,
                y=down_kbps,
                mode="lines+markers",
                name="Download (KB/s)",
                line={"color": "#10B981", "width": 2.2},
                marker={"size": 4},
            )
        )
        fig.add_trace(
            go.Scatter(
                x=times,
                y=up_kbps,
                mode="lines+markers",
                name="Upload (KB/s)",
                line={"color": "#38BDF8", "width": 2.2},
                marker={"size": 4},
            )
        )

    fig.update_layout(
        title="Network Throughput Over Time (KB/s)",
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(15, 23, 42, 0.6)",
        height=300,
        margin={"l": 12, "r": 12, "t": 40, "b": 20},
        yaxis={"title": "Speed (KB/s)", "rangemode": "tozero", "gridcolor": "#334155"},
        xaxis={"title": "Local Time", "gridcolor": "#334155"},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
    )
    return fig


def show_plotly(fig: go.Figure) -> None:
    """Render a Plotly figure cleanly across Streamlit versions."""
    try:
        st.plotly_chart(fig, width="stretch")
    except TypeError:
        st.plotly_chart(fig, use_container_width=True)


def show_dataframe(df: pd.DataFrame) -> None:
    """Render a pandas DataFrame cleanly across Streamlit versions without index column."""
    try:
        st.dataframe(df, width="stretch", hide_index=True)
    except TypeError:
        st.dataframe(df, use_container_width=True, hide_index=True)


def fetch_context_metrics(
    context: dict[str, Any],
    hours: int | None = 24,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Retrieve historical metrics either from the Backend API or local SQLite."""
    backend_client = context.get("backend_client")
    backend_token = context.get("backend_token")
    if backend_client and backend_token and context.get("is_remote"):
        return backend_client.get_device_metrics(
            backend_token,
            device_id=context["device_id"],
            hours=hours,
            limit=limit,
        )
    return get_metrics_history(
        context["user"]["id"],
        device_id=context["device_id"],
        hours=hours,
        limit=limit,
    )


def fetch_context_alerts(
    context: dict[str, Any],
    severity: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Retrieve stored alerts either from the Backend API or local SQLite."""
    backend_client = context.get("backend_client")
    backend_token = context.get("backend_token")
    if backend_client and backend_token and context.get("is_remote"):
        return backend_client.get_device_alerts(
            backend_token,
            device_id=context["device_id"],
            severity=severity,
            limit=limit,
        )
    return get_alert_history(
        user_id=context["user"]["id"],
        device_id=context["device_id"],
        severity=severity,
        limit=limit,
    )


def build_personalized_installer_script(backend_url: str, user_email: str) -> bytes:
    """Build a standalone Linux installer script pre-configured with backend URL and user email.

    Never embeds raw device tokens or user passwords.
    """
    installer_path = Path(BASE_DIR) / "scripts" / "install_linux_agent.sh"
    body = installer_path.read_text(encoding="utf-8")
    lines = body.splitlines()
    if lines and lines[0].startswith("#!"):
        lines = lines[1:]

    header = [
        "#!/usr/bin/env bash",
        "# Pre-configured SystemPulse Linux Agent Installer (no raw secrets embedded)",
        f"export SYSTEMPULSE_BACKEND_URL={shlex.quote(backend_url)}",
        f"export SYSTEMPULSE_USER_EMAIL={shlex.quote(user_email)}",
        "",
    ]
    return ("\n".join(header + lines) + "\n").encode("utf-8")


def load_uninstaller_script() -> bytes:
    """Read the Linux agent uninstaller script for direct download."""
    uninstaller_path = Path(BASE_DIR) / "scripts" / "uninstall_linux_agent.sh"
    return uninstaller_path.read_bytes()


def render_linux_enrollment_card(
    backend_url: str | None,
    user_email: str,
    key_prefix: str = "enroll",
) -> None:
    """Render consent-based automatic Linux agent enrollment without manual token copying."""
    effective_url = backend_url or "https://systempulse-system-monitor.onrender.com"

    st.markdown("#### Automatic Linux Device Setup (One-Time)")
    st.caption(
        "A cloud-hosted dashboard cannot silently install software or read your Linux hardware "
        "through the browser. Once you install the lightweight background agent once, your "
        "machine registers automatically, starts at boot via `systemd`, and connects whenever you log in."
    )

    consented = st.checkbox(
        "I consent to install the SystemPulse monitoring agent on my Linux computer "
        "(runs as a non-root user service and collects only system health metrics).",
        key=f"{key_prefix}_consent",
    )

    if not consented:
        st.info("Check the consent box above to download or run the one-time installer.")
        return

    c_dl, c_un = st.columns(2)
    with c_dl:
        st.download_button(
            "Download One-Click Linux Installer (.sh)",
            data=build_personalized_installer_script(effective_url, user_email),
            file_name="install_systempulse_linux_agent.sh",
            mime="text/x-shellscript",
            type="primary",
            key=f"{key_prefix}_download_install",
        )
    with c_un:
        st.download_button(
            "Download Linux Uninstaller (.sh)",
            data=load_uninstaller_script(),
            file_name="uninstall_systempulse_linux_agent.sh",
            mime="text/x-shellscript",
            key=f"{key_prefix}_download_uninstall",
        )

    st.markdown("**Run once on your Linux computer:**")
    st.code("bash ~/Downloads/install_systempulse_linux_agent.sh", language="bash")
    st.caption(
        "The installer already includes the backend connection and your account email—just enter "
        "your SystemPulse password once when prompted. No manual token copying or backend URL "
        "configuration is required."
    )
