"""Canonical SQLAlchemy table definitions shared by SQLite, PostgreSQL, and Alembic.

Uses BigInteger for RAM and network byte counters so PostgreSQL never overflows
32-bit integer limits on systems with >2 GB of memory or high traffic counters.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
)

metadata = MetaData()

users_table = Table(
    "users",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("full_name", Text, nullable=False),
    Column("email", Text, nullable=False, unique=True),
    Column("password_hash", Text, nullable=False),
    Column("password_salt", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)

user_sessions_table = Table(
    "user_sessions",
    metadata,
    Column("token_hash", Text, primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("created_at", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
)

devices_table = Table(
    "devices",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("hostname", Text, nullable=False),
    Column("os_name", Text, nullable=False),
    Column("os_version", Text),
    Column("architecture", Text),
    Column("manufacturer", Text),
    Column("model", Text),
    Column("processor", Text),
    Column("cpu_cores", Integer),
    Column("total_ram_bytes", BigInteger),
    Column("os_username", Text),
    Column("is_admin", Integer, nullable=False, server_default="0"),
    Column("boot_time_utc", Text),
    Column("first_seen_at", Text, nullable=False),
    Column("last_seen_at", Text, nullable=False),
    UniqueConstraint("user_id", "hostname", "os_name", name="uq_devices_user_host_os"),
)

system_metrics_table = Table(
    "system_metrics",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("device_id", Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
    Column("recorded_at", Text, nullable=False),
    Column("cpu_percent", Float, nullable=False),
    Column("ram_percent", Float, nullable=False),
    Column("ram_used_bytes", BigInteger, nullable=False),
    Column("ram_total_bytes", BigInteger, nullable=False),
    Column("disk_percent", Float),
    Column("disk_details_json", Text),
    Column("net_bytes_sent", BigInteger, nullable=False),
    Column("net_bytes_recv", BigInteger, nullable=False),
    Column("net_upload_bps", Float, nullable=False),
    Column("net_download_bps", Float, nullable=False),
    Column("uptime_seconds", BigInteger),
    Column("overall_status", Text, nullable=False),
)

Index("idx_metrics_user_device_time", system_metrics_table.c.user_id, system_metrics_table.c.device_id, system_metrics_table.c.recorded_at.desc())

service_status_table = Table(
    "service_status",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("device_id", Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
    Column("recorded_at", Text, nullable=False),
    Column("service_name", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("details", Text),
)

Index("idx_services_user_device_time", service_status_table.c.user_id, service_status_table.c.device_id, service_status_table.c.recorded_at.desc())

alert_history_table = Table(
    "alert_history",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("device_id", Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
    Column("created_at", Text, nullable=False),
    Column("alert_type", Text, nullable=False),
    Column("metric_or_service", Text, nullable=False),
    Column("actual_value", Text, nullable=False),
    Column("threshold_value", Text, nullable=False),
    Column("severity", Text, nullable=False),
    Column("message", Text, nullable=False),
)

Index("idx_alerts_user_device_time", alert_history_table.c.user_id, alert_history_table.c.device_id, alert_history_table.c.created_at.desc())

alert_states_table = Table(
    "alert_states",
    metadata,
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("device_id", Integer, ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True),
    Column("target_key", Text, primary_key=True),
    Column("last_severity", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

monitoring_config_table = Table(
    "monitoring_config",
    metadata,
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("cpu_warning", Float, nullable=False),
    Column("cpu_critical", Float, nullable=False),
    Column("ram_warning", Float, nullable=False),
    Column("ram_critical", Float, nullable=False),
    Column("disk_warning", Float, nullable=False),
    Column("disk_critical", Float, nullable=False),
    Column("refresh_interval_sec", Integer, nullable=False),
    Column("auto_refresh", Integer, nullable=False, server_default="0"),
    Column("retention_days", Integer, nullable=False),
    Column("monitored_services", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

remote_agents_table = Table(
    "remote_agents",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("device_id", Integer, ForeignKey("devices.id", ondelete="SET NULL")),
    Column("agent_name", Text, nullable=False),
    Column("machine_fingerprint", Text),
    Column("token_hash", Text, nullable=False, unique=True),
    Column("token_prefix", Text, nullable=False),
    Column("last_seen_at", Text),
    Column("created_at", Text, nullable=False),
    Column("is_revoked", Integer, nullable=False, server_default="0"),
)

remote_snapshots_table = Table(
    "remote_snapshots",
    metadata,
    Column("agent_id", Integer, ForeignKey("remote_agents.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("device_id", Integer, ForeignKey("devices.id", ondelete="CASCADE"), nullable=False),
    Column("device_info_json", Text, nullable=False),
    Column("snapshot_json", Text, nullable=False),
    Column("services_json", Text, nullable=False),
    Column("processes_json", Text, nullable=False),
    Column("health_json", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

schema_migrations_table = Table(
    "schema_migrations",
    metadata,
    Column("version", Integer, primary_key=True),
    Column("name", Text, nullable=False),
    Column("applied_at", Text, nullable=False),
)
