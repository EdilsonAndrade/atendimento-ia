"""conversation control: pausa humana, anti-loop, opt-out e histórico externo (EDI-134)

Revision ID: 0015_conv_control
Revises: 0014_wa_official_conn
Create Date: 2026-10-26

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
O webhook descartava toda mensagem `fromMe`, então a IA continuava respondendo
mesmo quando um humano entrava na conversa pelo celular, conversava em loop com
outros robôs e não sabia o que um disparo externo (Redrive) tinha dito.

- `tenants`: configurações por tenant (histórico externo, anti-loop e pausa
  humana), com os defaults combinados no ticket.
- `paused_contacts`: contatos em que a IA não responde — `human_takeover`,
  `anti_loop` ou `opt_out` (`paused_until` NULL = indefinido). Único por
  `tenant_id + phone`.
- `conversation_messages.source`: quem escreveu a mensagem (`lead`, `ai`,
  `external`, `human`). Backfill pelas roles existentes.
- `conversation_messages.pending_context`: mensagem que ainda não entrou no
  contexto do grafo (fromMe externo/humano e mensagens do lead retidas durante
  a pausa humana). Vira FALSE quando a IA a consome.

NOTA: o Revision ID precisa caber em `alembic_version.version_num`
(VARCHAR(32)) — ver CLAUDE.md.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0015_conv_control"
down_revision: Union[str, None] = "0014_wa_official_conn"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        """
        ALTER TABLE public.tenants
            ADD COLUMN IF NOT EXISTS save_external_messages boolean NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS auto_reply_max_count integer NOT NULL DEFAULT 5,
            ADD COLUMN IF NOT EXISTS auto_reply_window_minutes integer NOT NULL DEFAULT 10,
            ADD COLUMN IF NOT EXISTS auto_reply_pause_hours integer NOT NULL DEFAULT 12,
            ADD COLUMN IF NOT EXISTS human_takeover_pause_minutes integer NOT NULL DEFAULT 30,
            ADD COLUMN IF NOT EXISTS human_takeover_grace_minutes integer NOT NULL DEFAULT 5
        """
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.paused_contacts (
            tenant_id character varying(50) NOT NULL
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            phone character varying(64) NOT NULL,
            reason text NOT NULL CHECK (reason IN ('human_takeover', 'anti_loop', 'opt_out')),
            paused_until timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, phone)
        )
        """
    )

    conn.exec_driver_sql(
        """
        ALTER TABLE public.conversation_messages
            ADD COLUMN IF NOT EXISTS source character varying(10) NULL,
            ADD COLUMN IF NOT EXISTS pending_context boolean NOT NULL DEFAULT false
        """
    )
    conn.exec_driver_sql(
        """
        UPDATE public.conversation_messages
        SET source = CASE WHEN role = 'human' THEN 'lead' ELSE 'ai' END
        WHERE source IS NULL
        """
    )
    conn.exec_driver_sql("ALTER TABLE public.conversation_messages ALTER COLUMN source SET NOT NULL")
    conn.exec_driver_sql(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = 'ck_conversation_messages_source'
            ) THEN
                ALTER TABLE public.conversation_messages
                ADD CONSTRAINT ck_conversation_messages_source
                CHECK (source IN ('lead', 'ai', 'external', 'human'));
            END IF;
        END $$
        """
    )
    conn.exec_driver_sql(
        """
        CREATE INDEX IF NOT EXISTS ix_conversation_messages_pending
        ON public.conversation_messages (tenant_id, base_thread_id, created_at)
        WHERE pending_context
        """
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("DROP INDEX IF EXISTS public.ix_conversation_messages_pending")
    conn.exec_driver_sql(
        "ALTER TABLE public.conversation_messages DROP CONSTRAINT IF EXISTS ck_conversation_messages_source"
    )
    conn.exec_driver_sql(
        """
        ALTER TABLE public.conversation_messages
            DROP COLUMN IF EXISTS pending_context,
            DROP COLUMN IF EXISTS source
        """
    )
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.paused_contacts")
    conn.exec_driver_sql(
        """
        ALTER TABLE public.tenants
            DROP COLUMN IF EXISTS human_takeover_grace_minutes,
            DROP COLUMN IF EXISTS human_takeover_pause_minutes,
            DROP COLUMN IF EXISTS auto_reply_pause_hours,
            DROP COLUMN IF EXISTS auto_reply_window_minutes,
            DROP COLUMN IF EXISTS auto_reply_max_count,
            DROP COLUMN IF EXISTS save_external_messages
        """
    )
