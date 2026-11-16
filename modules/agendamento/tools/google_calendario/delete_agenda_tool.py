from typing import Callable, Optional

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from util.tool_error_handling import safe_tool_result
from modules.observability.interface.logger_factory import get_logger
from modules.agendamento.tools.google_calendario.ownership import (
    cliente_identificado,
    evento_pertence_ao_cliente,
    identificadores_do_cliente,
)
from modules.booking_invite.application.booking_invite_service import (
    BookingInviteService,
    invite_result_text,
)

class DeleteAppointmentInput(BaseModel):
    event_id: str = Field(description="O ID do evento no Google Calendar (obtido previamente via consultar_agenda)")

def build_delete_tool(
    tenant_id: str,
    tenant_service,
    calendar_service,
    thread_id: str = "unknown",
    invite_service: Optional[BookingInviteService] = None,
    customer_profile: Optional[dict] = None,
    base_thread_id: Optional[str] = None,
    booking_lifecycle=None,
) -> Callable:
    """
    Fábrica da Tool para Deletar/Cancelar agendamentos.
    `customer_profile`/`base_thread_id` identificam o cliente da conversa: só eventos
    dele podem ser cancelados (ver ownership.py).
    """
    @tool("cancelar_evento_google", args_schema=DeleteAppointmentInput)
    @safe_tool_result(
        fallback="Não foi possível cancelar o agendamento no Google Calendar agora. Por favor, tente novamente em instantes.",
        tenant_id=tenant_id,
    )
    def cancelar_evento_google(event_id: str) -> str:
        """Utilize para cancelar um agendamento existente no Google Calendar usando o ID do evento."""

        logger = get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="agendamento_google_calendar")
        logger.info(
            message=f"Cancel booking started: {event_id}",
            method="modules.agendamento.tools.google_calendario.delete_agenda_tool.cancelar_evento_google",
            line=20,
            thread_id=thread_id,
            extra={"event_id": event_id},
        )

        print(f" -> [TOOL: cancelar_evento_google] tenant_id={tenant_id} event_id={event_id}")
        tenant = tenant_service.get_tenant_by_id(tenant_id)
        google_calendar_id = tenant.get("google_calendar_id") if tenant else None
        print(
            f" -> [TOOL: cancelar_evento_google] tenant_encontrado={tenant is not None} "
            f"google_calendar_id={google_calendar_id!r}"
        )
        if not google_calendar_id:
            print(
                f" -> [CALENDAR_CANCEL_FAIL] tenant_id={tenant_id} google_calendar_id=None "
                f"event_id={event_id} motivo=tenant_sem_google_calendar_id"
            )
            return "Erro: O tenant não possui um Google Calendar ID configurado."

        # Lê o evento ANTES de apagar: o e-mail do cliente final fica em
        # extendedProperties.private (spec 020) e é necessário para o CANCEL do convite.
        evento = calendar_service.get_event(
            calendar_id=google_calendar_id,
            event_id=event_id,
            tenant_id=tenant_id,
            thread_id=thread_id,
        )
        if not isinstance(evento, dict):
            evento = None

        ids_cliente = identificadores_do_cliente(customer_profile, base_thread_id)
        if not cliente_identificado(ids_cliente):
            print(f" -> [CALENDAR_CANCEL_BLOCKED] tenant_id={tenant_id} event_id={event_id} motivo=cliente_nao_identificado")
            return (
                "Cancelamento NÃO realizado: antes de cancelar, peça ao cliente o e-mail ou telefone "
                "usado no agendamento para confirmar que a reserva é dele."
            )
        if evento is None or not evento_pertence_ao_cliente(evento, ids_cliente):
            print(f" -> [CALENDAR_CANCEL_BLOCKED] tenant_id={tenant_id} event_id={event_id} motivo=evento_de_outro_cliente")
            logger.warn(
                message="Cancel blocked: event does not belong to this customer",
                method="modules.agendamento.tools.google_calendario.delete_agenda_tool.cancelar_evento_google",
                line=0,
                thread_id=thread_id,
                extra={"event_id": event_id, "error": "EVENT_NOT_OWNED"},
            )
            return (
                "Cancelamento NÃO realizado: esse agendamento não está no nome deste cliente "
                "(e-mail/telefone não conferem). Não revele dados da reserva; peça o e-mail ou "
                "telefone usado no agendamento e consulte a agenda de novo."
            )

        result = calendar_service.delete_event(
            calendar_id=google_calendar_id,
            event_id=event_id,
            tenant_id=tenant_id,
            thread_id=thread_id,
        )

        print(f" -> [TOOL: cancelar_evento_google] resultado={result}")

        if result.get("status") == "deleted":
            print(
                f" -> [CALENDAR_CANCEL_OK] tenant_id={tenant_id} google_calendar_id={google_calendar_id!r} "
                f"event_id={event_id}"
            )
            logger.info(
                message=f"Booking cancelled: {event_id}",
                method="modules.agendamento.tools.google_calendario.delete_agenda_tool.cancelar_evento_google",
                line=49,
                thread_id=thread_id,
                extra={"event_id": event_id},
            )
            _atualizar_agendamento_local(booking_lifecycle, tenant_id, event_id, thread_id)
            aviso_convite = ""
            privado = (evento or {}).get("private") or {}
            if isinstance(privado, dict) and privado.get("cliente_email"):
                cancel = (invite_service or BookingInviteService()).send_cancellation(
                    uid_seed=str(event_id),
                    start=evento.get("start"),
                    end=evento.get("end"),
                    summary=evento.get("summary") or "Agendamento",
                    attendee_email=privado.get("cliente_email"),
                    attendee_name=privado.get("cliente_nome"),
                    business_name=(tenant or {}).get("name") or "",
                    tenant_id=tenant_id,
                    thread_id=thread_id,
                )
                aviso_convite = invite_result_text(cancel, cancel=True)
            return f"Agendamento (ID: {event_id}) foi cancelado com sucesso.{aviso_convite}"
        else:
            print(
                f" -> [CALENDAR_CANCEL_FAIL] tenant_id={tenant_id} google_calendar_id={google_calendar_id!r} "
                f"event_id={event_id} motivo={result.get('message')!r}"
            )
            logger.error(
                message=f"Cancel booking failed: {result.get('message')}",
                method="modules.agendamento.tools.google_calendario.delete_agenda_tool.cancelar_evento_google",
                line=55,
                thread_id=thread_id,
                extra={"event_id": event_id, "error": result.get("message")},
            )
            return f"Erro ao tentar cancelar o agendamento: {result.get('message')}"

    return cancelar_evento_google


def _atualizar_agendamento_local(booking_lifecycle, tenant_id: str, event_id: str, thread_id: str) -> None:
    """Marca o registro local como cancelado/remarcado (D1). Nunca lança."""
    try:
        if booking_lifecycle is None:  # sem registro local (ex.: testes, fluxos antigos)
            return
        booking_lifecycle.on_cancelled(tenant_id, str(event_id), thread_id)
    except Exception as exc:
        print(f" -> [BOOKING_RECORD_FAIL] tenant_id={tenant_id} event_id={event_id!r} erro={exc}")
