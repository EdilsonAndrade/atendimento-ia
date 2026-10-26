"""Adapter Postgres do Protocol ConversationMessageRepository — Infrastructure layer.

A tabela `conversation_messages` é criada pela migration
`0009_conversation_followup` (migrations/versions/).
"""
from datetime import datetime

import psycopg

from infrastructure.connection import DB_URI
from modules.conversation_history.domain.conversation_message import ConversationMessage


class PostgresConversationMessageRepository:
    def save_turn(self, human: ConversationMessage, ai: ConversationMessage) -> None:
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO conversation_messages
                        (tenant_id, base_thread_id, active_thread_id, role, content, source)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (m.tenant_id, m.base_thread_id, m.active_thread_id, m.role, m.content, m.source)
                        for m in (human, ai)
                    ],
                )

    def list_by_thread(
        self,
        tenant_id: str,
        base_thread_id: str,
        limit: int = 200,
        before: datetime | None = None,
    ) -> list[ConversationMessage]:
        query = """
            SELECT tenant_id, base_thread_id, active_thread_id, role, content, created_at, source
            FROM conversation_messages
            WHERE tenant_id = %s AND base_thread_id = %s
        """
        params: list = [tenant_id, base_thread_id]
        if before is not None:
            query += " AND created_at < %s"
            params.append(before)
        query += " ORDER BY created_at ASC LIMIT %s"
        params.append(limit)

        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                rows = cur.fetchall()

        return [_to_message(row) for row in rows]

    def save_message(self, message: ConversationMessage, pending_context: bool = False) -> datetime:
        """Grava uma mensagem avulsa (EDI-134) e devolve o `created_at` do banco."""
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO conversation_messages
                        (tenant_id, base_thread_id, active_thread_id, role, content, source, pending_context)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING created_at
                    """,
                    (
                        message.tenant_id,
                        message.base_thread_id,
                        message.active_thread_id,
                        message.role,
                        message.content,
                        message.source,
                        pending_context,
                    ),
                )
                return cur.fetchone()[0]

    def claim_pending_context(self, tenant_id: str, base_thread_id: str) -> list[ConversationMessage]:
        """Marca como consumidas e devolve, em ordem, as mensagens que ainda não
        entraram no contexto do grafo (EDI-134). Atômico: duas chamadas
        concorrentes nunca devolvem a mesma mensagem."""
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE conversation_messages
                    SET pending_context = FALSE
                    WHERE tenant_id = %s AND base_thread_id = %s AND pending_context
                    RETURNING tenant_id, base_thread_id, active_thread_id, role, content, created_at, source, id
                    """,
                    (tenant_id, base_thread_id),
                )
                rows = sorted(cur.fetchall(), key=lambda row: (row[5], row[7]))
        return [_to_message(row) for row in rows]

    def count_since(self, tenant_id: str, base_thread_id: str, source: str, since: datetime) -> int:
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM conversation_messages
                    WHERE tenant_id = %s AND base_thread_id = %s AND source = %s AND created_at >= %s
                    """,
                    (tenant_id, base_thread_id, source, since),
                )
                return cur.fetchone()[0]

    def exists_with_content_since(
        self, tenant_id: str, base_thread_id: str, source: str, content: str, since: datetime
    ) -> bool:
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT 1 FROM conversation_messages
                    WHERE tenant_id = %s AND base_thread_id = %s AND source = %s
                      AND created_at >= %s AND content = %s
                    LIMIT 1
                    """,
                    (tenant_id, base_thread_id, source, since, content),
                )
                return cur.fetchone() is not None

    def purge_older_than(self, tenant_id: str, retention_days: int) -> int:
        with psycopg.connect(DB_URI, autocommit=True, prepare_threshold=0) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    DELETE FROM conversation_messages
                    WHERE tenant_id = %s AND created_at < NOW() - (%s * INTERVAL '1 day')
                    """,
                    (tenant_id, retention_days),
                )
                return cur.rowcount


def _to_message(row) -> ConversationMessage:
    return ConversationMessage(
        tenant_id=row[0],
        base_thread_id=row[1],
        active_thread_id=row[2],
        role=row[3],
        content=row[4],
        created_at=row[5],
        source=row[6],
    )
