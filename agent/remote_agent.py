"""Lightweight local monitoring agent for Ubuntu and Windows hosts.

Collects real metrics locally using SystemPulse's device_info, monitor, and
services modules and sends them over an outbound HTTPS connection to a
SystemPulse ingestion server using a per-device Bearer token.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

# Ensure parent systempulse/ directory is importable when executed as a script
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import DEFAULT_THRESHOLDS  # noqa: E402
from database import default_services_for_os  # noqa: E402
from device_info import collect_device_info  # noqa: E402
from monitor import collect_system_snapshot, collect_top_processes  # noqa: E402
from services import check_services  # noqa: E402


def validate_ingest_url(url: str) -> str:
    """Enforce HTTPS for non-local servers so Bearer tokens are always encrypted in transit."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ValueError("Server URL must start with https:// (or http://localhost for local testing).")

    hostname = (parsed.hostname or "").lower()
    if parsed.scheme == "http" and hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError(
            "Refusing to send authentication tokens over unencrypted HTTP to a remote host. "
            "Use https://."
        )
    return url.rstrip("/")


def build_agent_payload(
    services_to_check: list[str] | None = None,
    previous_net_reading: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Collect a local telemetry payload ready for remote ingestion."""
    dev_info = collect_device_info()
    snapshot = collect_system_snapshot(
        thresholds=DEFAULT_THRESHOLDS,
        previous_net_reading=previous_net_reading,
    )
    svc_names = services_to_check if services_to_check is not None else default_services_for_os()
    services_status = check_services(svc_names)
    processes = collect_top_processes(limit=10)

    payload = {
        "device_info": dev_info,
        "snapshot": snapshot,
        "services": services_status,
        "processes": processes,
    }
    next_marker = snapshot["network"].get("reading_marker")
    return payload, next_marker


def send_heartbeat(server_url: str, token: str, timeout: int = 10) -> dict[str, Any]:
    """Send a lightweight heartbeat to update the device's Online status."""
    base_url = validate_ingest_url(server_url)
    endpoint = f"{base_url}/api/devices/heartbeat"
    request = urllib.request.Request(
        endpoint,
        data=b"{}",
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token.strip()}",
            "User-Agent": "SystemPulse-Agent/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8")
        return json.loads(body)


def send_payload(server_url: str, token: str, payload: dict[str, Any], timeout: int = 10) -> dict[str, Any]:
    """Send telemetry JSON to the authenticated backend metrics endpoint."""
    base_url = validate_ingest_url(server_url)
    endpoint = f"{base_url}/api/metrics"
    data = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(
        endpoint,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token.strip()}",
            "User-Agent": "SystemPulse-Agent/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8")
        return json.loads(body)


def main() -> int:
    parser = argparse.ArgumentParser(description="SystemPulse Local Telemetry Agent")
    parser.add_argument(
        "--server",
        required=True,
        help="Ingestion server base URL (e.g. https://ingest.example.com or http://127.0.0.1:8765)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("SYSTEMPULSE_AGENT_TOKEN", ""),
        help="Device Bearer token (or set SYSTEMPULSE_AGENT_TOKEN env var)",
    )
    parser.add_argument("--interval", type=int, default=15, help="Reporting interval in seconds (min 5)")
    parser.add_argument(
        "--services",
        default="",
        help="Comma-separated services to monitor (defaults to OS defaults)",
    )
    parser.add_argument("--once", action="store_true", help="Send one snapshot and exit")
    args = parser.parse_args()

    if not args.token.strip():
        print("Error: Provide --token or set SYSTEMPULSE_AGENT_TOKEN.", file=sys.stderr)
        return 1

    try:
        validate_ingest_url(args.server)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    svc_list = [s.strip() for s in args.services.split(",") if s.strip()] or None
    interval = max(5, int(args.interval))
    prev_net: dict[str, Any] | None = None

    while True:
        try:
            payload, prev_net = build_agent_payload(svc_list, previous_net_reading=prev_net)
            resp = send_payload(args.server, args.token, payload)
            print(f"[{payload['snapshot']['recorded_at']}] Sent OK -> status={resp.get('overall_status')}")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            print(f"HTTP error {exc.code}: {err_body}", file=sys.stderr)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            print(f"Connection error: {exc}", file=sys.stderr)

        if args.once:
            break
        time.sleep(interval)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
