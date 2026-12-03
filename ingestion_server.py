"""Authenticated remote telemetry ingestion service for SystemPulse.

Designed to run behind TLS/HTTPS (for example via Nginx, Caddy, or a PaaS
reverse proxy) when collecting metrics from remote Ubuntu or Windows agents
into a persistent database shared with the SystemPulse dashboard.
"""

from __future__ import annotations

import argparse
import json
from copy import deepcopy
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from alerts import compute_overall_health, evaluate_and_record_alerts
from monitor import evaluate_threshold_status
from database import (
    DatabaseError,
    authenticate_remote_agent_token,
    get_monitoring_config,
    init_db,
    insert_service_statuses,
    insert_system_metric,
    save_remote_agent_snapshot,
    upsert_device,
)

MAX_PAYLOAD_BYTES = 512 * 1024  # 512 KB upper limit per telemetry payload


def _sanitize_processes(proc_payload: dict[str, Any] | None) -> dict[str, Any]:
    """Ensure incoming process records never retain command-line arguments."""
    if not isinstance(proc_payload, dict):
        return {"total_count": 0, "top_cpu": [], "top_ram": []}
    cleaned: dict[str, Any] = {"total_count": int(proc_payload.get("total_count") or 0)}
    for key in ("top_cpu", "top_ram"):
        rows = proc_payload.get(key) or []
        safe_rows = []
        for item in rows[:20]:
            if isinstance(item, dict):
                row_copy = {k: v for k, v in item.items() if k != "cmdline"}
                safe_rows.append(row_copy)
        cleaned[key] = safe_rows
    return cleaned


def _validate_snapshot_bounds(snapshot: dict[str, Any]) -> str | None:
    """Reject negative counters or out-of-range percentage values in telemetry payloads."""
    pct_checks = (
        ("cpu.usage_percent", snapshot["cpu"].get("usage_percent")),
        ("ram.percent", snapshot["ram"].get("percent")),
        ("disk.max_percent", snapshot["disk"].get("max_percent")),
    )
    for label, val in pct_checks:
        if val is not None:
            try:
                fval = float(val)
            except (TypeError, ValueError):
                return f"Invalid numeric value for {label}."
            if fval < 0.0 or fval > 100.0:
                return f"{label} must be between 0 and 100."

    non_neg_checks = (
        ("ram.used_bytes", snapshot["ram"].get("used_bytes")),
        ("ram.total_bytes", snapshot["ram"].get("total_bytes")),
        ("network.bytes_sent", snapshot["network"].get("bytes_sent")),
        ("network.bytes_recv", snapshot["network"].get("bytes_recv")),
        ("network.upload_bps", snapshot["network"].get("upload_bps")),
        ("network.download_bps", snapshot["network"].get("download_bps")),
        ("uptime.uptime_seconds", snapshot["uptime"].get("uptime_seconds")),
    )
    for label, val in non_neg_checks:
        if val is not None:
            try:
                if float(val) < 0.0:
                    return f"{label} must be non-negative."
            except (TypeError, ValueError):
                return f"Invalid numeric value for {label}."
    return None


