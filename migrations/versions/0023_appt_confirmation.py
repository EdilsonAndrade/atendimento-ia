"""appt_confirmation: vários lembretes, botões, ação sem resposta e Google (EDI-141)

Revision ID: 0023_appt_confirmation
Revises: 0022_results_panel
Create Date: 2026-12-20

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
A D1 (0018_presence_confirm) mandava um pedido fixo (`lead_hours`) e uma segunda
tentativa (`retry_hours`). A EDI-141 pede o modelo completo, configurado pelo cliente
no portal:

- `tenant_presence_settings`:
  - `reminders` (JSONB): lista de lembretes, cada um com antecedência em minutos,
    template aprovado, idioma e o valor de cada variável do template;
  - `no_response_followup_minutes`, `no_response_deadline_minutes` e
    `no_response_action` (`notify` | `release_slot`);
  - `quiet_*_minute`: o silêncio passa a aceitar HH:MM;
  - `pre_appointment_instructions`: texto livre (jejum, documentos, endereço).
  Os valores atuais são copiados (lead/retry/deadline em horas → minutos), e as
  colunas `lead_hours`, `retry_hours` e `deadline_hours` saem.
- `booking_records`:
  - `source`: `agendamentos` (IA) ou `google_calendar` (evento criado direto na agenda);
  - `professional`;
  - `reminders_sent` / `followup_sent`: posição de cada agendamento na sequência de envios;
  - status novos `cancelamento_solicitado` e `remarcacao_solicitada` (botões);
  - canal `google_calendar`.
- `system_prompts`: textos das respostas aos botões e da vaga liberada (editáveis no
  Painel Administrador), com fallback em `prompts/system_prompt_loader.py`.

NOTA: o Revision ID precisa caber em `alembic_version.version_num` (VARCHAR(32)).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0023_appt_confirmation"
down_revision: Union[str, None] = "0022_results_panel"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


APPT_CONFIRMATION_TEXTS = {
    "presence_instructions_block": (
        "PRESENCE_INSTRUCTIONS_BLOCK (instruções pré-atendimento anexadas ao pedido de confirmação)",
        "\n\nOrientações para o seu atendimento: {instrucoes}",
    ),
    "presence_button_confirmed": (
        "PRESENCE_BUTTON_CONFIRMED (resposta ao botão Confirmar)",
        "Presença confirmada, {nome}! Te esperamos em {data} às {hora}.",
    ),
    "presence_cancel_question": (
        "PRESENCE_CANCEL_QUESTION (pergunta depois do botão Cancelar)",
        "Quer mesmo cancelar {servico} em {data} às {hora}?",
    ),
    "presence_cancel_yes_button": (
        "PRESENCE_CANCEL_YES_BUTTON (botão que confirma o cancelamento, até 20 caracteres)",
        "Sim, cancelar",
    ),
    "presence_cancel_no_button": (
        "PRESENCE_CANCEL_NO_BUTTON (botão que mantém o agendamento, até 20 caracteres)",
        "Não, manter",
    ),
    "presence_button_cancelled": (
        "PRESENCE_BUTTON_CANCELLED (resposta depois de cancelar pelo botão)",
        "Pronto, {nome}: seu horário de {data} às {hora} foi cancelado. Quando quiser marcar outro, é só chamar aqui.",
    ),
    "presence_button_kept": (
        "PRESENCE_BUTTON_KEPT (resposta quando a pessoa desiste de cancelar)",
        "Combinado, {nome}! Seu horário de {data} às {hora} está mantido e confirmado.",
    ),
    "presence_cancel_failed": (
        "PRESENCE_CANCEL_FAILED (falha ao cancelar na agenda pelo botão)",
        "Não consegui cancelar agora, {nome}. Tente de novo em instantes ou fale com a gente por aqui.",
    ),
    "presence_button_already": (
        "PRESENCE_BUTTON_ALREADY (clique em botão de agendamento que já mudou)",
        "Este agendamento já foi atualizado. Se precisar de algo, é só me dizer.",
    ),
    "presence_slot_released": (
        "PRESENCE_SLOT_RELEASED (aviso ao cliente quando a vaga é liberada por falta de confirmação)",
        "Olá, {nome}. Como não recebemos sua confirmação, liberamos o horário de {servico} em {data} às {hora}. "
        "Se ainda quiser ser atendido, responda aqui que encontramos outro horário.",
    ),
    "presence_slot_released_email_subject": (
        "PRESENCE_SLOT_RELEASED_EMAIL_SUBJECT (assunto do e-mail de vaga liberada ao cliente)",
        "Seu horário de {data} às {hora} foi liberado",
    ),
    "presence_no_show_released_subject": (
        "PRESENCE_NO_SHOW_RELEASED_SUBJECT (aviso à recepção: vaga liberada por falta de confirmação)",
        "Vaga liberada por falta de confirmação: {nome} em {data} às {hora}",
    ),
    "presence_no_show_released_body": (
        "PRESENCE_NO_SHOW_RELEASED_BODY (aviso à recepção: vaga liberada por falta de confirmação)",
        "O cliente abaixo não respondeu ao pedido de confirmação e o horário foi liberado na agenda.\n\n"
        "Nome: {nome}\nServiço: {servico}\nHorário: {data} às {hora}\n"
        "Telefone: {telefone}\nE-mail: {email}\n\n"
        "Se a lista de espera estiver ligada, a vaga já foi oferecida ao próximo da fila.",
    ),
}

_STATUSES_OLD = "('agendado', 'confirmado', 'cancelado', 'remarcado', 'nao_confirmou')"
_STATUSES_NEW = (
    "('agendado', 'confirmado', 'cancelado', 'remarcado', 'nao_confirmou', "
    "'cancelamento_solicitado', 'remarcacao_solicitada')"
)


def _replace_check(conn, table: str, column: str, values: str) -> None:
    """Troca o CHECK de uma coluna, qualquer que seja o nome gerado pelo Postgres."""
    conn.exec_driver_sql(
        f"""
        DO $$
        DECLARE c record;
        BEGIN
            FOR c IN
                SELECT con.conname FROM pg_constraint con
                JOIN pg_class rel ON rel.oid = con.conrelid
                WHERE rel.relname = '{table}' AND con.contype = 'c'
                  AND strpos(pg_get_constraintdef(con.oid), '({column})::text') > 0
            LOOP
                EXECUTE 'ALTER TABLE public.{table} DROP CONSTRAINT ' || quote_ident(c.conname);
            END LOOP;
        END $$;
        """
    )
    conn.exec_driver_sql(
        f"ALTER TABLE public.{table} ADD CONSTRAINT ck_{table}_{column} CHECK ({column} IN {values})"
    )


def upgrade() -> None:
    conn = op.get_bind()

    # ---------------------------------------------------------------- settings
    conn.exec_driver_sql(
        """
        ALTER TABLE public.tenant_presence_settings
            ADD COLUMN IF NOT EXISTS reminders jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN IF NOT EXISTS no_response_followup_minutes integer NULL,
            ADD COLUMN IF NOT EXISTS no_response_deadline_minutes integer NOT NULL DEFAULT 180,
            ADD COLUMN IF NOT EXISTS no_response_action character varying(16) NOT NULL DEFAULT 'notify'
                CHECK (no_response_action IN ('notify', 'release_slot')),
            ADD COLUMN IF NOT EXISTS quiet_start_minute integer NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS quiet_end_minute integer NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS pre_appointment_instructions text NULL
        """
    )
    conn.exec_driver_sql(
        """
        UPDATE public.tenant_presence_settings SET
            reminders = jsonb_build_array(jsonb_build_object(
                'offset_minutes', lead_hours * 60,
                'template_name', meta_template_name,
                'template_language', meta_template_language,
                -- A D1 mandava [nome, data, hora] para o template: mantém o mesmo texto, cortado
                -- no número de variáveis do template salvo (sem o template, fica com as 3).
                'template_variables', CASE
                    WHEN meta_template_name IS NULL THEN '[]'::jsonb
                    WHEN NOT EXISTS (
                        SELECT 1 FROM public.whatsapp_message_templates t
                        WHERE t.tenant_id = tenant_presence_settings.tenant_id
                          AND t.name = tenant_presence_settings.meta_template_name
                    ) THEN '["nome", "data", "hora"]'::jsonb
                    ELSE (
                        SELECT CASE count(DISTINCT v[1])
                                   WHEN 0 THEN '[]'::jsonb
                                   WHEN 1 THEN '["nome"]'::jsonb
                                   WHEN 2 THEN '["nome", "data"]'::jsonb
                                   ELSE '["nome", "data", "hora"]'::jsonb END
                        FROM public.whatsapp_message_templates t
                        LEFT JOIN LATERAL regexp_matches(t.body, '\\{\\{\\s*(\\d+)\\s*\\}\\}', 'g') v ON true
                        WHERE t.tenant_id = tenant_presence_settings.tenant_id
                          AND t.name = tenant_presence_settings.meta_template_name
                    )
                END
            )),
            no_response_followup_minutes = retry_hours * 60,
            no_response_deadline_minutes = deadline_hours * 60
        """
    )
    conn.exec_driver_sql(
        """
        ALTER TABLE public.tenant_presence_settings
            DROP COLUMN IF EXISTS lead_hours,
            DROP COLUMN IF EXISTS retry_hours,
            DROP COLUMN IF EXISTS deadline_hours
        """
    )

    # ----------------------------------------------------------------- bookings
    conn.exec_driver_sql(
        """
        ALTER TABLE public.booking_records
            ADD COLUMN IF NOT EXISTS source character varying(16) NOT NULL DEFAULT 'agendamentos'
                CHECK (source IN ('agendamentos', 'google_calendar')),
            ADD COLUMN IF NOT EXISTS professional text NULL,
            ADD COLUMN IF NOT EXISTS reminders_sent integer NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS followup_sent boolean NOT NULL DEFAULT false
        """
    )
    # Quem já recebeu o 1º pedido da D1 conta como lembrete 0 enviado; o 2º, como segundo aviso.
    conn.exec_driver_sql(
        """
        UPDATE public.booking_records
        SET reminders_sent = LEAST(confirmation_requests_sent, 1),
            followup_sent = confirmation_requests_sent >= 2
        WHERE confirmation_requests_sent > 0
        """
    )
    # `cancelamento_solicitado` (23) e `remarcacao_solicitada` (21) não cabem em varchar(16).
    conn.exec_driver_sql("ALTER TABLE public.booking_records ALTER COLUMN status TYPE character varying(32)")
    _replace_check(conn, "booking_records", "status", _STATUSES_NEW)
    _replace_check(conn, "booking_records", "channel", "('whatsapp', 'site', 'google_calendar')")
    conn.exec_driver_sql(
        """
        CREATE INDEX IF NOT EXISTS ix_booking_records_tenant_start
        ON public.booking_records (tenant_id, start_at)
        """
    )

    for prompt_key, (titulo, conteudo) in APPT_CONFIRMATION_TEXTS.items():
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
    keys = ", ".join(f"'{k}'" for k in APPT_CONFIRMATION_TEXTS)
    conn.exec_driver_sql(f"DELETE FROM public.system_prompts WHERE prompt_key IN ({keys})")

    conn.exec_driver_sql("DROP INDEX IF EXISTS public.ix_booking_records_tenant_start")
    conn.exec_driver_sql(
        """
        UPDATE public.booking_records SET status = 'agendado'
        WHERE status IN ('cancelamento_solicitado', 'remarcacao_solicitada')
        """
    )
    conn.exec_driver_sql("DELETE FROM public.booking_records WHERE source = 'google_calendar'")
    _replace_check(conn, "booking_records", "status", _STATUSES_OLD)
    conn.exec_driver_sql("ALTER TABLE public.booking_records ALTER COLUMN status TYPE character varying(16)")
    _replace_check(conn, "booking_records", "channel", "('whatsapp', 'site')")
    conn.exec_driver_sql(
        """
        ALTER TABLE public.booking_records
            DROP COLUMN IF EXISTS source,
            DROP COLUMN IF EXISTS professional,
            DROP COLUMN IF EXISTS reminders_sent,
            DROP COLUMN IF EXISTS followup_sent
        """
    )

    conn.exec_driver_sql(
        """
        ALTER TABLE public.tenant_presence_settings
            ADD COLUMN IF NOT EXISTS lead_hours integer NOT NULL DEFAULT 24,
            ADD COLUMN IF NOT EXISTS retry_hours integer NOT NULL DEFAULT 4,
            ADD COLUMN IF NOT EXISTS deadline_hours integer NOT NULL DEFAULT 3
        """
    )
    conn.exec_driver_sql(
        """
        UPDATE public.tenant_presence_settings SET
            lead_hours = GREATEST(1, LEAST(168, COALESCE((
                SELECT max((r->>'offset_minutes')::int) FROM jsonb_array_elements(reminders) r
            ), 1440) / 60)),
            retry_hours = GREATEST(1, LEAST(48, COALESCE(no_response_followup_minutes, 240) / 60)),
            deadline_hours = LEAST(48, no_response_deadline_minutes / 60)
        """
    )
    conn.exec_driver_sql(
        """
        ALTER TABLE public.tenant_presence_settings
            DROP COLUMN IF EXISTS reminders,
            DROP COLUMN IF EXISTS no_response_followup_minutes,
            DROP COLUMN IF EXISTS no_response_deadline_minutes,
            DROP COLUMN IF EXISTS no_response_action,
            DROP COLUMN IF EXISTS quiet_start_minute,
            DROP COLUMN IF EXISTS quiet_end_minute,
            DROP COLUMN IF EXISTS pre_appointment_instructions
        """
    )
