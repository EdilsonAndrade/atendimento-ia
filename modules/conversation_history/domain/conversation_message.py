"""Entidade de Domínio: uma mensagem individual de uma conversa (EDI-53).

Framework-free (Princípio III) — nenhuma dependência de FastAPI/psycopg/LangChain.

`role` é o lado da conversa (`human` = contato, `ai` = número da empresa) e
`source` quem de fato escreveu (EDI-134): `lead`, `ai` (a IA), `external`
(disparo/outro app no mesmo número), `human` (atendente pelo celular),
`presence` (pedido de confirmação de presença enviado pelo robô, D1), `recovery`
(mensagem de recuperação de quem não agendou, D3), `retorno` (lembrete de
retorno, D4) ou `template` (template aprovado na Meta, EDI-140).
"""
from dataclasses import dataclass, field
from datetime import datetime

VALID_ROLES = ("human", "ai")
VALID_SOURCES = ("lead", "ai", "external", "human", "presence", "recovery", "retorno", "template")
_SOURCES_BY_ROLE = {
    "human": ("lead",),
    "ai": ("ai", "external", "human", "presence", "recovery", "retorno", "template"),
}


@dataclass
class ConversationMessage:
    tenant_id: str
    base_thread_id: str
    active_thread_id: str
    role: str
    content: str
    created_at: datetime | None = field(default=None)
    source: str | None = field(default=None)

    def __post_init__(self) -> None:
        if self.role not in VALID_ROLES:
            raise ValueError(f"role inválido: {self.role!r} (esperado um de {VALID_ROLES})")
        if self.source is None:
            self.source = _SOURCES_BY_ROLE[self.role][0]
        if self.source not in _SOURCES_BY_ROLE[self.role]:
            raise ValueError(f"source inválido para role {self.role!r}: {self.source!r}")
