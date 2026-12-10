"""Adapters Postgres do lembrete de retorno (D4) — Infrastructure layer (migration 0021)."""
from datetime import date, datetime

import psycopg
from psycopg.rows import dict_row

from infrastructure.connection import DB_URI
from modules.presence_confirmation.domain.booking import BookingRecord
from modules.presence_confirmation.infrastructure.postgres_booking_repository import _COLUMNS
from modules.return_reminder.domain.models import REMINDER_SENDING, ReturnService, ReturnSettings

_SAME_PHONE = "right(regexp_replace(coalesce(cliente_telefone, ''), '\\D', '', 'g'), 8) = right(%s, 8)"


def _digits(phone: str | None) -> str:
    return "".join(ch for ch in (phone or "") if ch.isdigit())


class _Pg:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0, row_factory=dict_row)

    def _all(self, sql: str, params=()) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall() if cur.description else []


class PostgresReturnSettingsRepository(_Pg):
    def get(self, tenant_id: str) -> ReturnSettings | None:
        rows = self._all(
            "SELECT enabled, meta_template_name, meta_template_language FROM tenant_return_settings WHERE tenant_id = %s",
            (tenant_id,),
        )
        services = self._services([tenant_id]).get(tenant_id, ())
        if not rows:
            return ReturnSettings(services=services) if services else None
        return ReturnSettings(**rows[0], services=services)

    def list_enabled(self) -> dict[str, ReturnSettings]:
        rows = self._all(
            "SELECT tenant_id, enabled, meta_template_name, meta_template_language FROM tenant_return_settings WHERE enabled"
        )
        services = self._services([r["tenant_id"] for r in rows])
        return {r["tenant_id"]: ReturnSettings(
            enabled=r["enabled"], meta_template_name=r["meta_template_name"],
            meta_template_language=r["meta_template_language"], services=services.get(r["tenant_id"], ()),
        ) for r in rows}

    def _services(self, tenant_ids: list[str]) -> dict[str, tuple[ReturnService, ...]]:
        if not tenant_ids:
            return {}
        out: dict[str, list[ReturnService]] = {}
        for r in self._all(
            "SELECT tenant_id, servico, interval_days FROM tenant_return_services WHERE tenant_id = ANY(%s) ORDER BY id",
            (tenant_ids,),
        ):
            out.setdefault(r["tenant_id"], []).append(ReturnService(r["servico"], r["interval_days"]))
        return {k: tuple(v) for k, v in out.items()}

    def save(self, tenant_id: str, settings: ReturnSettings) -> None:
        with self._connect() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO tenant_return_settings (tenant_id, enabled, meta_template_name,
                            meta_template_language, updated_at)
                        VALUES (%s, %s, %s, %s, now())
                        ON CONFLICT (tenant_id) DO UPDATE SET enabled = EXCLUDED.enabled,
                            meta_template_name = EXCLUDED.meta_template_name,
                            meta_template_language = EXCLUDED.meta_template_language, updated_at = now()
                        """,
                        (tenant_id, settings.enabled, settings.meta_template_name, settings.meta_template_language),
                    )
                    cur.execute("DELETE FROM tenant_return_services WHERE tenant_id = %s", (tenant_id,))
                    for s in settings.services:
                        cur.execute(
                            "INSERT INTO tenant_return_services (tenant_id, servico, interval_days) VALUES (%s, %s, %s)",
                            (tenant_id, s.servico, s.interval_days),
                        )


class PostgresReturnReminderRepository(_Pg):
    def list_past_bookings(self, tenant_id: str, start_from: datetime, start_to: datetime) -> list[BookingRecord]:
        rows = self._all(
            f"""SELECT {_COLUMNS} FROM booking_records
                WHERE tenant_id = %s AND status IN ('agendado', 'confirmado') AND start_at >= %s AND start_at < %s
                ORDER BY start_at LIMIT 2000""",
            (tenant_id, start_from, start_to),
        )
        return [BookingRecord(**r) for r in rows]

    def client_bookings_after(self, tenant_id: str, phone: str | None, email: str | None,
                              after: datetime) -> list[BookingRecord]:
        digits = _digits(phone)
        conds, params = [], [tenant_id, after]
        if len(digits) >= 8:
            conds.append(_SAME_PHONE)
            params.append(digits)
        if email and email.strip():
            conds.append("lower(cliente_email) = lower(%s)")
            params.append(email.strip())
        if not conds:
            return []
        rows = self._all(
            f"""SELECT {_COLUMNS} FROM booking_records
                WHERE tenant_id = %s AND start_at > %s
                  AND status IN ('agendado', 'confirmado', 'nao_confirmou') AND ({' OR '.join(conds)})
                ORDER BY start_at LIMIT 200""",
            tuple(params),
        )
        return [BookingRecord(**r) for r in rows]

    def claim(self, tenant_id: str, booking_id: int, servico: str, due: date) -> int | None:
        rows = self._all(
            """INSERT INTO return_reminders (tenant_id, booking_id, servico, due_date, status)
               VALUES (%s, %s, %s, %s, %s) ON CONFLICT (booking_id) DO NOTHING RETURNING id""",
            (tenant_id, booking_id, servico, due, REMINDER_SENDING),
        )
        return rows[0]["id"] if rows else None

    def finish(self, reminder_id: int, status: str, channel: str | None = None, reason: str | None = None) -> None:
        self._all(
            "UPDATE return_reminders SET status = %s, channel = %s, reason = %s, updated_at = now() WHERE id = %s",
            (status, channel, reason, reminder_id),
        )

    def release(self, reminder_id: int) -> None:
        self._all("DELETE FROM return_reminders WHERE id = %s AND status = %s", (reminder_id, REMINDER_SENDING))


class PostgresWaitlistLookup(_Pg):
    def in_waitlist(self, tenant_id: str, phone: str | None, email: str | None, now: datetime) -> bool:
        digits = _digits(phone)
        conds, params = [], [tenant_id, now]
        if len(digits) >= 8:
            conds.append(_SAME_PHONE)
            params.append(digits)
        if email and email.strip():
            conds.append("lower(cliente_email) = lower(%s)")
            params.append(email.strip())
        if not conds:
            return False
        return bool(self._all(
            f"""SELECT 1 FROM waitlist_entries WHERE tenant_id = %s AND status = 'ativo' AND expires_at > %s
                AND ({' OR '.join(conds)}) LIMIT 1""",
            tuple(params),
        ))
