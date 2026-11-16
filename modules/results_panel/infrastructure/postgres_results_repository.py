"""Adapter Postgres do painel de resultados (D5) — Infrastructure layer.

Cada métrica é um SELECT que devolve (métrica, quando aconteceu), sempre filtrado por
`tenant_id`: o tenant nunca enxerga números de outro. As mesmas consultas estão no
quickstart (specs/025-results-panel/quickstart.md) para conferência número a número.
"""
from datetime import datetime
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from infrastructure.connection import DB_URI

# Agendamento conta como resultado da recuperação/retorno se nasceu em até N dias do envio.
ATTRIBUTION_DAYS = 30

_SAME_CLIENT = """(
    (b0.cliente_telefone IS NOT NULL AND length(regexp_replace(b0.cliente_telefone, '\\D', '', 'g')) >= 8
     AND right(regexp_replace(coalesce(b.cliente_telefone, ''), '\\D', '', 'g'), 8)
       = right(regexp_replace(b0.cliente_telefone, '\\D', '', 'g'), 8))
    OR (b0.cliente_email IS NOT NULL AND lower(b.cliente_email) = lower(b0.cliente_email))
)"""

# Parâmetros de todas as consultas: %(t)s tenant, %(s)s início, %(e)s fim (exclusivo).
EVENT_QUERIES: dict[str, str] = {
    # D1: pedidos de confirmação enviados (um por agendamento, na data do último pedido)
    "confirmacao_enviada": """
        SELECT last_request_at AS at FROM booking_records
        WHERE tenant_id = %(t)s AND confirmation_requests_sent > 0
          AND last_request_at >= %(s)s AND last_request_at < %(e)s""",
    "confirmado": """
        SELECT status_changed_at AS at FROM booking_records
        WHERE tenant_id = %(t)s AND confirmation_requests_sent > 0 AND status = 'confirmado'
          AND status_changed_at >= %(s)s AND status_changed_at < %(e)s""",
    "cancelado_antecipado": """
        SELECT status_changed_at AS at FROM booking_records
        WHERE tenant_id = %(t)s AND confirmation_requests_sent > 0 AND status = 'cancelado'
          AND status_changed_at < start_at
          AND status_changed_at >= %(s)s AND status_changed_at < %(e)s""",
    "nao_confirmou": """
        SELECT status_changed_at AS at FROM booking_records
        WHERE tenant_id = %(t)s AND status = 'nao_confirmou'
          AND status_changed_at >= %(s)s AND status_changed_at < %(e)s""",
    # D2: vagas abertas e preenchimentos por tipo do candidato vencedor
    "vaga_aberta": """
        SELECT created_at AS at FROM slot_offers
        WHERE tenant_id = %(t)s AND created_at >= %(s)s AND created_at < %(e)s""",
    "preenchida_fila": """
        SELECT o.updated_at AS at FROM slot_offers o
        JOIN slot_offer_candidates c ON c.id = o.filled_by_candidate_id
        WHERE o.tenant_id = %(t)s AND o.status = 'preenchida' AND c.kind = 'fila'
          AND o.updated_at >= %(s)s AND o.updated_at < %(e)s""",
    "preenchida_adiantar": """
        SELECT o.updated_at AS at FROM slot_offers o
        JOIN slot_offer_candidates c ON c.id = o.filled_by_candidate_id
        WHERE o.tenant_id = %(t)s AND o.status = 'preenchida' AND c.kind = 'adiantar'
          AND o.updated_at >= %(s)s AND o.updated_at < %(e)s""",
    # D3: leads com tentativa enviada pelo robô (attempts > 0), na data da última tentativa
    "lead_contatado": """
        SELECT q.last_attempt_at AS at FROM follow_up_queue q
        WHERE q.tenant_id = %(t)s AND q.attempts > 0
          AND q.last_attempt_at >= %(s)s AND q.last_attempt_at < %(e)s""",
    "lead_respondeu": """
        SELECT q.last_attempt_at AS at FROM follow_up_queue q
        WHERE q.tenant_id = %(t)s AND q.attempts > 0
          AND q.closed_reason IN ('cliente respondeu', 'cliente agendou')
          AND q.last_attempt_at >= %(s)s AND q.last_attempt_at < %(e)s""",
    "lead_agendou": f"""
        SELECT q.last_attempt_at AS at FROM follow_up_queue q
        WHERE q.tenant_id = %(t)s AND q.attempts > 0
          AND q.last_attempt_at >= %(s)s AND q.last_attempt_at < %(e)s
          AND (q.closed_reason = 'cliente agendou' OR EXISTS (
                SELECT 1 FROM booking_records b
                WHERE b.tenant_id = q.tenant_id AND b.base_thread_id = q.base_thread_id
                  AND b.status <> 'cancelado' AND b.created_at > q.last_attempt_at
                  AND b.created_at <= q.last_attempt_at + interval '{ATTRIBUTION_DAYS} days'))""",
    # D4: lembretes enviados e os que viraram agendamento do mesmo cliente
    "retorno_enviado": """
        SELECT r.updated_at AS at FROM return_reminders r
        WHERE r.tenant_id = %(t)s AND r.status = 'enviado'
          AND r.updated_at >= %(s)s AND r.updated_at < %(e)s""",
    "retorno_agendou": f"""
        SELECT r.updated_at AS at FROM return_reminders r
        JOIN booking_records b0 ON b0.id = r.booking_id
        WHERE r.tenant_id = %(t)s AND r.status = 'enviado'
          AND r.updated_at >= %(s)s AND r.updated_at < %(e)s
          AND EXISTS (
                SELECT 1 FROM booking_records b
                WHERE b.tenant_id = r.tenant_id AND b.id <> b0.id AND b.status <> 'cancelado'
                  AND b.created_at > r.updated_at
                  AND b.created_at <= r.updated_at + interval '{ATTRIBUTION_DAYS} days'
                  AND {_SAME_CLIENT})""",
}

