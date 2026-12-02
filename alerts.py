"""Health scoring and state-change alert evaluation for SystemPulse.

Scoring Methodology (SystemPulse Heuristic — NOT an official industry standard):
    - Starts at 100 points.
    - CPU status penalty:  WARNING = -20, CRITICAL = -40
    - RAM status penalty:  WARNING = -20, CRITICAL = -40
    - Disk status penalty: WARNING = -15, CRITICAL = -35 (based on max relevant partition %)
    - Monitored installed services: -10 points per installed service in 'Stopped' state
      (services marked 'Not Installed' or 'Unavailable' do not penalize the score).
    - Score is clamped to [0, 100].

Overall Status Rules:
    - CRITICAL if CPU, RAM, or Disk is CRITICAL, or score < 50.
    - WARNING if CPU, RAM, or Disk is WARNING, any installed monitored service is Stopped,
      or score < 85.
    - NORMAL otherwise.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from config import STATUS_CRITICAL, STATUS_NORMAL, STATUS_WARNING
from database import get_alert_states, insert_alert, upsert_alert_state

HEALTH_SCORING_DOCUMENTATION = (
    "SystemPulse computes an internal 0–100 heuristic health score (not an official "
    "industry standard): starting from 100, it subtracts 20/40 points for WARNING/CRITICAL "
    "CPU or RAM, 15/35 points for WARNING/CRITICAL Disk usage, and 10 points for each "
    "installed monitored service that is Stopped."
)


def compute_overall_health(
    snapshot: dict[str, Any],
    services: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute overall status and heuristic health score from metrics and service states."""
    cpu_status = snapshot["cpu"]["status"]
    ram_status = snapshot["ram"]["status"]
    disk_status = snapshot["disk"]["status"]

    score = 100
    reasons: list[str] = []

    for label, status, warn_pen, crit_pen in (
        ("CPU", cpu_status, 20, 40),
        ("RAM", ram_status, 20, 40),
        ("Disk", disk_status, 15, 35),
    ):
        if status == STATUS_CRITICAL:
            score -= crit_pen
            reasons.append(f"{label} is CRITICAL")
        elif status == STATUS_WARNING:
            score -= warn_pen
            reasons.append(f"{label} is WARNING")

    stopped_services = [s["name"] for s in services if s.get("installed") and s.get("status") == "Stopped"]
    if stopped_services:
        score -= 10 * len(stopped_services)
        reasons.append(f"Stopped services: {', '.join(stopped_services)}")

    score = max(0, min(100, score))

    if STATUS_CRITICAL in (cpu_status, ram_status, disk_status) or score < 50:
        overall_status = STATUS_CRITICAL
    elif STATUS_WARNING in (cpu_status, ram_status, disk_status) or stopped_services or score < 85:
        overall_status = STATUS_WARNING
    else:
        overall_status = STATUS_NORMAL

    return {
        "overall_status": overall_status,
        "health_score": score,
        "reasons": reasons,
    }


