"""SystemPulse FastAPI Backend API.

Provides authenticated endpoints for:
- Backend health checks (`GET /health`)
- User authentication (`/api/v1/auth/...`)
- Device registration, heartbeat, listing, and metrics ingestion/retrieval:
  - `POST /api/devices/register`
  - `POST /api/devices/heartbeat`
  - `POST /api/metrics`
  - `GET /api/devices`
  - `GET /api/devices/{device_id}/metrics`
  - Plus `/api/v1/...` dashboard compatibility routes
"""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, status

# Ensure parent systempulse/ directory is importable regardless of working directory
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from auth import authenticate_user, register_user  # noqa: E402
from backend.db import (  # noqa: E402
    initialize_backend_database,
    is_ephemeral_render_filesystem,
    resolve_backend_db_target,
)
from sqlalchemy import text  # noqa: E402
from config import get_database_backend_info  # noqa: E402
from backend.schemas import (  # noqa: E402
    CreateAgentRequest,
    IngestPayload,
    LoginRequest,
    MonitoringConfigUpdate,
    RegisterRequest,
)
from database import (  # noqa: E402
    DatabaseError,
    authenticate_remote_agent_token,
    cleanup_old_records,
    create_remote_agent,
    create_user_session,
    get_alert_history,
    get_connection,
    get_device_for_user,
    get_metrics_history,
    get_monitoring_config,
    get_remote_agent_snapshot,
    get_user_by_session_token,
    list_remote_agents,
    revoke_remote_agent,
    revoke_user_session,
    rotate_remote_agent_token,
    touch_remote_agent_heartbeat,
    update_monitoring_config,
)
from ingestion_server import process_ingest_payload  # noqa: E402
from services import validate_service_name  # noqa: E402


def _extract_bearer_token(authorization: str | None) -> str:
    """Extract Bearer token from an Authorization header or raise 401."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization Bearer token.",
        )
    token = authorization[len("Bearer ") :].strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Empty Bearer token.",
        )
    return token


def get_current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Dependency enforcing authenticated user sessions on dashboard API routes."""
    raw_token = _extract_bearer_token(authorization)
    db_target = resolve_backend_db_target()
    user = get_user_by_session_token(raw_token, db_path=db_target)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session token.",
        )
    return user


