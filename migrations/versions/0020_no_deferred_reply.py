"""system_prompts: adiciona a chave no_deferred_reply_rule

Revision ID: 0020_no_deferred_reply
Revises: 0019_billing_address
Create Date: 2026-12-09

POR QUE ESTA MIGRAÇÃO EXISTE
----------------------------
Bug real de produção (demo da imobiliária): a IA respondeu "Vou verificar os
endereços... Só um instante que já te passo as opções" e parou. O atendimento é
pergunta → resposta: não existe segunda mensagem espontânea, então a resposta
prometida só chegou quando o cliente escreveu de novo ("ok").

A regra proíbe prometer resposta para depois: a IA responde tudo na mesma
mensagem (com o que já tem no contexto ou chamando a tool agora). Mesmo padrão
da `past_date_awareness_rule` (0012) e da `booking_invite_rule` (0017): uma linha
em `system_prompts`, editável no Painel Administrador, carregada por
`prompts/system_prompt_loader.carregar_no_deferred_reply_rule()`, com fallback
local apenas se a linha não existir ou o banco estiver indisponível.

NOTA: o Revision ID precisa caber em `alembic_version.version_num`
(VARCHAR(32)) — ver CLAUDE.md.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0020_no_deferred_reply"
down_revision: Union[str, None] = "0019_billing_address"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NO_DEFERRED_REPLY_RULE = (
    "NO DEFERRED REPLY RULE (CRITICAL): You only speak when the customer sends a message — you can "
    "NEVER send a second message later on your own. So NEVER promise to come back with something "
    "(e.g. 'só um instante', 'já te passo', 'vou verificar e te retorno', 'aguarde'). Deliver the "
    "complete answer in THIS message: use the information already in your context or call the "
    "available tool now and answer with its result. If the information is not available, say so "
    "clearly in this same message and offer the next step (e.g. talk to the team) instead of "
    "promising a later reply.\n"
)

PROMPT_KEY = "no_deferred_reply_rule"
TITULO = "NO_DEFERRED_REPLY_RULE (não prometer resposta depois, todos os nós de resposta)"


def upgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql(
        """
        INSERT INTO public.system_prompts (prompt_key, titulo, current_version, last_version)
        VALUES (%(prompt_key)s, %(titulo)s, %(conteudo)s, %(conteudo)s)
        ON CONFLICT (prompt_key) DO NOTHING
        """,
        {"prompt_key": PROMPT_KEY, "titulo": TITULO, "conteudo": NO_DEFERRED_REPLY_RULE},
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM public.system_prompts WHERE prompt_key = '{PROMPT_KEY}'")
