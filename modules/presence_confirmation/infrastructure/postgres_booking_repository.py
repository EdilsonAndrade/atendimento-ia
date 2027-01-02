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
    RELEASE_THREADS,
    STATUS_AGENDADO,
    STATUSES_AWAITING_ACTION,
    STATUS_CANCELADO,
    STATUS_CONFIRMADO,
    STATUS_NAO_CONFIRMOU,
    STATUS_REMARCADO,
    BookingRecord,
    digits,
)

_COLUMNS = (
    "id, tenant_id, google_event_id, start_at, end_at, summary, cliente_nome, cliente_telefone, "
    "cliente_email, channel, base_thread_id, active_thread_id, status, confirmation_requests_sent, "
    "last_request_at, last_request_channel, link_nonce, rescheduled_from_event_id, "
    "rescheduled_to_event_id, status_changed_at, status_thread_id, wants_earlier, created_at, "
    "source, professional, reminders_sent, followup_sent"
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
                        cliente_telefone, cliente_email, channel, base_thread_id, active_thread_id,
                        source, professional, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()))
                    ON CONFLICT (tenant_id, google_event_id) DO NOTHING
                    RETURNING {_COLUMNS}
                    """,
                    (
                        record.tenant_id, record.google_event_id, record.start_at, record.end_at,
                        record.summary, record.cliente_nome, record.cliente_telefone, record.cliente_email,
                        record.channel, record.base_thread_id, record.active_thread_id,
                        record.source, record.professional, record.created_at,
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
                    WHERE status = ANY(%s) AND start_at > %s AND tenant_id = ANY(%s)
                    ORDER BY start_at
                    LIMIT 2000
                    """,
                    ([STATUS_AGENDADO, *STATUSES_AWAITING_ACTION], now, tenant_ids),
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

    def claim_request(
        self, booking_id: int, expected_sent: int, now: datetime,
        reminder_index: int | None = None, followup: bool = False,
    ) -> bool:
        """Claim do envio nº expected_sent+1. Grava junto qual envio foi (lembrete `i`
        → `reminders_sent = i+1`; segundo aviso → `followup_sent`)."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE booking_records
                    SET confirmation_requests_sent = confirmation_requests_sent + 1,
                        reminders_sent = COALESCE(%s, reminders_sent),
                        followup_sent = followup_sent OR %s,
                        last_request_at = %s, updated_at = now()
                    WHERE id = %s AND status = %s AND confirmation_requests_sent = %s
                    """,
                    (
                        None if reminder_index is None else reminder_index + 1, followup,
                        now, booking_id, STATUS_AGENDADO, expected_sent,
                    ),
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
                        updated_at = now()
                    WHERE id = %s
                    """,
                    # `exhausted` = canal `none`: a agenda (domain/schedule.py) para de tentar.
                    (channel, link_nonce, booking_id),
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

    def release_claim(
        self, booking_id: int, claimed_sent: int, previous_last_request_at: datetime | None,
        previous_reminders_sent: int | None = None, previous_followup_sent: bool | None = None,
    ) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE booking_records
                    SET confirmation_requests_sent = confirmation_requests_sent - 1,
                        reminders_sent = COALESCE(%s, reminders_sent),
                        followup_sent = COALESCE(%s, followup_sent),
                        last_request_at = %s, updated_at = now()
                    WHERE id = %s AND status = %s AND confirmation_requests_sent = %s
                    """,
                    (
                        previous_reminders_sent, previous_followup_sent, previous_last_request_at,
                        booking_id, STATUS_AGENDADO, claimed_sent,
                    ),
                )
                return cur.rowcount == 1

    # ------------------------------------------------------------------ EDI-141
    def list_between(self, tenant_id: str, start: datetime, end: datetime,
                     statuses: list[str] | None = None) -> list[BookingRecord]:
        """Agendamentos do tenant com início em [start, end) — lista do portal/admin."""
        where, params = "tenant_id = %s AND start_at >= %s AND start_at < %s", [tenant_id, start, end]
        if statuses:
            where += " AND status = ANY(%s)"
            params.append(statuses)
        return self._select(where, tuple(params), limit=2000)

    def list_by_source(self, tenant_id: str, source: str, start: datetime, end: datetime) -> list[BookingRecord]:
        return self._select(
            "tenant_id = %s AND source = %s AND start_at >= %s AND start_at < %s",
            (tenant_id, source, start, end), limit=2000,
        )

    def update_schedule(self, booking_id: int, start_at: datetime, end_at: datetime, summary: str | None,
                        cliente_nome: str | None, cliente_telefone: str | None, cliente_email: str | None,
                        professional: str | None) -> None:
        """Evento importado mudou no Google. Horário novo zera a sequência de lembretes."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE booking_records
                    SET confirmation_requests_sent = CASE WHEN start_at <> %(start)s AND status = %(ag)s
                                                          THEN 0 ELSE confirmation_requests_sent END,
                        reminders_sent = CASE WHEN start_at <> %(start)s AND status = %(ag)s
                                              THEN 0 ELSE reminders_sent END,
                        followup_sent = CASE WHEN start_at <> %(start)s AND status = %(ag)s
                                             THEN false ELSE followup_sent END,
                        last_request_at = CASE WHEN start_at <> %(start)s AND status = %(ag)s
                                               THEN NULL ELSE last_request_at END,
                        last_request_channel = CASE WHEN start_at <> %(start)s AND status = %(ag)s
                                                    THEN NULL ELSE last_request_channel END,
                        start_at = %(start)s, end_at = %(end)s, summary = %(summary)s,
                        cliente_nome = %(nome)s, cliente_telefone = %(tel)s,
                        cliente_email = COALESCE(%(email)s, cliente_email),
                        professional = COALESCE(%(prof)s, professional), updated_at = now()
                    WHERE id = %(id)s
                    """,
                    {"start": start_at, "end": end_at, "summary": summary, "nome": cliente_nome,
                     "tel": cliente_telefone, "email": cliente_email, "prof": professional,
                     "id": booking_id, "ag": STATUS_AGENDADO},
                )

    # ------------------------------------------------------------------ D2
    def _select(self, where: str, params: tuple, order: str = "start_at", limit: int = 1000) -> list[BookingRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {_COLUMNS} FROM booking_records WHERE {where} ORDER BY {order} LIMIT {limit}", params)
                return [_to_record(r) for r in cur.fetchall()]

    def last_released(self, tenant_id: str, phone: str, since: datetime) -> BookingRecord | None:
        suffix = digits(phone)[-8:]
        if len(suffix) < 8:
            return None
        rows = self._select(
            """
            tenant_id = %s AND status = %s AND status_thread_id = ANY(%s) AND status_changed_at >= %s
            AND right(regexp_replace(cliente_telefone, '[^0-9]', '', 'g'), 8) = %s
            AND NOT EXISTS (
                SELECT 1 FROM booking_records newer
                WHERE newer.tenant_id = booking_records.tenant_id AND newer.status = ANY(%s)
                  AND newer.created_at > booking_records.status_changed_at
                  AND right(regexp_replace(newer.cliente_telefone, '[^0-9]', '', 'g'), 8) = %s
            )
            """,
            (tenant_id, STATUS_CANCELADO, list(RELEASE_THREADS), since, suffix,
             [STATUS_AGENDADO, STATUS_CONFIRMADO], suffix),
            order="status_changed_at DESC", limit=1,
        )
        return rows[0] if rows else None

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