_DATA_SINCE = """
    SELECT min(at) AS at FROM (
        SELECT min(created_at) AS at FROM booking_records WHERE tenant_id = %(t)s
        UNION ALL SELECT min(created_at) FROM slot_offers WHERE tenant_id = %(t)s
        UNION ALL SELECT min(last_attempt_at) FROM follow_up_queue WHERE tenant_id = %(t)s AND attempts > 0
        UNION ALL SELECT min(created_at) FROM return_reminders WHERE tenant_id = %(t)s
    ) x"""


class PostgresResultsRepository:
    def _connect(self):
        return psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0, row_factory=dict_row)

    def _all(self, sql: str, params) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall() if cur.description else []

    def tenant_exists(self, tenant_id: str) -> bool:
        return bool(self._all("SELECT 1 FROM tenants WHERE id = %(t)s", {"t": tenant_id}))

    def timezone(self, tenant_id: str) -> str | None:
        rows = self._all("SELECT timezone FROM tenant_presence_settings WHERE tenant_id = %(t)s", {"t": tenant_id})
        return rows[0]["timezone"] if rows else None

    def events(self, tenant_id: str, start: datetime, end: datetime) -> list[tuple[str, datetime]]:
        sql = "\nUNION ALL\n".join(
            f"SELECT '{metric}' AS metric, at FROM ({query}) {metric}_q" for metric, query in EVENT_QUERIES.items()
        )
        return [(r["metric"], r["at"]) for r in self._all(sql, {"t": tenant_id, "s": start, "e": end})]

    def data_since(self, tenant_id: str) -> datetime | None:
        rows = self._all(_DATA_SINCE, {"t": tenant_id})
        return rows[0]["at"] if rows else None

    def get_average_ticket(self, tenant_id: str) -> Decimal | None:
        rows = self._all("SELECT average_ticket FROM tenant_results_settings WHERE tenant_id = %(t)s", {"t": tenant_id})
        return rows[0]["average_ticket"] if rows else None

    def set_average_ticket(self, tenant_id: str, value: Decimal | None) -> None:
        self._all(
            """
            INSERT INTO tenant_results_settings (tenant_id, average_ticket, updated_at)
            VALUES (%(t)s, %(v)s, now())
            ON CONFLICT (tenant_id) DO UPDATE SET average_ticket = EXCLUDED.average_ticket, updated_at = now()
            """,
            {"t": tenant_id, "v": value},
        )