def _apply_user_thresholds(snapshot: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Re-evaluate CPU, RAM, and Disk statuses against the user's configured thresholds."""
    evaluated = deepcopy(snapshot)
    evaluated["cpu"]["status"] = evaluate_threshold_status(
        evaluated["cpu"].get("usage_percent"),
        float(config.get("cpu_warning", 80.0)),
        float(config.get("cpu_critical", 95.0)),
    )
    evaluated["ram"]["status"] = evaluate_threshold_status(
        evaluated["ram"].get("percent"),
        float(config.get("ram_warning", 80.0)),
        float(config.get("ram_critical", 95.0)),
    )
    disk_warn = float(config.get("disk_warning", 80.0))
    disk_crit = float(config.get("disk_critical", 95.0))
    evaluated["disk"]["status"] = evaluate_threshold_status(
        evaluated["disk"].get("max_percent"),
        disk_warn,
        disk_crit,
    )
    for part in evaluated["disk"].get("partitions", []):
        if isinstance(part, dict):
            part["status"] = evaluate_threshold_status(part.get("percent"), disk_warn, disk_crit)
    return evaluated


def process_ingest_payload(
    raw_token: str,
    payload: dict[str, Any],
    db_path: Path | str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Authenticate an agent token and persist the validated telemetry payload."""
    agent = authenticate_remote_agent_token(raw_token, db_path=db_path)
    if agent is None:
        return HTTPStatus.UNAUTHORIZED, {"error": "Invalid or revoked agent token."}

    if not isinstance(payload, dict):
        return HTTPStatus.BAD_REQUEST, {"error": "Payload must be a JSON object."}

    dev_info = payload.get("device_info")
    snapshot = payload.get("snapshot")
    if not isinstance(dev_info, dict) or not isinstance(snapshot, dict):
        return HTTPStatus.BAD_REQUEST, {"error": "Missing required 'device_info' or 'snapshot' object."}

    for section in ("cpu", "ram", "disk", "network", "uptime"):
        if not isinstance(snapshot.get(section), dict):
            return HTTPStatus.BAD_REQUEST, {"error": f"Missing snapshot section: '{section}'."}

    bounds_error = _validate_snapshot_bounds(snapshot)
    if bounds_error is not None:
        return HTTPStatus.BAD_REQUEST, {"error": bounds_error}

    services_list = payload.get("services")
    if not isinstance(services_list, list):
        services_list = []

    processes = _sanitize_processes(payload.get("processes"))
    user_id = int(agent["user_id"])
    agent_id = int(agent["id"])

    try:
        config = get_monitoring_config(user_id, db_path=db_path)
        device_id = upsert_device(user_id, dev_info, db_path=db_path)
        evaluated_snapshot = _apply_user_thresholds(snapshot, config)
        health = compute_overall_health(evaluated_snapshot, services_list)

        recorded_at = evaluated_snapshot.get("recorded_at")
        insert_system_metric(
            user_id,
            device_id,
            {
                "recorded_at": recorded_at,
                "cpu_percent": evaluated_snapshot["cpu"].get("usage_percent"),
                "ram_percent": evaluated_snapshot["ram"].get("percent"),
                "ram_used_bytes": int(evaluated_snapshot["ram"].get("used_bytes") or 0),
                "ram_total_bytes": int(evaluated_snapshot["ram"].get("total_bytes") or 0),
                "disk_percent": evaluated_snapshot["disk"].get("max_percent"),
                "disk_partitions": evaluated_snapshot["disk"].get("partitions", []),
                "net_bytes_sent": int(evaluated_snapshot["network"].get("bytes_sent") or 0),
                "net_bytes_recv": int(evaluated_snapshot["network"].get("bytes_recv") or 0),
                "net_upload_bps": float(evaluated_snapshot["network"].get("upload_bps") or 0.0),
                "net_download_bps": float(evaluated_snapshot["network"].get("download_bps") or 0.0),
                "uptime_seconds": evaluated_snapshot["uptime"].get("uptime_seconds"),
                "overall_status": health["overall_status"],
            },
            db_path=db_path,
        )
        insert_service_statuses(user_id, device_id, services_list, recorded_at=recorded_at, db_path=db_path)
        evaluate_and_record_alerts(
            user_id=user_id,
            device_id=device_id,
            snapshot=evaluated_snapshot,
            services=services_list,
            thresholds=config,
            db_path=db_path,
        )
        save_remote_agent_snapshot(
            agent_id=agent_id,
            user_id=user_id,
            device_id=device_id,
            device_info=dev_info,
            snapshot=evaluated_snapshot,
            services=services_list,
            processes=processes,
            health=health,
            db_path=db_path,
        )
    except DatabaseError as exc:
        return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Database error: {exc}"}

    return HTTPStatus.OK, {
        "status": "accepted",
        "device_id": device_id,
        "overall_status": health["overall_status"],
    }


def make_handler(db_path: Path | str | None = None) -> type[BaseHTTPRequestHandler]:
    """Create an HTTP request handler bound to a target SQLite database path."""

    class IngestRequestHandler(BaseHTTPRequestHandler):
        def _send_json(self, status_code: int, body: dict[str, Any]) -> None:
            encoded = json.dumps(body).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Suppress noisy default HTTP logs that might echo headers/paths unexpectedly
            return

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(HTTPStatus.OK, {"status": "ok"})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:
            if self.path != "/api/v1/ingest":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return

            auth_header = self.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Bearer token required."})
                return
            raw_token = auth_header[len("Bearer ") :].strip()

            try:
                content_length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length header."})
                return

            if content_length <= 0 or content_length > MAX_PAYLOAD_BYTES:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid or oversized payload."})
                return

            raw_body = self.rfile.read(content_length)
            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Malformed JSON body."})
                return

            status_code, resp_body = process_ingest_payload(raw_token, payload, db_path=db_path)
            self._send_json(status_code, resp_body)

    return IngestRequestHandler


def run_server(host: str = "127.0.0.1", port: int = 8765, db_path: Path | str | None = None) -> None:
    """Start the SystemPulse ingestion HTTP server."""
    init_db(db_path)
    server = ThreadingHTTPServer((host, port), make_handler(db_path=db_path))
    print(f"SystemPulse Ingestion Server listening on http://{host}:{port} (place behind HTTPS in production)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="SystemPulse Authenticated Ingestion Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Listening port (default: 8765)")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
