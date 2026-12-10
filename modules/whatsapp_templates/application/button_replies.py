"""Cliques em botões de resposta rápida (EDI-140) — Application layer.

Ponto de extensão: tickets seguintes (confirmação de agendamento — EDI-141,
encaixe — EDI-142) registram um handler que reconhece o clique (pelo `payload`
ou pela mensagem original) e devolve True quando o tratou. Se nenhum handler
assumir, o clique segue para a IA como se o contato tivesse digitado o texto do botão.
"""
import logging
from typing import Protocol

from modules.whatsapp_templates.domain.webhook import ButtonReply

logger = logging.getLogger("whatsapp_templates")


class ButtonReplyHandler(Protocol):
    def handle(self, tenant_id: str, reply: ButtonReply) -> bool:
        ...


class ButtonReplyRouter:
    def __init__(self, handlers: list[ButtonReplyHandler] | None = None):
        self._handlers: list[ButtonReplyHandler] = list(handlers or [])

    def register(self, handler: ButtonReplyHandler) -> None:
        self._handlers.append(handler)

    def dispatch(self, tenant_id: str, reply: ButtonReply) -> bool:
        """True = um handler tratou o clique; False = a IA deve responder."""
        for handler in self._handlers:
            try:
                if handler.handle(tenant_id, reply):
                    return True
            except Exception as exc:  # handler com defeito não pode deixar o contato sem resposta
                logger.error(f"[EDI-140] Handler de botão falhou (tenant {tenant_id}): {exc}")
        return False


# Instância única do processo: handlers são registrados na inicialização dos módulos.
button_reply_router = ButtonReplyRouter()
