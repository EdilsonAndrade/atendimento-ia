"""Adapter Postgres de `PresenceSettingsRepository` (D1) — Infrastructure layer."""
import psycopg
from psycopg.rows import dict_row

from infrastructure.connection import DB_URI
from modules.presence_confirmation.domain.booking import PresenceSettings

_FIELDS = (
    "enabled", "lead_hours", "retry_hours", "deadline_hours", "timezone", "quiet_start_hour",
    "quiet_end_hour", "meta_template_name", "meta_template_language", "site_chat_url",
)


class TenantNotFoundError(Exception):
    pass


class PostgresPresenceSettingsRepository:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0, row_factory=dict_row)

    def get(self, tenant_id: str) -> PresenceSettings | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {', '.join(_FIELDS)} FROM tenant_presence_settings WHERE tenant_id = %s",
                    (tenant_id,),
                )
                row = cur.fetchone()
                return PresenceSettings(**row) if row else None

    def list_enabled(self) -> dict[str, PresenceSettings]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT tenant_id, {', '.join(_FIELDS)} FROM tenant_presence_settings WHERE enabled")
                return {row.pop("tenant_id"): PresenceSettings(**row) for row in cur.fetchall()}

    def tenant_exists(self, tenant_id: str) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM tenants WHERE id = %s", (tenant_id,))
                return cur.fetchone() is not None

    def save(self, tenant_id: str, settings: PresenceSettings) -> None:
        values = settings.as_dict()
        columns = ", ".join(_FIELDS)
        placeholders = ", ".join(["%s"] * len(_FIELDS))
        updates = ", ".join(f"{f} = EXCLUDED.{f}" for f in _FIELDS)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO tenant_presence_settings (tenant_id, {columns}, updated_at)
                    VALUES (%s, {placeholders}, now())
                    ON CONFLICT (tenant_id) DO UPDATE SET {updates}, updated_at = now()
                    """,
                    (tenant_id, *[values[f] for f in _FIELDS]),
                )
