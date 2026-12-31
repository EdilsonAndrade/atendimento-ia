"""system_prompts: resposta e regra da IA para agendamento cujo horário já passou

Revision ID: 0024_past_booking_reply
Revises: 0023_appt_confirmation
Create Date: 2026-12-31

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
Teste real da EDI-141: a cliente tocou em Cancelar horas depois do horário e recebeu
"Este agendamento já foi atualizado", que não explica nada. Ao perguntar "Perdi?",
a IA respondeu "você não perdeu nada", sem ter como saber.

- `presence_button_past`: resposta ao clique em agendamento cujo horário já passou.
- `past_booking_rule`: a IA nunca afirma se a pessoa compareceu ou faltou; pergunta e
  oferece um novo horário.

As duas são editáveis no Painel Administrador, com fallback em
`prompts/system_prompt_loader.py`.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0024_past_booking_reply"
down_revision: Union[str, None] = "0023_appt_confirmation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


PAST_BOOKING_TEXTS = {
    "presence_button_past": (
        "PRESENCE_BUTTON_PAST (clique em botão de agendamento cujo horário já passou)",
        "Oi, {nome}! Seu horário de {data_hora} já passou, então não dá mais para alterar por aqui. "
        "Quer marcar um novo horário?",
    ),
    "past_booking_rule": (
        "PAST_BOOKING_RULE (horário que já passou: não afirmar presença ou falta, todos os nós de resposta)",
        "PAST APPOINTMENT RULE (CRITICAL): When the conversation shows that the customer's appointment "
        "time has already passed, you do NOT know whether they attended. NEVER state or imply that they "
        "attended, that they missed it, or that they did not miss anything. If they ask about it (e.g. "
        "'perdi?', 'ainda dá tempo?'), say only that the appointment was at that date and time and has "
        "already passed, ask whether they managed to attend, and offer to book a new time if they did not.\n",
    ),
}


def upgrade() -> None:
    conn = op.get_bind()
    for prompt_key, (titulo, conteudo) in PAST_BOOKING_TEXTS.items():
        conn.exec_driver_sql(
            """
            INSERT INTO public.system_prompts (prompt_key, titulo, current_version, last_version)
            VALUES (%(prompt_key)s, %(titulo)s, %(conteudo)s, %(conteudo)s)
            ON CONFLICT (prompt_key) DO NOTHING
            """,
            {"prompt_key": prompt_key, "titulo": titulo, "conteudo": conteudo},
        )


def downgrade() -> None:
    keys = ", ".join(f"'{key}'" for key in PAST_BOOKING_TEXTS)
    op.execute(f"DELETE FROM public.system_prompts WHERE prompt_key IN ({keys})")
