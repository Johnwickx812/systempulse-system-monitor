"""Lightweight local monitoring agent for Ubuntu, Linux, and Windows hosts.

Supports:
  - One-time automatic device registration (`--register`) storing scoped device
    credentials locally with `0600` permissions (never requiring manual token copy-paste).
  - Automatic credential rotation (`--rotate`).
  - Automatic startup and continuous background reporting (`systemd --user`) using
    saved credentials, outbound HTTPS, and automatic reconnect on transient failures.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import platform
import socket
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

from backend_client import BackendAPIError, BackendClient  # noqa: E402
from config import DEFAULT_THRESHOLDS, default_services_for_os  # noqa: E402
from device_info import collect_device_info  # noqa: E402
from monitor import collect_system_snapshot, collect_top_processes  # noqa: E402
from services import check_services  # noqa: E402

DEFAULT_BACKEND_URL = "https://systempulse-system-monitor.onrender.com"
TRANSIENT_HTTP_CODES = {429, 502, 503, 504}


def _retry_backoff() -> float:
    raw = os.environ.get("SYSTEMPULSE_HTTP_RETRY_BACKOFF", "2.0")
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 2.0


def _call_with_retry(
    operation,
    *,
    retries: int = 3,
    backoff_seconds: float | None = None,
):
    """Retry transient network/Render cold-start errors without retrying 4xx auth failures."""
    attempts = max(1, retries)
    delay_base = _retry_backoff() if backoff_seconds is None else max(0.0, backoff_seconds)
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except BackendAPIError as exc:
            is_transient = exc.status_code is None or exc.status_code in TRANSIENT_HTTP_CODES
            if not is_transient or attempt == attempts:
                raise
        except urllib.error.HTTPError as exc:
            if exc.code not in TRANSIENT_HTTP_CODES or attempt == attempts:
                raise
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == attempts:
                raise
        if delay_base > 0:
            time.sleep(delay_base * attempt)


def _login_with_retry(client: BackendClient, email: str, password: str) -> tuple[str, dict[str, Any]]:
    """Log in via BackendClient._request so transient 502/503/timeouts retry cleanly on Render wakeups."""
    res = _call_with_retry(
        lambda: client._request(
            "POST",
            "/api/v1/auth/login",
            payload={"email": email.strip(), "password": password},
        )
    )
    access_token = res.get("access_token")
    user = res.get("user")
    if not access_token or not isinstance(user, dict):
        raise RuntimeError("Authentication failed: Invalid login response from backend.")
    return str(access_token), user


def get_default_config_path() -> Path:
    """Return the path to the agent's local credential file."""
    override = os.environ.get("SYSTEMPULSE_AGENT_CONFIG")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "systempulse" / "agent_credentials.json"


def compute_machine_fingerprint() -> str:
    """Generate a stable SHA-256 machine fingerprint without exposing raw hardware IDs."""
    parts = [socket.gethostname(), platform.system(), platform.machine()]
    machine_id_file = Path("/etc/machine-id")
    if machine_id_file.is_file():
        try:
            parts.append(machine_id_file.read_text(encoding="utf-8", errors="replace").strip())
        except OSError:
            pass
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def save_agent_credentials(config_path: Path, data: dict[str, Any]) -> None:
    """Persist agent credentials locally with strict user-only permissions (0700 dir, 0600 file)."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(config_path.parent, 0o700)
    except OSError:
        pass

    tmp_path = config_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    tmp_path.replace(config_path)
    try:
        os.chmod(config_path, 0o600)
    except OSError:
        pass


def load_agent_credentials(config_path: Path) -> dict[str, Any] | None:
    """Load saved agent credentials if present and valid."""
    if not config_path.is_file():
        return None
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("server_url") and data.get("device_token"):
            return data
    except (OSError, ValueError):
        pass
    return None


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


def register_agent_automatically(
    server_url: str,
    email: str,
    password: str,
    agent_name: str | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Authenticate once as the user, register this machine, log out user session, and save device token."""
    clean_url = validate_ingest_url(server_url)
    target_path = config_path or get_default_config_path()
    hostname = socket.gethostname() or "Linux-Host"
    final_name = (agent_name or f"{hostname} ({platform.system()})").strip()
    fingerprint = compute_machine_fingerprint()

    client = BackendClient(clean_url, timeout=45)
    try:
        access_token, user = _login_with_retry(client, email, password)
    except BackendAPIError as exc:
        raise RuntimeError(f"Authentication failed: {exc}") from exc

    try:
        agent_id, device_token = _call_with_retry(
            lambda: client.create_agent(
                access_token,
                agent_name=final_name,
                machine_fingerprint=fingerprint,
            )
        )
    finally:
        # Immediately revoke the short-lived user session so only the scoped device token stays on disk
        client.logout(access_token)

    creds = {
        "server_url": clean_url,
        "agent_id": agent_id,
        "agent_name": final_name,
        "device_token": device_token,
        "machine_fingerprint": fingerprint,
        "owner_email": user.get("email"),
    }
    save_agent_credentials(target_path, creds)
    return creds


