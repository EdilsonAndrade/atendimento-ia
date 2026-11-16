"""Tool `confirmar_presenca` (D1): o cliente respondeu "sim" ao pedido de confirmação.

O agendamento é encontrado pelo cliente da conversa (telefone do WhatsApp ou
e-mail/telefone informado), nunca por um id vindo do modelo — mesmo princípio de
ownership.py: o cliente só mexe no que é dele.
"""
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from langchain_core.tools import tool
from pydantic import BaseModel

from modules.agendamento.tools.google_calendario.ownership import (
    cliente_identificado,
    identificadores_do_cliente,
)
from util.tool_error_handling import safe_tool_result


class ConfirmPresenceInput(BaseModel):
    pass


def build_presenca_tool(
    tenant_id: str,
    booking_lifecycle,
    customer_profile: Optional[dict] = None,
    base_thread_id: Optional[str] = None,
    timezone_name: str = "America/Sao_Paulo",
) -> Callable:
    @tool("confirmar_presenca", args_schema=ConfirmPresenceInput)
    @safe_tool_result(
        fallback="Não foi possível registrar a confirmação de presença agora. Por favor, tente novamente em instantes.",
        tenant_id=tenant_id,
    )
    def confirmar_presenca() -> str:
        """Utilize quando o cliente responder confirmando presença no agendamento (ex.: 'sim', 'confirmo') depois de uma mensagem pedindo a confirmação."""
        ids = identificadores_do_cliente(customer_profile, base_thread_id)
        if not cliente_identificado(ids):
            return (
                "Confirmação NÃO registrada: não consegui identificar o cliente. Peça o e-mail ou o "
                "telefone usado no agendamento."
            )
        booking = booking_lifecycle.confirm_for_client(tenant_id, ids.get("email"), ids.get("telefones") or ())
        print(f" -> [TOOL: confirmar_presenca] tenant_id={tenant_id} confirmado={booking is not None}")
        if booking is None:
            return (
                "Confirmação NÃO registrada: não há agendamento futuro aguardando confirmação para este "
                "cliente. Consulte a agenda antes de afirmar qualquer coisa."
            )
        inicio = booking.start_at.astimezone(ZoneInfo(timezone_name))
        return (
            f"Presença confirmada para {booking.summary or 'o agendamento'} em "
            f"{inicio:%d/%m/%Y} às {inicio:%H:%M}."
        )

    return confirmar_presenca
