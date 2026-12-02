"""HTTPS API client used by the Streamlit Dashboard in Remote Backend Mode.

Enforces HTTPS for non-local backend URLs and uses Python's standard library
urllib.request with explicit timeouts and structured error reporting.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class BackendAPIError(Exception):
    """Raised when a FastAPI backend request fails or returns an error status."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def validate_backend_url(url: str) -> str:
    """Validate backend base URL and enforce HTTPS for non-local hosts."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise BackendAPIError("Backend URL must start with https:// (or http://localhost for local testing).")
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme == "http" and hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise BackendAPIError(
            "Refusing unencrypted HTTP connection to a remote backend. Use https://."
        )
    return url.rstrip("/")


class BackendClient:
    """Thin authenticated client for the SystemPulse FastAPI Backend."""

    def __init__(self, base_url: str, timeout: int = 10) -> None:
        self.base_url = validate_backend_url(base_url)
        self.timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        token: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json", "User-Agent": "SystemPulse-Dashboard/1.0"}
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token.strip()}"

        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw_err = exc.read().decode("utf-8", errors="replace")
            detail = f"Backend returned HTTP {exc.code}"
            try:
                err_json = json.loads(raw_err)
                if isinstance(err_json, dict) and err_json.get("detail"):
                    detail = str(err_json["detail"])
            except ValueError:
                pass
            raise BackendAPIError(detail, status_code=exc.code) from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise BackendAPIError(f"Unable to reach backend API: {exc}") from exc

    def register(self, full_name: str, email: str, password: str, confirm_password: str) -> tuple[bool, str]:
        try:
            res = self._request(
                "POST",
                "/api/v1/auth/register",
                payload={
                    "full_name": full_name,
                    "email": email,
                    "password": password,
                    "confirm_password": confirm_password,
                },
            )
            return True, str(res.get("message") or "Account registered successfully.")
        except BackendAPIError as exc:
            return False, str(exc)

    def login(self, email: str, password: str) -> tuple[bool, str, str | None, dict[str, Any] | None]:
        try:
            res = self._request(
                "POST",
                "/api/v1/auth/login",
                payload={"email": email, "password": password},
            )
            return True, str(res.get("message") or "Login successful."), res.get("access_token"), res.get("user")
        except BackendAPIError as exc:
            return False, str(exc), None, None

    def logout(self, token: str) -> None:
        try:
            self._request("POST", "/api/v1/auth/logout", token=token)
        except BackendAPIError:
            pass

    def get_config(self, token: str) -> dict[str, Any]:
        return self._request("GET", "/api/v1/config", token=token)

    def update_config(self, token: str, config_data: dict[str, Any]) -> dict[str, Any]:
        return self._request("PUT", "/api/v1/config", token=token, payload=config_data)

    def cleanup_retention(self, token: str) -> dict[str, Any]:
        return self._request("POST", "/api/v1/retention/cleanup", token=token)

    def list_agents(self, token: str) -> list[dict[str, Any]]:
        res = self._request("GET", "/api/devices", token=token)
        return list(res.get("devices", res.get("agents", [])))

    def create_agent(
        self,
        token: str,
        agent_name: str,
        machine_fingerprint: str | None = None,
    ) -> tuple[int, str]:
        payload: dict[str, Any] = {"agent_name": agent_name}
        if machine_fingerprint:
            payload["machine_fingerprint"] = machine_fingerprint
        res = self._request("POST", "/api/devices/register", token=token, payload=payload)
        return int(res["agent_id"]), str(res["token"])

    def rotate_agent(self, token: str, agent_id: int) -> str:
        res = self._request("POST", f"/api/devices/{int(agent_id)}/rotate", token=token)
        return str(res["token"])

    def revoke_agent(self, token: str, agent_id: int) -> None:
        self._request("POST", f"/api/v1/agents/{agent_id}/revoke", token=token)

    def get_agent_snapshot(self, token: str, agent_id: int) -> dict[str, Any] | None:
        try:
            return self._request("GET", f"/api/v1/agents/{agent_id}/snapshot", token=token)
        except BackendAPIError as exc:
            if exc.status_code == 404:
                return None
            raise

    def get_device_metrics(
        self,
        token: str,
        device_id: int,
        hours: int | None = 24,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        query = f"?limit={int(limit)}"
        if hours is not None and hours > 0:
            query += f"&hours={int(hours)}"
        res = self._request("GET", f"/api/v1/devices/{int(device_id)}/metrics{query}", token=token)
        return list(res.get("metrics", []))

    def get_device_alerts(
        self,
        token: str,
        device_id: int,
        severity: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        query = f"?limit={int(limit)}"
        if severity and severity != "ALL":
            query += f"&severity={urllib.parse.quote(severity)}"
        res = self._request("GET", f"/api/v1/devices/{int(device_id)}/alerts{query}", token=token)
        return list(res.get("alerts", []))