def rotate_saved_agent_credential(
    email: str,
    password: str,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Authenticate as user, rotate the saved device credential on the backend, and save locally."""
    target_path = config_path or get_default_config_path()
    existing = load_agent_credentials(target_path)
    if not existing or not existing.get("agent_id"):
        raise RuntimeError("No registered agent credentials found locally. Run --register first.")

    client = BackendClient(existing["server_url"], timeout=45)
    try:
        access_token, _ = _login_with_retry(client, email, password)
    except BackendAPIError as exc:
        raise RuntimeError(f"Authentication failed: {exc}") from exc

    try:
        new_token = _call_with_retry(lambda: client.rotate_agent(access_token, int(existing["agent_id"])))
    finally:
        client.logout(access_token)

    existing["device_token"] = new_token
    save_agent_credentials(target_path, existing)
    return existing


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


def send_heartbeat(server_url: str, token: str, timeout: int = 30) -> dict[str, Any]:
    """Send a lightweight heartbeat to update the device's Online status."""
    base_url = validate_ingest_url(server_url)
    endpoint = f"{base_url}/api/devices/heartbeat"

    def _post() -> dict[str, Any]:
        request = urllib.request.Request(
            endpoint,
            data=b"{}",
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token.strip()}",
                "User-Agent": "SystemPulse-Agent/1.1",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return json.loads(body)

    return _call_with_retry(_post)


def send_payload(server_url: str, token: str, payload: dict[str, Any], timeout: int = 30) -> dict[str, Any]:
    """Send telemetry JSON to the authenticated backend metrics endpoint."""
    base_url = validate_ingest_url(server_url)
    endpoint = f"{base_url}/api/metrics"
    data = json.dumps(payload).encode("utf-8")

    def _post() -> dict[str, Any]:
        request = urllib.request.Request(
            endpoint,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token.strip()}",
                "User-Agent": "SystemPulse-Agent/1.1",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return json.loads(body)

    return _call_with_retry(_post)


def _prompt_credentials() -> tuple[str, str]:
    """Obtain SystemPulse account email and password from env vars or secure prompt."""
    email = os.environ.get("SYSTEMPULSE_USER_EMAIL", "").strip()
    password = os.environ.get("SYSTEMPULSE_USER_PASSWORD", "")
    if not email:
        email = input("SystemPulse Account Email: ").strip()
    if not password:
        password = getpass.getpass("SystemPulse Account Password: ")
    return email, password


def main() -> int:
    parser = argparse.ArgumentParser(description="SystemPulse Local Telemetry Agent")
    parser.add_argument(
        "--server",
        default=os.environ.get("SYSTEMPULSE_BACKEND_URL", ""),
        help=f"Backend API URL (default on --register: {DEFAULT_BACKEND_URL})",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("SYSTEMPULSE_AGENT_TOKEN", ""),
        help="Optional explicit Device Bearer token (otherwise reads saved credentials)",
    )
    parser.add_argument(
        "--config",
        default="",
        help="Path to local credentials JSON (default: ~/.config/systempulse/agent_credentials.json)",
    )
    parser.add_argument("--register", action="store_true", help="Register this machine once and save credentials")
    parser.add_argument("--rotate", action="store_true", help="Rotate the saved device credential on the backend")
    parser.add_argument("--agent-name", default="", help="Optional friendly name when registering this machine")
    parser.add_argument("--interval", type=int, default=15, help="Reporting interval in seconds (min 5)")
    parser.add_argument(
        "--services",
        default="",
        help="Comma-separated services to monitor (defaults to OS defaults)",
    )
    parser.add_argument("--once", action="store_true", help="Send one snapshot and exit")
    args = parser.parse_args()

    config_path = Path(args.config).expanduser() if args.config else get_default_config_path()

    if args.register:
        target_url = args.server.strip() or DEFAULT_BACKEND_URL
        email, password = _prompt_credentials()
        try:
            creds = register_agent_automatically(
                server_url=target_url,
                email=email,
                password=password,
                agent_name=args.agent_name or None,
                config_path=config_path,
            )
            print(
                f"Registered device '{creds['agent_name']}' (agent_id={creds['agent_id']}). "
                f"Credentials saved securely to {config_path} (mode 0600)."
            )
            return 0
        except (ValueError, RuntimeError, BackendAPIError) as exc:
            print(f"Registration error: {exc}", file=sys.stderr)
            return 1

    if args.rotate:
        email, password = _prompt_credentials()
        try:
            creds = rotate_saved_agent_credential(email=email, password=password, config_path=config_path)
            print(f"Rotated credential for '{creds['agent_name']}' and updated {config_path}.")
            return 0
        except (ValueError, RuntimeError, BackendAPIError) as exc:
            print(f"Rotation error: {exc}", file=sys.stderr)
            return 1

    saved = load_agent_credentials(config_path)
    server_url = args.server.strip() or (saved["server_url"] if saved else "")
    token = args.token.strip() or (saved["device_token"] if saved else "")

    if not server_url or not token:
        print(
            "Error: No saved agent credentials found. Run `python3 agent/remote_agent.py --register` "
            "or run `bash scripts/install_linux_agent.sh` once.",
            file=sys.stderr,
        )
        return 1

    try:
        validate_ingest_url(server_url)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    svc_list = [s.strip() for s in args.services.split(",") if s.strip()] or None
    interval = max(5, int(args.interval))
    prev_net: dict[str, Any] | None = None

    # Initial heartbeat (non-fatal if backend is briefly sleeping on Render free tier)
    try:
        send_heartbeat(server_url, token, timeout=20)
    except (urllib.error.URLError, OSError, ValueError):
        pass

    while True:
        try:
            payload, prev_net = build_agent_payload(svc_list, previous_net_reading=prev_net)
            resp = send_payload(server_url, token, payload, timeout=25)
            print(f"[{payload['snapshot']['recorded_at']}] Sent OK -> status={resp.get('overall_status')}", flush=True)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            print(f"HTTP error {exc.code}: {err_body}", file=sys.stderr, flush=True)
            if exc.code == 401 and args.once:
                return 1
        except (urllib.error.URLError, OSError, ValueError) as exc:
            print(f"Connection error (will retry in {interval}s): {exc}", file=sys.stderr, flush=True)

        if args.once:
            break
        time.sleep(interval)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
