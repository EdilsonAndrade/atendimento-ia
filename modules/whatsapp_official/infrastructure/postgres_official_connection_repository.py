"""Adapter Postgres de `OfficialConnectionRepository` (EDI-133) — Infrastructure layer."""
import psycopg
from psycopg.rows import dict_row

from infrastructure.connection import DB_URI
from modules.whatsapp_official.domain.connection import OfficialConnection

_COLUMNS = (
    "tenant_id, waba_id, phone_number_id, onboarding_type, status, display_phone_number, verified_name, "
    "access_token_encrypted, pin_encrypted, error_message, connected_at"
)


def _to_entity(row: dict | None) -> OfficialConnection | None:
    return OfficialConnection(**row) if row else None


class PostgresOfficialConnectionRepository:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0, row_factory=dict_row)

    def _fetch_one(self, where: str, value: str) -> OfficialConnection | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {_COLUMNS} FROM tenant_whatsapp_connections WHERE {where} = %s", (value,))
                return _to_entity(cur.fetchone())

    def get_by_tenant(self, tenant_id: str) -> OfficialConnection | None:
        return self._fetch_one("tenant_id", tenant_id)

    def get_by_phone_number_id(self, phone_number_id: str) -> OfficialConnection | None:
        return self._fetch_one("phone_number_id", phone_number_id)

    def save(self, connection: OfficialConnection) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO tenant_whatsapp_connections ({_COLUMNS})
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (tenant_id) DO UPDATE SET
                        waba_id = EXCLUDED.waba_id,
                        phone_number_id = EXCLUDED.phone_number_id,
                        onboarding_type = EXCLUDED.onboarding_type,
                        status = EXCLUDED.status,
                        display_phone_number = EXCLUDED.display_phone_number,
                        verified_name = EXCLUDED.verified_name,
                        access_token_encrypted = EXCLUDED.access_token_encrypted,
                        pin_encrypted = EXCLUDED.pin_encrypted,
                        error_message = EXCLUDED.error_message,
                        connected_at = EXCLUDED.connected_at,
                        updated_at = now()
                    """,
                    (
                        connection.tenant_id,
                        connection.waba_id,
                        connection.phone_number_id,
                        connection.onboarding_type,
                        connection.status,
                        connection.display_phone_number,
                        connection.verified_name,
                        connection.access_token_encrypted,
                        connection.pin_encrypted,
                        connection.error_message,
                        connection.connected_at,
                    ),
                )

    def delete(self, tenant_id: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM tenant_whatsapp_connections WHERE tenant_id = %s", (tenant_id,))
