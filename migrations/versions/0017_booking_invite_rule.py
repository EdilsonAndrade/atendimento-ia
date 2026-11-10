"""system_prompts: adiciona a chave booking_invite_rule

Revision ID: 0017_booking_invite_rule
Revises: 0016_portal_qr_flag
Create Date: 2026-11-10

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
Spec 020: além de gravar o evento na agenda do prestador, o agendamento pelo
chat passa a enviar ao cliente final um convite de agenda (.ics) por e-mail.
Para isso a IA precisa coletar nome, telefone e e-mail antes de agendar,
passar o e-mail na tool e só avisar do convite quando a tool confirmar o envio.

Essa instrução é uma regra global de sistema — mesmo padrão da
`booking_integrity_rule` (0010) e da `past_date_awareness_rule` (0012): uma
linha em `system_prompts`, editável no Painel Administrador, carregada por
`prompts/system_prompt_loader.carregar_booking_invite_rule()`, com fallback
local apenas se a linha não existir ou o banco estiver indisponível.

NOTA: o Revision ID precisa caber em `alembic_version.version_num`
(VARCHAR(32)) — ver CLAUDE.md.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0017_booking_invite_rule"
down_revision: Union[str, None] = "0016_portal_qr_flag"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BOOKING_INVITE_RULE = (
    "BOOKING INVITE RULE (CRITICAL): Before calling the booking tool, make sure you have the "
    "customer's full name, phone number and e-mail address. If any of them is missing, ask for it "
    "(ask only for what is missing — never ask again for data the customer already gave). Always "
    "pass the customer's name in `cliente_nome` and e-mail in `cliente_email` when calling the "
    "booking tool: the customer receives a calendar invite from InterasisAI at that e-mail and can "
    "add the appointment to the calendar they use (Gmail, Outlook, Apple, etc.).\n"
    "After a successful booking, tell the customer that a calendar invite was sent to their e-mail "
    "(mention the address) ONLY if the tool result explicitly says the invite was sent. If the tool "
    "result says no invite was sent, do NOT claim it was — confirm the booking and, when the tool "
    "says the e-mail looks invalid, ask the customer to confirm the e-mail.\n"
    "After a cancellation, if the tool result says a cancellation e-mail was sent, tell the customer "
    "the event will be removed from their calendar.\n"
)

PROMPT_KEY = "booking_invite_rule"
TITULO = "BOOKING_INVITE_RULE (convite de agenda por e-mail ao cliente, operational_node)"


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql(
        """
        INSERT INTO public.system_prompts (prompt_key, titulo, current_version, last_version)
        VALUES (%(prompt_key)s, %(titulo)s, %(conteudo)s, %(conteudo)s)
        ON CONFLICT (prompt_key) DO NOTHING
        """,
        {"prompt_key": PROMPT_KEY, "titulo": TITULO, "conteudo": BOOKING_INVITE_RULE},
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM public.system_prompts WHERE prompt_key = '{PROMPT_KEY}'")
