"""Adapter Postgres de `BookingRepository` (D1) — Infrastructure layer.

As tabelas vêm da migration 0018_presence_confirm. Toda mudança de estado é um
UPDATE condicional (compare-and-set): com várias réplicas da API rodando o robô ao
mesmo tempo, só uma consegue cada transição.
"""
from datetime import datetime

import psycopg
from psycopg.rows import dict_row

from infrastructure.connection import DB_URI
from modules.presence_confirmation.domain.booking import (
    MAX_REQUESTS,
    STATUS_AGENDADO,
    STATUS_CANCELADO,
    STATUS_CONFIRMADO,
    STATUS_NAO_CONFIRMOU,
    STATUS_REMARCADO,
    BookingRecord,
)

_COLUMNS = (
    "id, tenant_id, google_event_id, start_at, end_at, summary, cliente_nome, cliente_telefone, "
    "cliente_email, channel, base_thread_id, active_thread_id, status, confirmation_requests_sent, "
    "last_request_at, last_request_channel, link_nonce, rescheduled_from_event_id, "
    "rescheduled_to_event_id, status_changed_at, status_thread_id, wants_earlier, created_at"
)


def _to_record(row: dict | None) -> BookingRecord | None:
    return BookingRecord(**row) if row else None


class PostgresBookingRepository:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0, row_factory=dict_row)

    def save(self, record: BookingRecord) -> BookingRecord | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO booking_records (
                        tenant_id, google_event_id, start_at, end_at, summary, cliente_nome,
                        cliente_telefone, cliente_email, channel, base_thread_id, active_thread_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (tenant_id, google_event_id) DO NOTHING
                    RETURNING {_COLUMNS}
                    """,
                    (
                        record.tenant_id, record.google_event_id, record.start_at, record.end_at,
                        record.summary, record.cliente_nome, record.cliente_telefone, record.cliente_email,
                        record.channel, record.base_thread_id, record.active_thread_id,
                    ),
                )
                return _to_record(cur.fetchone())

    def get(self, booking_id: int) -> BookingRecord | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {_COLUMNS} FROM booking_records WHERE id = %s", (booking_id,))
                return _to_record(cur.fetchone())

    def get_by_event(self, tenant_id: str, google_event_id: str) -> BookingRecord | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT {_COLUMNS} FROM booking_records WHERE tenant_id = %s AND google_event_id = %s",
                    (tenant_id, google_event_id),
                )
                return _to_record(cur.fetchone())

    def list_open(self, tenant_ids: list[str], now: datetime) -> list[BookingRecord]:
        if not tenant_ids:
            return []
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT {_COLUMNS} FROM booking_records
                    WHERE status = %s AND start_at > %s AND tenant_id = ANY(%s)
                    ORDER BY start_at
                    LIMIT 2000
                    """,
                    (STATUS_AGENDADO, now, tenant_ids),
                )
                return [_to_record(r) for r in cur.fetchall()]

    def list_recent(self, tenant_id: str, since: datetime) -> list[BookingRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT {_COLUMNS} FROM booking_records
                    WHERE tenant_id = %s
                      AND (start_at >= %s OR created_at >= %s OR status_changed_at >= %s)
                    ORDER BY start_at
                    LIMIT 500
                    """,
                    (tenant_id, since, since, since),
                )
                return [_to_record(r) for r in cur.fetchall()]

    def claim_request(self, booking_id: int, expected_sent: int, now: datetime) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE booking_records
                    SET confirmation_requests_sent = confirmation_requests_sent + 1,
                        last_request_at = %s, updated_at = now()
                    WHERE id = %s AND status = %s AND confirmation_requests_sent = %s
                    """,
                    (now, booking_id, STATUS_AGENDADO, expected_sent),
                )
                return cur.rowcount == 1

    def record_request(
        self, booking_id: int, channel: str, link_nonce: str | None = None, exhausted: bool = False
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE booking_records
                    SET last_request_channel = %s,
                        link_nonce = COALESCE(%s, link_nonce),
                        confirmation_requests_sent = CASE WHEN %s THEN GREATEST(confirmation_requests_sent, %s)
                                                          ELSE confirmation_requests_sent END,
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (channel, link_nonce, exhausted, MAX_REQUESTS, booking_id),
                )

    def change_status(
        self,
        booking_id: int,
        from_statuses: tuple[str, ...],
        to_status: str,
        now: datetime,
        clear_link_nonce: bool = False,
        expected_link_nonce: str | None = None,
        rescheduled_to_event_id: str | None = None,
        thread_id: str | None = None,
    ) -> bool:
        conditions = ["id = %s", "status = ANY(%s)"]
        params: list = [booking_id, list(from_statuses)]
        if expected_link_nonce is not None:
            conditions.append("link_nonce = %s")
            params.append(expected_link_nonce)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    UPDATE booking_records
                    SET status = %s, status_changed_at = %s, updated_at = now(),
                        link_nonce = CASE WHEN %s THEN NULL ELSE link_nonce END,
                        rescheduled_to_event_id = COALESCE(%s, rescheduled_to_event_id),
                        status_thread_id = %s
                    WHERE {' AND '.join(conditions)}
                    """,
                    (to_status, now, clear_link_nonce, rescheduled_to_event_id, thread_id, *params),
                )
                return cur.rowcount == 1

    def set_rescheduled_from(self, booking_id: int, event_id: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE booking_records SET rescheduled_from_event_id = %s, updated_at = now()
                    WHERE id = %s AND rescheduled_from_event_id IS NULL
                    """,
                    (event_id, booking_id),
                )

    def release_claim(self, booking_id: int, claimed_sent: int, previous_last_request_at: datetime | None) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE booking_records
                    SET confirmation_requests_sent = confirmation_requests_sent - 1,
                        last_request_at = %s, updated_at = now()
                    WHERE id = %s AND status = %s AND confirmation_requests_sent = %s
                    """,
                    (previous_last_request_at, booking_id, STATUS_AGENDADO, claimed_sent),
                )
                return cur.rowcount == 1

    # ------------------------------------------------------------------ D2
    def _select(self, where: str, params: tuple, order: str = "start_at", limit: int = 1000) -> list[BookingRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {_COLUMNS} FROM booking_records WHERE {where} ORDER BY {order} LIMIT {limit}", params)
                return [_to_record(r) for r in cur.fetchall()]

    def list_freed(self, tenant_ids: list[str], since: datetime, min_start: datetime) -> list[BookingRecord]:
        if not tenant_ids:
            return []
        return self._select(
            "tenant_id = ANY(%s) AND status = ANY(%s) AND status_changed_at >= %s AND start_at > %s",
            (tenant_ids, [STATUS_CANCELADO, STATUS_REMARCADO], since, min_start),
        )

    def list_wants_earlier(self, tenant_id: str, after_start: datetime) -> list[BookingRecord]:
        return self._select(
            "tenant_id = %s AND wants_earlier AND status = ANY(%s) AND start_at > %s",
            (tenant_id, [STATUS_AGENDADO, STATUS_CONFIRMADO], after_start), order="created_at, id",
        )

    def set_wants_earlier(self, booking_id: int) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE booking_records SET wants_earlier = true, updated_at = now() WHERE id = %s",
                    (booking_id,),
                )

    def list_no_shows(self, tenant_ids: list[str], min_start: datetime) -> list[BookingRecord]:
        if not tenant_ids:
            return []
        return self._select(
            "tenant_id = ANY(%s) AND status = %s AND start_at > %s",
            (tenant_ids, STATUS_NAO_CONFIRMOU, min_start),
        )
