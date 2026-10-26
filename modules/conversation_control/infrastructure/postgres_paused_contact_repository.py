"""Adapter Postgres de `paused_contacts` (migration `0015_conv_control`)."""
from datetime import datetime

import psycopg

from infrastructure.connection import DB_URI
from modules.conversation_control.domain.paused_contact import PausedContact

_SELECT = "SELECT tenant_id, phone, reason, paused_until, created_at, updated_at FROM paused_contacts"


def _to_contact(row) -> PausedContact:
    return PausedContact(
        tenant_id=row[0], phone=row[1], reason=row[2], paused_until=row[3], created_at=row[4], updated_at=row[5]
    )


class PostgresPausedContactRepository:
    def get(self, tenant_id: str, phone: str) -> PausedContact | None:
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(f"{_SELECT} WHERE tenant_id = %s AND phone = %s", (tenant_id, phone))
                row = cur.fetchone()
        return _to_contact(row) if row else None

    def upsert(self, tenant_id: str, phone: str, reason: str, paused_until: datetime | None) -> None:
        # `created_at` marca o início da pausa atual: renova quando o motivo muda.
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO paused_contacts (tenant_id, phone, reason, paused_until)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (tenant_id, phone) DO UPDATE SET
                        created_at = CASE
                            WHEN paused_contacts.reason = EXCLUDED.reason
                                 AND (paused_contacts.paused_until IS NULL OR paused_contacts.paused_until > now())
                            THEN paused_contacts.created_at
                            ELSE now()
                        END,
                        reason = EXCLUDED.reason,
                        paused_until = EXCLUDED.paused_until,
                        updated_at = now()
                    """,
                    (tenant_id, phone, reason, paused_until),
                )

    def list_active(self, tenant_id: str, now: datetime) -> list[PausedContact]:
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    {_SELECT}
                    WHERE tenant_id = %s AND (paused_until IS NULL OR paused_until > %s)
                    ORDER BY created_at DESC
                    """,
                    (tenant_id, now),
                )
                rows = cur.fetchall()
        return [_to_contact(row) for row in rows]

    def delete(self, tenant_id: str, phone: str, reason: str | None = None) -> bool:
        query = "DELETE FROM paused_contacts WHERE tenant_id = %s AND phone = %s"
        params: list = [tenant_id, phone]
        if reason is not None:
            query += " AND reason = %s"
            params.append(reason)
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                return cur.rowcount > 0