def get_current_agent(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Dependency enforcing authenticated device Bearer tokens on agent routes."""
    raw_token = _extract_bearer_token(authorization)
    db_target = resolve_backend_db_target()
    agent = authenticate_remote_agent_token(raw_token, db_path=db_target)
    if agent is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked device token.",
        )
    return agent


def create_app() -> FastAPI:
    """Create and configure the SystemPulse FastAPI application."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        initialize_backend_database()
        yield

    application = FastAPI(
        title="SystemPulse Backend API",
        description="Authenticated telemetry ingestion and retrieval API for SystemPulse.",
        version="1.1.0",
        lifespan=lifespan,
    )

    @application.get("/health")
    def health_check(check_db: bool = Query(default=False)) -> dict[str, Any]:
        db_target = resolve_backend_db_target()
        db_info = get_database_backend_info()
        payload: dict[str, Any] = {
            "status": "ok",
            "storage_mode": "ephemeral_warning" if is_ephemeral_render_filesystem(db_target) else "persistent",
            "database_backend": db_info["backend"],
        }
        if check_db:
            try:
                with get_connection(db_target) as conn:
                    conn.execute(text("SELECT 1"))
                payload["database_connected"] = True
            except DatabaseError as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Database connectivity check failed.",
                ) from exc
        return payload

    # ------------------------------------------------------------------
    # User Authentication Endpoints
    # ------------------------------------------------------------------

    @application.post("/api/v1/auth/register", status_code=status.HTTP_201_CREATED)
    def api_register(body: RegisterRequest) -> dict[str, Any]:
        db_target = resolve_backend_db_target()
        ok, msg, user_id = register_user(
            full_name=body.full_name,
            email=body.email,
            password=body.password,
            confirm_password=body.confirm_password,
            db_path=db_target,
        )
        if not ok:
            code = status.HTTP_409_CONFLICT if "already exists" in msg.lower() else status.HTTP_400_BAD_REQUEST
            raise HTTPException(status_code=code, detail=msg)
        return {"message": msg, "user_id": user_id}

    @application.post("/api/v1/auth/login")
    def api_login(body: LoginRequest) -> dict[str, Any]:
        db_target = resolve_backend_db_target()
        ok, msg, user = authenticate_user(email=body.email, password=body.password, db_path=db_target)
        if not ok or user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=msg)
        access_token = create_user_session(user["id"], db_path=db_target)
        return {"message": msg, "access_token": access_token, "token_type": "bearer", "user": user}

    @application.post("/api/v1/auth/logout")
    def api_logout(authorization: str | None = Header(default=None)) -> dict[str, str]:
        token = _extract_bearer_token(authorization)
        revoke_user_session(token, db_path=resolve_backend_db_target())
        return {"message": "Logged out."}

    @application.get("/api/v1/auth/me")
    def api_me(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"user": current_user}

    # ------------------------------------------------------------------
    # Monitoring Configuration Endpoints
    # ------------------------------------------------------------------

    @application.get("/api/v1/config")
    def api_get_config(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return get_monitoring_config(current_user["id"], db_path=resolve_backend_db_target())

    @application.put("/api/v1/config")
    def api_update_config(
        body: MonitoringConfigUpdate,
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        invalid_svcs = [s for s in body.monitored_services if not validate_service_name(s)]
        if invalid_svcs:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid service names: {', '.join(invalid_svcs)}",
            )
        db_target = resolve_backend_db_target()
        update_monitoring_config(current_user["id"], body.model_dump(), db_path=db_target)
        return get_monitoring_config(current_user["id"], db_path=db_target)

    @application.post("/api/v1/retention/cleanup")
    def api_cleanup(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        db_target = resolve_backend_db_target()
        cfg = get_monitoring_config(current_user["id"], db_path=db_target)
        deleted = cleanup_old_records(current_user["id"], int(cfg["retention_days"]), db_path=db_target)
        return {"retention_days": cfg["retention_days"], "deleted": deleted}

    # ------------------------------------------------------------------
    # Standard Device & Metrics API Endpoints
    # ------------------------------------------------------------------

    @application.get("/api/devices")
    @application.get("/api/v1/agents")
    def api_list_devices(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        agents = list_remote_agents(current_user["id"], db_path=resolve_backend_db_target())
        return {"devices": agents, "agents": agents}

    @application.post("/api/devices/register", status_code=status.HTTP_201_CREATED)
    @application.post("/api/v1/agents", status_code=status.HTTP_201_CREATED)
    def api_register_device(
        body: CreateAgentRequest,
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        agent_id, raw_token = create_remote_agent(
            current_user["id"],
            body.agent_name,
            machine_fingerprint=body.machine_fingerprint,
            db_path=resolve_backend_db_target(),
        )
        return {
            "agent_id": agent_id,
            "agent_name": body.agent_name.strip(),
            "token": raw_token,
        }

    @application.post("/api/devices/{agent_id}/rotate")
    def api_rotate_device_token(
        agent_id: int,
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        ok, new_token = rotate_remote_agent_token(
            current_user["id"],
            agent_id,
            db_path=resolve_backend_db_target(),
        )
        if not ok or not new_token:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active device not found.")
        return {"agent_id": agent_id, "token": new_token}

    @application.post("/api/devices/heartbeat")
    def api_device_heartbeat(current_agent: dict[str, Any] = Depends(get_current_agent)) -> dict[str, Any]:
        last_seen_at = touch_remote_agent_heartbeat(
            agent_id=int(current_agent["id"]),
            user_id=int(current_agent["user_id"]),
            db_path=resolve_backend_db_target(),
        )
        return {
            "status": "ok",
            "agent_id": current_agent["id"],
            "connection_status": "Online",
            "last_seen_at": last_seen_at,
        }

    @application.post("/api/v1/agents/{agent_id}/revoke")
    def api_revoke_agent(
        agent_id: int,
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, str]:
        revoked = revoke_remote_agent(current_user["id"], agent_id, db_path=resolve_backend_db_target())
        if not revoked:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found.")
        return {"message": "Agent token revoked."}

    @application.get("/api/v1/agents/{agent_id}/snapshot")
    def api_get_agent_snapshot(
        agent_id: int,
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        snap = get_remote_agent_snapshot(current_user["id"], agent_id, db_path=resolve_backend_db_target())
        if snap is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No telemetry snapshot available for this agent yet.",
            )
        return snap

    @application.get("/api/devices/{device_id}/metrics")
    @application.get("/api/v1/devices/{device_id}/metrics")
    def api_get_device_metrics(
        device_id: int,
        hours: int | None = Query(default=None, ge=1, le=24 * 365),
        limit: int = Query(default=500, ge=1, le=5000),
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        db_target = resolve_backend_db_target()
        device = get_device_for_user(current_user["id"], device_id, db_path=db_target)
        if device is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
        metrics = get_metrics_history(current_user["id"], device_id=device_id, hours=hours, limit=limit, db_path=db_target)
        return {"device_id": device_id, "metrics": metrics}

    @application.get("/api/v1/devices/{device_id}/alerts")
    def api_get_device_alerts(
        device_id: int,
        severity: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=5000),
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        db_target = resolve_backend_db_target()
        device = get_device_for_user(current_user["id"], device_id, db_path=db_target)
        if device is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found.")
        alerts = get_alert_history(
            current_user["id"],
            device_id=device_id,
            severity=severity,
            limit=limit,
            db_path=db_target,
        )
        return {"device_id": device_id, "alerts": alerts}

    # ------------------------------------------------------------------
    # Device Telemetry Ingestion (Device Bearer Token Auth)
    # ------------------------------------------------------------------

    @application.post("/api/metrics")
    @application.post("/api/v1/ingest")
    def api_ingest(
        body: IngestPayload,
        authorization: str | None = Header(default=None),
        _current_agent: dict[str, Any] = Depends(get_current_agent),
    ) -> dict[str, Any]:
        raw_token = _extract_bearer_token(authorization)
        status_code, result = process_ingest_payload(
            raw_token,
            body.model_dump(),
            db_path=resolve_backend_db_target(),
        )
        if status_code != status.HTTP_200_OK:
            raise HTTPException(status_code=status_code, detail=result.get("error", "Ingest rejected"))
        return result

    return application


app = create_app()
