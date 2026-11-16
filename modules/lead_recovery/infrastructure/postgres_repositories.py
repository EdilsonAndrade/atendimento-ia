"""Adapters Postgres da recuperação de leads (D3) — Infrastructure layer.

`follow_up_queue` (migration 0009) com `last_attempt_at`/`closed_reason` (0020) e
`tenant_recovery_settings` (0020). Toda transição é UPDATE condicional (compare-and-set).
"""
from datetime import datetime

import psycopg
from psycopg.rows import dict_row

from infrastructure.connection import DB_URI
from modules.lead_recovery.domain.recovery import RecoveryEntry, RecoverySettings

_ACTIVE = ["pendente", "aprovado", "enviado"]
_SETTINGS_FIELDS = (
    "enabled", "mode", "first_attempt_hours", "second_attempt_hours", "meta_template_name", "meta_template_language",
)


class _Pg:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0, row_factory=dict_row)

    def _all(self, sql: str, params=()) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()

    def _exec(self, sql: str, params=()) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.rowcount


class PostgresRecoveryQueueRepository(_Pg):
    def list_candidates(self, tenant_ids: list[str],
                        statuses_by_tenant: dict[str, tuple[str, ...]]) -> list[RecoveryEntry]:
        if not tenant_ids:
            return []
        rows = self._all(
            """
            SELECT id, tenant_id, base_thread_id, outcome, draft_message, status, attempts,
                   last_attempt_at, created_at
            FROM follow_up_queue
            WHERE tenant_id = ANY(%s) AND status = ANY(%s) AND attempts < 2
              AND outcome IN ('pensando', 'sem_resposta')
              AND draft_message IS NOT NULL AND btrim(draft_message) <> ''
            ORDER BY created_at
            LIMIT 2000
            """,
            (tenant_ids, _ACTIVE),
        )
        entries = [RecoveryEntry(**r) for r in rows]
        return [e for e in entries if e.status in statuses_by_tenant.get(e.tenant_id, ())]

    def claim_attempt(self, entry_id: int, expected_attempts: int, from_statuses: tuple[str, ...],
                      now: datetime) -> bool:
        return self._exec(
            """
            UPDATE follow_up_queue
            SET attempts = attempts + 1, last_attempt_at = %s, status = 'enviado'
            WHERE id = %s AND attempts = %s AND status = ANY(%s)
            """,
            (now, entry_id, expected_attempts, list(from_statuses)),
        ) == 1

    def release_attempt(self, entry_id: int, claimed_attempts: int, previous_status: str,
                        previous_last_attempt_at: datetime | None) -> bool:
        return self._exec(
            """
            UPDATE follow_up_queue
            SET attempts = attempts - 1, last_attempt_at = %s, status = %s
            WHERE id = %s AND attempts = %s AND status = 'enviado'
            """,
            (previous_last_attempt_at, previous_status, entry_id, claimed_attempts),
        ) == 1

    def close(self, entry_id: int, status: str, reason: str) -> bool:
        return self._exec(
            "UPDATE follow_up_queue SET status = %s, closed_reason = %s WHERE id = %s AND status = ANY(%s)",
            (status, reason, entry_id, _ACTIVE),
        ) == 1


class PostgresRecoverySettingsRepository(_Pg):
    def get(self, tenant_id: str) -> RecoverySettings | None:
        rows = self._all(
            f"SELECT {', '.join(_SETTINGS_FIELDS)} FROM tenant_recovery_settings WHERE tenant_id = %s", (tenant_id,)
        )
        return RecoverySettings(**rows[0]) if rows else None

    def list_enabled(self) -> dict[str, RecoverySettings]:
        rows = self._all(f"SELECT tenant_id, {', '.join(_SETTINGS_FIELDS)} FROM tenant_recovery_settings WHERE enabled")
        return {r.pop("tenant_id"): RecoverySettings(**r) for r in rows}

    def save(self, tenant_id: str, settings: RecoverySettings) -> None:
        values = settings.as_dict()
        cols = ", ".join(_SETTINGS_FIELDS)
        updates = ", ".join(f"{f} = EXCLUDED.{f}" for f in _SETTINGS_FIELDS)
        self._exec(
            f"""INSERT INTO tenant_recovery_settings (tenant_id, {cols}, updated_at)
                VALUES (%s, {', '.join(['%s'] * len(_SETTINGS_FIELDS))}, now())
                ON CONFLICT (tenant_id) DO UPDATE SET {updates}, updated_at = now()""",
            (tenant_id, *[values[f] for f in _SETTINGS_FIELDS]),
        )


class PostgresCustomerActivity(_Pg):
    """Agendamento ativo (D1) e fila de espera ativa (D2) do mesmo telefone (8 últimos dígitos)."""

    def has_active_booking(self, tenant_id: str, phone: str, now: datetime) -> bool:
        return bool(self._all(
            """
            SELECT 1 FROM booking_records
            WHERE tenant_id = %s AND status IN ('agendado', 'confirmado', 'nao_confirmou') AND start_at > %s
              AND right(regexp_replace(coalesce(cliente_telefone, ''), '\\D', '', 'g'), 8) = right(%s, 8)
            LIMIT 1
            """,
            (tenant_id, now, "".join(ch for ch in phone if ch.isdigit())),
        ))

    def in_waitlist(self, tenant_id: str, phone: str, now: datetime) -> bool:
        return bool(self._all(
            """
            SELECT 1 FROM waitlist_entries
            WHERE tenant_id = %s AND status = 'ativo' AND expires_at > %s
              AND right(regexp_replace(coalesce(cliente_telefone, ''), '\\D', '', 'g'), 8) = right(%s, 8)
            LIMIT 1
            """,
            (tenant_id, now, "".join(ch for ch in phone if ch.isdigit())),
        ))