def evaluate_and_record_alerts(
    user_id: int,
    device_id: int,
    snapshot: dict[str, Any],
    services: list[dict[str, Any]],
    thresholds: dict[str, float],
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Evaluate metrics and services and record alerts only when severity state changes.

    Avoids flooding alert_history with duplicate alerts on every refresh while a
    condition remains unchanged.
    """
    previous_states = get_alert_states(user_id, device_id, db_path=db_path)
    recorded_at = snapshot["recorded_at"]
    new_alerts: list[dict[str, Any]] = []

    checks: list[dict[str, str]] = []

    cpu_val = snapshot["cpu"].get("usage_percent")
    if cpu_val is not None:
        checks.append(
            {
                "key": "metric:CPU",
                "alert_type": "THRESHOLD",
                "metric_or_service": "CPU",
                "actual_value": f"{cpu_val:.1f}%",
                "threshold_value": (
                    f"Warn {thresholds['cpu_warning']:.0f}% / Crit {thresholds['cpu_critical']:.0f}%"
                ),
                "severity": snapshot["cpu"]["status"],
                "warn_msg": f"CPU usage reached {cpu_val:.1f}% (warning >= {thresholds['cpu_warning']:.0f}%).",
                "crit_msg": f"CPU usage reached {cpu_val:.1f}% (critical >= {thresholds['cpu_critical']:.0f}%).",
                "rec_msg": f"CPU usage recovered to {cpu_val:.1f}%.",
            }
        )

    ram_val = snapshot["ram"].get("percent")
    if ram_val is not None:
        checks.append(
            {
                "key": "metric:RAM",
                "alert_type": "THRESHOLD",
                "metric_or_service": "RAM",
                "actual_value": f"{ram_val:.1f}%",
                "threshold_value": (
                    f"Warn {thresholds['ram_warning']:.0f}% / Crit {thresholds['ram_critical']:.0f}%"
                ),
                "severity": snapshot["ram"]["status"],
                "warn_msg": f"RAM usage reached {ram_val:.1f}% (warning >= {thresholds['ram_warning']:.0f}%).",
                "crit_msg": f"RAM usage reached {ram_val:.1f}% (critical >= {thresholds['ram_critical']:.0f}%).",
                "rec_msg": f"RAM usage recovered to {ram_val:.1f}%.",
            }
        )

    disk_max = snapshot["disk"].get("max_percent")
    if disk_max is not None:
        checks.append(
            {
                "key": "metric:Disk",
                "alert_type": "THRESHOLD",
                "metric_or_service": "Disk (Max Partition)",
                "actual_value": f"{disk_max:.1f}%",
                "threshold_value": (
                    f"Warn {thresholds['disk_warning']:.0f}% / Crit {thresholds['disk_critical']:.0f}%"
                ),
                "severity": snapshot["disk"]["status"],
                "warn_msg": f"Disk partition usage reached {disk_max:.1f}% (warning >= {thresholds['disk_warning']:.0f}%).",
                "crit_msg": f"Disk partition usage reached {disk_max:.1f}% (critical >= {thresholds['disk_critical']:.0f}%).",
                "rec_msg": f"Disk partition usage recovered to {disk_max:.1f}%.",
            }
        )

    for svc in services:
        if not svc.get("installed"):
            continue
        svc_severity = STATUS_WARNING if svc["status"] == "Stopped" else STATUS_NORMAL
        checks.append(
            {
                "key": f"service:{svc['name']}",
                "alert_type": "SERVICE",
                "metric_or_service": f"Service: {svc['name']}",
                "actual_value": svc["status"],
                "threshold_value": "Expected: Running",
                "severity": svc_severity,
                "warn_msg": f"Installed service '{svc['name']}' is Stopped.",
                "crit_msg": f"Installed service '{svc['name']}' is Stopped.",
                "rec_msg": f"Installed service '{svc['name']}' is Running again.",
            }
        )

    for item in checks:
        key = item["key"]
        curr_sev = item["severity"]
        prev_sev = previous_states.get(key)

        if prev_sev == curr_sev:
            continue

        upsert_alert_state(user_id, device_id, key, curr_sev, db_path=db_path)

        should_record = False
        alert_type = item["alert_type"]
        message = ""

        if curr_sev == STATUS_CRITICAL:
            should_record = True
            message = item["crit_msg"]
        elif curr_sev == STATUS_WARNING:
            should_record = True
            message = item["warn_msg"]
        elif curr_sev == STATUS_NORMAL and prev_sev in (STATUS_WARNING, STATUS_CRITICAL):
            should_record = True
            alert_type = "RECOVERY"
            message = item["rec_msg"]

        if should_record:
            alert_payload = {
                "created_at": recorded_at,
                "alert_type": alert_type,
                "metric_or_service": item["metric_or_service"],
                "actual_value": item["actual_value"],
                "threshold_value": item["threshold_value"],
                "severity": curr_sev,
                "message": message,
            }
            insert_alert(user_id, device_id, alert_payload, db_path=db_path)
            new_alerts.append(alert_payload)

    return new_alerts
