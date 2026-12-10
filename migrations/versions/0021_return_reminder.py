"""return_reminder: lembrete de retorno por serviço (D4)

Revision ID: 0021_return_reminder
Revises: 0020_lead_recovery
Create Date: 2026-11-16

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
D4: o Connect lembra o cliente quando é hora de voltar (ex.: limpeza a cada 180 dias)
e oferece marcar. O retorno conta do último atendimento que já passou (`agendado` ou
`confirmado` na tabela da D1), sai às 10 h do dia do retorno, uma vez só.

- `tenant_return_settings`: liga/desliga (padrão desligado) e template da Meta.
- `tenant_return_services`: serviço + intervalo em dias, por tenant.
- `return_reminders`: um lembrete por agendamento de origem (UNIQUE booking_id). O
  INSERT ... ON CONFLICT DO NOTHING é o claim: robôs em paralelo nunca duplicam.
- `conversation_messages.source` ganha `retorno`: o lembrete entra no histórico.
- Textos em `system_prompts`, com fallback local em `prompts/system_prompt_loader.py`.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0021_return_reminder"
down_revision: Union[str, None] = "0020_lead_recovery"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


RETURN_TEXTS = {
    "return_reminder_whatsapp": (
        "RETURN_REMINDER_WHATSAPP (lembrete de retorno pelo WhatsApp)",
        "Olá, {nome}! Já está na hora de voltar {empresa_trecho}para {servico}. "
        "Quer que eu veja os horários disponíveis para você? É só responder aqui.",
    ),
    "return_reminder_email_subject": (
        "RETURN_REMINDER_EMAIL_SUBJECT (assunto do e-mail de lembrete de retorno)",
        "Hora de voltar: {servico}",
    ),
    "return_reminder_email_body": (
        "RETURN_REMINDER_EMAIL_BODY (corpo do e-mail de lembrete de retorno)",
        "Olá, {nome}!\n\nJá está na hora de voltar {empresa_trecho}para {servico}.\n\n"
        "Para escolher um horário, é só falar com a gente: {link_agendar}\n",
    ),
}

_SOURCES_OLD = "('lead', 'ai', 'external', 'human', 'presence', 'recovery')"
_SOURCES_NEW = "('lead', 'ai', 'external', 'human', 'presence', 'recovery', 'retorno')"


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
        CREATE TABLE IF NOT EXISTS public.tenant_return_settings (
            tenant_id character varying(50) PRIMARY KEY
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT false,
            meta_template_name text NULL,
            meta_template_language character varying(16) NOT NULL DEFAULT 'pt_BR',
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.tenant_return_services (
            id SERIAL PRIMARY KEY,
            tenant_id character varying(50) NOT NULL
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            servico text NOT NULL,
            interval_days integer NOT NULL CHECK (interval_days BETWEEN 1 AND 730),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    conn.exec_driver_sql(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_tenant_return_services_name
        ON public.tenant_return_services (tenant_id, lower(servico))
        """
    )
    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.return_reminders (
            id SERIAL PRIMARY KEY,
            tenant_id character varying(50) NOT NULL
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            booking_id integer NOT NULL UNIQUE
                REFERENCES public.booking_records(id) ON DELETE CASCADE,
            servico text NOT NULL,
            due_date date NOT NULL,
            status character varying(12) NOT NULL DEFAULT 'enviando'
                CHECK (status IN ('enviando', 'enviado', 'pulado', 'nao_enviado')),
            channel character varying(16) NULL,
            reason text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    _set_source_check(conn, _SOURCES_NEW)

    for prompt_key, (titulo, conteudo) in RETURN_TEXTS.items():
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
    keys = ", ".join(f"'{k}'" for k in RETURN_TEXTS)
    conn.exec_driver_sql(f"DELETE FROM public.system_prompts WHERE prompt_key IN ({keys})")
    conn.exec_driver_sql("UPDATE public.conversation_messages SET source = 'ai' WHERE source = 'retorno'")
    _set_source_check(conn, _SOURCES_OLD)
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.return_reminders")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.tenant_return_services")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.tenant_return_settings")
