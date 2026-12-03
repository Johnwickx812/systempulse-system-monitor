"""Pydantic request and response schemas for the SystemPulse FastAPI Backend."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=8, max_length=200)
    confirm_password: str = Field(..., min_length=8, max_length=200)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=1, max_length=200)


class CreateAgentRequest(BaseModel):
    agent_name: str = Field(..., min_length=2, max_length=80)
    machine_fingerprint: str | None = Field(default=None, min_length=8, max_length=128)


class MonitoringConfigUpdate(BaseModel):
    cpu_warning: float = Field(..., gt=0, lt=100)
    cpu_critical: float = Field(..., gt=0, le=100)
    ram_warning: float = Field(..., gt=0, lt=100)
    ram_critical: float = Field(..., gt=0, le=100)
    disk_warning: float = Field(..., gt=0, lt=100)
    disk_critical: float = Field(..., gt=0, le=100)
    refresh_interval_sec: int = Field(..., ge=5, le=300)
    auto_refresh: bool = False
    retention_days: int = Field(..., ge=1, le=365)
    monitored_services: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def validate_threshold_order(self) -> "MonitoringConfigUpdate":
        if self.cpu_warning >= self.cpu_critical:
            raise ValueError("cpu_warning must be lower than cpu_critical")
        if self.ram_warning >= self.ram_critical:
            raise ValueError("ram_warning must be lower than ram_critical")
        if self.disk_warning >= self.disk_critical:
            raise ValueError("disk_warning must be lower than disk_critical")
        return self


class IngestPayload(BaseModel):
    device_info: dict[str, Any]
    snapshot: dict[str, Any]
    services: list[dict[str, Any]] = Field(default_factory=list)
    processes: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_snapshot_sections(self) -> "IngestPayload":
        for section in ("cpu", "ram", "disk", "network", "uptime"):
            if not isinstance(self.snapshot.get(section), dict):
                raise ValueError(f"snapshot.{section} must be an object")
        if not self.device_info.get("hostname"):
            raise ValueError("device_info.hostname is required")

        pct_checks = (
            ("snapshot.cpu.usage_percent", self.snapshot["cpu"].get("usage_percent")),
            ("snapshot.ram.percent", self.snapshot["ram"].get("percent")),
            ("snapshot.disk.max_percent", self.snapshot["disk"].get("max_percent")),
        )
        for label, val in pct_checks:
            if val is not None:
                fval = float(val)
                if fval < 0.0 or fval > 100.0:
                    raise ValueError(f"{label} must be between 0 and 100")

        non_neg_checks = (
            ("snapshot.ram.used_bytes", self.snapshot["ram"].get("used_bytes")),
            ("snapshot.ram.total_bytes", self.snapshot["ram"].get("total_bytes")),
            ("snapshot.network.bytes_sent", self.snapshot["network"].get("bytes_sent")),
            ("snapshot.network.bytes_recv", self.snapshot["network"].get("bytes_recv")),
            ("snapshot.network.upload_bps", self.snapshot["network"].get("upload_bps")),
            ("snapshot.network.download_bps", self.snapshot["network"].get("download_bps")),
            ("snapshot.uptime.uptime_seconds", self.snapshot["uptime"].get("uptime_seconds")),
        )
        for label, val in non_neg_checks:
            if val is not None and float(val) < 0.0:
                raise ValueError(f"{label} must be non-negative")
        return self
