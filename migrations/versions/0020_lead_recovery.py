"""lead_recovery: recuperação de quem conversou e não agendou (D3)

Revision ID: 0020_lead_recovery
Revises: 0019_waitlist
Create Date: 2026-11-16

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
D3: o Connect volta a falar, pelo WhatsApp, com quem perguntou e não marcou, usando a
fila de follow-up que já existe (`follow_up_queue`, outcome `pensando`/`sem_resposta`
com rascunho). Tentativa 1 em 24 h e tentativa 2 em 72 h depois da última mensagem
do cliente; para quando o cliente responde, agenda, entra na fila de espera, pede
opt-out ou a conversa está pausada.

- `follow_up_queue`: `last_attempt_at` e `closed_reason`; status ganha `encerrado`.
  `attempts` (já existia) é o contador do claim atômico das tentativas.
- `tenant_recovery_settings`: liga/desliga (padrão desligado), modo `aprovacao`
  (padrão, o PATCH de aprovação libera o envio) ou `automatico`, horas das
  tentativas e template da Meta.
- `conversation_messages.source` ganha `recovery`: o envio entra no histórico para o
  agente entender a resposta e não ser lido como humano assumindo a conversa.
- Textos em `system_prompts`, com fallback local em `prompts/system_prompt_loader.py`.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0020_lead_recovery"
down_revision: Union[str, None] = "0019_waitlist"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


RECOVERY_TEXTS = {
    "recovery_first_fallback": (
        "RECOVERY_FIRST_FALLBACK (tentativa 1 quando o rascunho não pode ser usado)",
        "Oi, {nome}! Vi que você conversou com a gente e não chegou a marcar um horário. "
        "Quer que eu veja as opções para você? É só responder aqui.",
    ),
    "recovery_second_attempt": (
        "RECOVERY_SECOND_ATTEMPT (tentativa 2, texto curto)",
        "Oi, {nome}! Ainda posso te ajudar a marcar um horário? É só responder esta mensagem.",
    ),
}

_SOURCES_OLD = "('lead', 'ai', 'external', 'human', 'presence')"
_SOURCES_NEW = "('lead', 'ai', 'external', 'human', 'presence', 'recovery')"
_STATUS_OLD = "('pendente', 'aprovado', 'enviado', 'descartado', 'opt_out')"
_STATUS_NEW = "('pendente', 'aprovado', 'enviado', 'descartado', 'opt_out', 'encerrado')"


def _status_constraint(conn) -> str | None:
    row = conn.exec_driver_sql(
        """
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'public.follow_up_queue'::regclass AND contype = 'c'
          AND position('(status)' in pg_get_constraintdef(oid)) > 0
        """
    ).fetchone()
    return row[0] if row else None


def _set_status_check(conn, values: str) -> None:
    name = _status_constraint(conn)
    if name:
        conn.exec_driver_sql(f'ALTER TABLE public.follow_up_queue DROP CONSTRAINT "{name}"')
    conn.exec_driver_sql(
        f"ALTER TABLE public.follow_up_queue ADD CONSTRAINT ck_follow_up_queue_status CHECK (status IN {values})"
    )


def _set_source_check(conn, values: str) -> None:
    conn.exec_driver_sql(
        "ALTER TABLE public.conversation_messages DROP CONSTRAINT IF EXISTS ck_conversation_messages_source"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE public.conversation_messages ADD CONSTRAINT ck_conversation_messages_source "
        f"CHECK (source IN {values})"
    )


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        """
        ALTER TABLE public.follow_up_queue
            ADD COLUMN IF NOT EXISTS last_attempt_at timestamptz NULL,
            ADD COLUMN IF NOT EXISTS closed_reason text NULL
        """
    )
    _set_status_check(conn, _STATUS_NEW)
    conn.exec_driver_sql(
        """
        CREATE INDEX IF NOT EXISTS ix_follow_up_queue_recovery
        ON public.follow_up_queue (tenant_id, status)
        WHERE status IN ('pendente', 'aprovado', 'enviado')
        """
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.tenant_recovery_settings (
            tenant_id character varying(50) PRIMARY KEY
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT false,
            mode character varying(12) NOT NULL DEFAULT 'aprovacao'
                CHECK (mode IN ('aprovacao', 'automatico')),
            first_attempt_hours integer NOT NULL DEFAULT 24,
            second_attempt_hours integer NOT NULL DEFAULT 72,
            meta_template_name text NULL,
            meta_template_language character varying(16) NOT NULL DEFAULT 'pt_BR',
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    _set_source_check(conn, _SOURCES_NEW)

    for prompt_key, (titulo, conteudo) in RECOVERY_TEXTS.items():
        conn.exec_driver_sql(
            """
            INSERT INTO public.system_prompts (prompt_key, titulo, current_version, last_version)
            VALUES (%(prompt_key)s, %(titulo)s, %(conteudo)s, %(conteudo)s)
            ON CONFLICT (prompt_key) DO NOTHING
            """,
            {"prompt_key": prompt_key, "titulo": titulo, "conteudo": conteudo},
        )


def downgrade() -> None:
    conn = op.get_bind()
    keys = ", ".join(f"'{k}'" for k in RECOVERY_TEXTS)
    conn.exec_driver_sql(f"DELETE FROM public.system_prompts WHERE prompt_key IN ({keys})")
    conn.exec_driver_sql("UPDATE public.conversation_messages SET source = 'ai' WHERE source = 'recovery'")
    _set_source_check(conn, _SOURCES_OLD)
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.tenant_recovery_settings")
    conn.exec_driver_sql("DROP INDEX IF EXISTS public.ix_follow_up_queue_recovery")
    conn.exec_driver_sql("UPDATE public.follow_up_queue SET status = 'descartado' WHERE status = 'encerrado'")
    _set_status_check(conn, _STATUS_OLD)
    conn.exec_driver_sql(
        "ALTER TABLE public.follow_up_queue DROP COLUMN IF EXISTS closed_reason, DROP COLUMN IF EXISTS last_attempt_at"
    )
