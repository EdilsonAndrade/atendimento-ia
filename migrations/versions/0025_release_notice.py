"""Aviso de vaga liberada: template da Meta, clique atrasado e contexto da IA (EDI-141)

Revision ID: 0025_release_notice
Revises: 0024_past_booking_reply
Create Date: 2027-01-01

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
Teste real da EDI-141: a vaga de quem não respondeu foi liberada, mas a Meta recusou o
aviso ao cliente (131047: mais de 24h desde a última mensagem dele), porque ele saía
como texto livre. Ao tocar em Confirmar depois, a resposta não dizia que o horário tinha
sido cancelado, e a IA respondeu que não encontrou agendamento.

- `tenant_presence_settings.release_template_*`: template aprovado usado no aviso de vaga
  liberada quando a janela de 24h está fechada.
- `presence_button_released`: resposta ao clique em agendamento já liberado.
- `presence_customer_not_notified`: trecho do e-mail à empresa quando nenhum canal avisou o cliente.
- `released_booking_context`: diz à IA que o horário daquele contato foi liberado.

Textos editáveis no Painel Administrador, com fallback em `prompts/system_prompt_loader.py`.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0025_release_notice"
down_revision: Union[str, None] = "0024_past_booking_reply"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


RELEASE_NOTICE_TEXTS = {
    "presence_button_released": (
        "PRESENCE_BUTTON_RELEASED (clique em botão de agendamento liberado por falta de confirmação)",
        "Oi, {nome}! Seu horário de {data_hora} foi cancelado porque não recebemos sua confirmação a tempo. "
        "Quer marcar um novo horário?",
    ),
    "presence_customer_not_notified": (
        "PRESENCE_CUSTOMER_NOT_NOTIFIED (trecho do e-mail à empresa quando o cliente não foi avisado)",
        "\n\nATENÇÃO: não conseguimos avisar o cliente sobre o cancelamento, nem pelo WhatsApp nem por e-mail. "
        "Entre em contato com ele.",
    ),
    "released_booking_context": (
        "RELEASED_BOOKING_CONTEXT (horário liberado por falta de confirmação, todos os nós de resposta)",
        "RELEASED APPOINTMENT (CRITICAL): This customer had an appointment on {data_hora} that was CANCELLED "
        "automatically because they did not confirm it in time. That slot is no longer theirs. If they ask about "
        "it, ask whether they can still come, or try to confirm it, say clearly and kindly that it was cancelled "
        "for lack of confirmation and offer to book a new time. NEVER say that you could not find an appointment "
        "and NEVER say that this appointment is confirmed or still valid.\n"
        "This is the appointment the customer is talking about. Do NOT bring up any older appointment found in "
        "the history or in the previous session summary, unless the customer mentions it first.\n"
        "Details already on file: full name: {nome_completo}; phone: {telefone}; e-mail: {email}. Do NOT ask for "
        "these again; when booking, ask only for what is shown as 'não informado'.\n"
        "If they still want to come (e.g. 'sim, quero ir'), check availability right away: if that same slot is "
        "still in the future and free, offer it first; otherwise offer other times. Only say it is booked after "
        "the booking tool succeeds.\n",
    ),
}


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql(
        """
        ALTER TABLE public.tenant_presence_settings
            ADD COLUMN IF NOT EXISTS release_template_name text NULL,
            ADD COLUMN IF NOT EXISTS release_template_language character varying(16) NULL,
            ADD COLUMN IF NOT EXISTS release_template_variables jsonb NOT NULL DEFAULT '[]'::jsonb
        """
    )
    for prompt_key, (titulo, conteudo) in RELEASE_NOTICE_TEXTS.items():
        conn.exec_driver_sql(
            """
            INSERT INTO public.system_prompts (prompt_key, titulo, current_version, last_version)
            VALUES (%(prompt_key)s, %(titulo)s, %(conteudo)s, %(conteudo)s)
            ON CONFLICT (prompt_key) DO NOTHING
            """,
            {"prompt_key": prompt_key, "titulo": titulo, "conteudo": conteudo},
        )


def downgrade() -> None:
    keys = ", ".join(f"'{key}'" for key in RELEASE_NOTICE_TEXTS)
    op.execute(f"DELETE FROM public.system_prompts WHERE prompt_key IN ({keys})")
    op.execute(
        """
        ALTER TABLE public.tenant_presence_settings
            DROP COLUMN IF EXISTS release_template_name,
            DROP COLUMN IF EXISTS release_template_language,
            DROP COLUMN IF EXISTS release_template_variables
        """
    )
