"""presence_confirm: agendamentos locais, config e textos da confirmação de presença (D1)

Revision ID: 0018_presence_confirm
Revises: 0017_booking_invite_rule
Create Date: 2026-11-16

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
D1 (confirmação de presença): na véspera o Connect pede ao cliente que confirme,
remarque ou cancele. Para isso o sistema precisa saber quais agendamentos existem
sem depender de varrer o Google Calendar:

- `booking_records`: uma linha por evento criado pela tool `agendar_horario`,
  atualizada ao cancelar/remarcar e pelo robô de confirmação. `UNIQUE (tenant_id,
  google_event_id)` torna a gravação idempotente. `confirmation_requests_sent` é o
  contador usado no claim atômico do robô (UPDATE ... WHERE contador = n) — rodar
  o robô duas vezes nunca manda mensagem duplicada. `link_nonce` torna os links do
  e-mail de uso único.
- `tenant_presence_settings`: liga/desliga e prazos por tenant (padrão desligado).
- `conversation_messages.source` ganha o valor `presence`: o pedido de confirmação
  enviado entra no histórico como contexto pendente (mesmo mecanismo do EDI-134),
  para o agente entender a resposta do cliente.
- Textos das mensagens e a regra do agente ficam em `system_prompts` (editáveis no
  Painel Administrador), com fallback local em `prompts/system_prompt_loader.py`.

NOTA: o Revision ID precisa caber em `alembic_version.version_num` (VARCHAR(32)).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0018_presence_confirm"
# A main seguiu com 0018_billing..0021_whatsapp_templates enquanto a série D1-D5
# estava em revisão. Esta migration entra DEPOIS da cabeça da main, senão o
# alembic fica com duas heads e o `upgrade head` do docker-entrypoint.sh falha —
# o container nem sobe. O prefixo 0018 do arquivo é histórico; a ordem real vem
# daqui. O id da revisão não muda, para não quebrar o down_revision de
# 0019_waitlist (D2) e dos demais da série.
down_revision: Union[str, None] = "0021_whatsapp_templates"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


PRESENCE_TEXTS = {
    "presence_whatsapp_request": (
        "PRESENCE_WHATSAPP_REQUEST (pedido de confirmação de presença por WhatsApp)",
        "Olá, {nome}! Passando para lembrar do seu horário de {servico} {empresa_trecho}"
        "em {data} às {hora}. Você confirma sua presença? Responda SIM para confirmar, "
        "ou me diga se precisa remarcar ou cancelar.",
    ),
    "presence_whatsapp_retry": (
        "PRESENCE_WHATSAPP_RETRY (segunda tentativa do pedido de confirmação por WhatsApp)",
        "Oi, {nome}! Ainda não recebemos sua confirmação para {servico} em {data} às {hora}. "
        "Você consegue vir? Responda SIM para confirmar, ou me diga se prefere remarcar ou cancelar.",
    ),
    "presence_email_subject": (
        "PRESENCE_EMAIL_SUBJECT (assunto do e-mail de confirmação de presença)",
        "Confirme seu horário: {servico} em {data} às {hora}",
    ),
    "presence_email_body": (
        "PRESENCE_EMAIL_BODY (corpo do e-mail de confirmação de presença, com os 3 links)",
        "Olá, {nome}!\n\n"
        "Seu horário de {servico} {empresa_trecho}está marcado para {data} às {hora}.\n\n"
        "Confirmo minha presença:\n{link_confirmar}\n\n"
        "Preciso remarcar:\n{link_remarcar}\n\n"
        "Quero cancelar:\n{link_cancelar}\n\n"
        "Os links valem até o horário marcado e podem ser usados uma vez.",
    ),
    "presence_no_show_subject": (
        "PRESENCE_NO_SHOW_SUBJECT (assunto do aviso à recepção de quem não confirmou)",
        "Cliente não confirmou presença: {nome} em {data} às {hora}",
    ),
    "presence_no_show_body": (
        "PRESENCE_NO_SHOW_BODY (corpo do aviso à recepção de quem não confirmou)",
        "O cliente abaixo não respondeu ao pedido de confirmação de presença.\n\n"
        "Nome: {nome}\nServiço: {servico}\nHorário: {data} às {hora}\n"
        "Telefone: {telefone}\nE-mail: {email}\n\n"
        "O agendamento continua na agenda; nada foi cancelado automaticamente.",
    ),
    "presence_confirmation_rule": (
        "PRESENCE_CONFIRMATION_RULE (resposta ao pedido de confirmação de presença, operational_node)",
        "PRESENCE CONFIRMATION RULE (CRITICAL): If one of your previous messages asked the customer to "
        "confirm their presence at an appointment, interpret the customer's reply:\n"
        "- The customer confirms (e.g. 'sim', 'confirmo', 'vou sim', 'ok'): call the `confirmar_presenca` "
        "tool and then thank the customer briefly. Only say the presence is confirmed if the tool result "
        "says so.\n"
        "- The customer wants to cancel (e.g. 'cancela', 'não vou poder'): find the appointment with "
        "`consultar_agenda` and cancel it with `cancelar_evento_google`, following the cancellation rules.\n"
        "- The customer wants another date or time (e.g. 'pode ser outro dia?', 'quero mudar pra sexta'): "
        "follow the normal rescheduling flow (check availability, book the new time, cancel the old one).\n"
        "Never mention prices or discounts.\n",
    ),
}


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.booking_records (
            id SERIAL PRIMARY KEY,
            tenant_id character varying(50) NOT NULL
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            google_event_id character varying(255) NOT NULL,
            start_at timestamptz NOT NULL,
            end_at timestamptz NOT NULL,
            summary text NULL,
            cliente_nome text NULL,
            cliente_telefone character varying(32) NULL,
            cliente_email text NULL,
            channel character varying(16) NOT NULL CHECK (channel IN ('whatsapp', 'site')),
            base_thread_id character varying(255) NULL,
            active_thread_id character varying(255) NULL,
            status character varying(16) NOT NULL DEFAULT 'agendado'
                CHECK (status IN ('agendado', 'confirmado', 'cancelado', 'remarcado', 'nao_confirmou')),
            confirmation_requests_sent integer NOT NULL DEFAULT 0,
            last_request_at timestamptz NULL,
            last_request_channel character varying(16) NULL,
            link_nonce character varying(64) NULL,
            rescheduled_from_event_id character varying(255) NULL,
            rescheduled_to_event_id character varying(255) NULL,
            status_changed_at timestamptz NULL,
            status_thread_id character varying(255) NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, google_event_id)
        )
        """
    )
    conn.exec_driver_sql(
        """
        CREATE INDEX IF NOT EXISTS ix_booking_records_pending
        ON public.booking_records (start_at)
        WHERE status = 'agendado'
        """
    )
    conn.exec_driver_sql(
        """
        CREATE INDEX IF NOT EXISTS ix_booking_records_thread
        ON public.booking_records (tenant_id, active_thread_id)
        """
    )

    conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS public.tenant_presence_settings (
            tenant_id character varying(50) PRIMARY KEY
                REFERENCES public.tenants(id) ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT false,
            lead_hours integer NOT NULL DEFAULT 24,
            retry_hours integer NOT NULL DEFAULT 4,
            deadline_hours integer NOT NULL DEFAULT 3,
            timezone text NOT NULL DEFAULT 'America/Sao_Paulo',
            quiet_start_hour integer NOT NULL DEFAULT 21,
            quiet_end_hour integer NOT NULL DEFAULT 8,
            meta_template_name text NULL,
            meta_template_language text NOT NULL DEFAULT 'pt_BR',
            site_chat_url text NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    conn.exec_driver_sql(
        "ALTER TABLE public.conversation_messages DROP CONSTRAINT IF EXISTS ck_conversation_messages_source"
    )
    conn.exec_driver_sql(
        """
        ALTER TABLE public.conversation_messages
        ADD CONSTRAINT ck_conversation_messages_source
        CHECK (source IN ('lead', 'ai', 'external', 'human', 'presence'))
        """
    )

    for prompt_key, (titulo, conteudo) in PRESENCE_TEXTS.items():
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
    keys = ", ".join(f"'{k}'" for k in PRESENCE_TEXTS)
    conn.exec_driver_sql(f"DELETE FROM public.system_prompts WHERE prompt_key IN ({keys})")
    conn.exec_driver_sql("UPDATE public.conversation_messages SET source = 'ai' WHERE source = 'presence'")
    conn.exec_driver_sql(
        "ALTER TABLE public.conversation_messages DROP CONSTRAINT IF EXISTS ck_conversation_messages_source"
    )
    conn.exec_driver_sql(
        """
        ALTER TABLE public.conversation_messages
        ADD CONSTRAINT ck_conversation_messages_source
        CHECK (source IN ('lead', 'ai', 'external', 'human'))
        """
    )
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.tenant_presence_settings")
    conn.exec_driver_sql("DROP TABLE IF EXISTS public.booking_records")
