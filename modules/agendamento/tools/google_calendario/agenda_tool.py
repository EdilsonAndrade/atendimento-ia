# Agendamento de compromissos no Google Calendar
from datetime import datetime
from typing import Callable, Optional

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from util.tool_error_handling import safe_tool_result
from modules.observability.interface.logger_factory import get_logger
from modules.booking_invite.application.booking_invite_service import (
    BookingInviteService,
    invite_result_text,
)
from modules.agendamento.tools.google_calendario.ownership import telefone_do_canal
from modules.presence_confirmation.domain.booking import (
    CHANNEL_SITE,
    CHANNEL_WHATSAPP,
    BookingRecord,
)
from util.time_helpers import ensure_business_timezone

class CreateAppointmentInput(BaseModel):
    summary: str = Field(description="Nome do cliente e/ou tipo de atendimento")
    # CRITICO: NAO usar data de exemplo aqui. Um literal fixo nesta descricao e enviado
    # ao LLM em toda chamada e pode ser copiado como se fosse a data real (bug ja visto
    # em producao). A data DEVE vir sempre da tabela CALENDAR REFERENCE do system prompt.
    start_time: str = Field(description="Data e hora de início no formato ISO 8601 (YYYY-MM-DDTHH:MM:SS-03:00). SEMPRE calcule a partir da tabela CALENDAR REFERENCE do prompt, nunca invente ou reutilize uma data de exemplo.")
    end_time: str = Field(description="Data e hora de término no formato ISO 8601 (YYYY-MM-DDTHH:MM:SS-03:00). SEMPRE calcule a partir da tabela CALENDAR REFERENCE do prompt, nunca invente ou reutilize uma data de exemplo.")
    description: str = Field(default="", description="Telefone do cliente, e-mail ou observações sobre o atendimento")
    cliente_nome: Optional[str] = Field(default=None, description="Nome do cliente que está agendando")
    cliente_email: Optional[str] = Field(default=None, description="E-mail do cliente; recebe o convite para adicionar o evento à agenda dele")

def build_agendar_tool(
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
    Fábrica que injeta os serviços e o tenant_id ativo na Tool de Agendamento.
    `booking_lifecycle` grava o agendamento na tabela local (D1, confirmação de presença).
    """
    @tool("agendar_horario", args_schema=CreateAppointmentInput)
    @safe_tool_result(
        fallback="Não foi possível concluir o agendamento no Google Calendar agora. Por favor, tente novamente em instantes.",
        tenant_id=tenant_id,
    )
    def agendar_horario(
        summary: str,
        start_time: str,
        end_time: str,
        description: str = "",
        cliente_nome: Optional[str] = None,
        cliente_email: Optional[str] = None,
    ) -> str:
        """Utilize para criar um agendamento no Google Calendar após o cliente confirmar data e horário. Envie também o nome e o e-mail do cliente para ele receber o convite na agenda dele."""

        logger = get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="agendamento_google_calendar")

        print(
            f" -> [TOOL: agendar_horario] tenant_id={tenant_id} "
            f"periodo={start_time} até {end_time} "
            f"cliente_nome_informado={bool(cliente_nome)} cliente_email_informado={bool(cliente_email)}"
        )
        logger.info(
            message="Booking started",
            method="modules.agendamento.tools.google_calendario.agenda_tool.agendar_horario",
            line=27,
            thread_id=thread_id,
            extra={"start_time": start_time, "end_time": end_time},
        )
        # 1. Busca os dados do Tenant no repositório
        tenant = tenant_service.get_tenant_by_id(tenant_id)
        google_calendar_id = tenant.get("google_calendar_id") if tenant else None
        print(
            f" -> [TOOL: agendar_horario] tenant_encontrado={tenant is not None} "
            f"google_calendar_id={google_calendar_id!r}"
        )
        if not google_calendar_id:
            print(
                f" -> [CALENDAR_CREATE_FAIL] tenant_id={tenant_id} google_calendar_id=None "
                f"periodo={start_time} até {end_time} motivo=tenant_sem_google_calendar_id"
            )
            logger.error(
                message="Booking failed: tenant sem google_calendar_id",
                method="modules.agendamento.tools.google_calendario.agenda_tool.agendar_horario",
                line=46,
                thread_id=thread_id,
                extra={"error": "TENANT_SEM_GOOGLE_CALENDAR_ID"},
            )
            return "Erro: O tenant não possui um Google Calendar ID configurado."

        # 2. Checa disponibilidade na agenda antes de criar
        is_free = calendar_service.check_availability(
            calendar_id=google_calendar_id,
            start_time=start_time,
            end_time=end_time,
            tenant_id=tenant_id,
            thread_id=thread_id,
        )

        print(f" -> [TOOL: agendar_horario] horario_disponivel={is_free}")

        if not is_free:
            print(
                f" -> [CALENDAR_CREATE_FAIL] tenant_id={tenant_id} google_calendar_id={google_calendar_id!r} "
                f"periodo={start_time} até {end_time} motivo=horario_ocupado"
            )
            logger.warn(
                message="Booking slot unavailable",
                method="modules.agendamento.tools.google_calendario.agenda_tool.agendar_horario",
                line=62,
                thread_id=thread_id,
                extra={"error": "SLOT_UNAVAILABLE", "start_time": start_time, "end_time": end_time},
            )
            return "O horário solicitado já está ocupado na agenda. Peça para o cliente escolher outro horário."

        # 3. Cria o evento na agenda do cliente
        result = calendar_service.create_event(
            calendar_id=google_calendar_id,
            summary=summary,
            start_time=start_time,
            end_time=end_time,
            description=description,
            tenant_id=tenant_id,
            thread_id=thread_id,
            # E-mail/telefone do cliente ficam gravados no evento (mesmo que o modelo não os
            # repasse) para provar a posse da reserva depois — ver ownership.py.
            private_properties={
                chave: valor
                for chave, valor in {
                    "cliente_nome": cliente_nome or (customer_profile or {}).get("nome"),
                    "cliente_email": (cliente_email or "").strip() or (customer_profile or {}).get("email") or None,
                    "cliente_telefone": (customer_profile or {}).get("telefone"),
                }.items()
                if valor
            },
        )

        print(
            f" -> [CALENDAR_CREATE_OK] tenant_id={tenant_id} google_calendar_id={google_calendar_id!r} "
            f"periodo={start_time} até {end_time} event_id={result.get('event_id')!r} link={result.get('link')!r}"
        )
        logger.info(
            message=f"Booking confirmed: {result.get('event_id')}",
            method="modules.agendamento.tools.google_calendario.agenda_tool.agendar_horario",
            line=76,
            thread_id=thread_id,
            extra={"event_id": result.get("event_id"), "link": result.get("link")},
        )

        # 4. Registro local do agendamento (D1). Nunca lança.
        _registrar_agendamento_local(
            booking_lifecycle, tenant_id, result.get("event_id"), start_time, end_time, summary,
            cliente_nome or (customer_profile or {}).get("nome"),
            (cliente_email or "").strip() or (customer_profile or {}).get("email"),
            (customer_profile or {}).get("telefone"), base_thread_id, thread_id,
        )

        # 5. Convite .ics para a agenda do cliente final (spec 020). Nunca lança.
        invite = (invite_service or BookingInviteService()).send_invite(
            uid_seed=str(result["event_id"]),
            start=start_time,
            end=end_time,
            summary=summary,
            attendee_email=cliente_email,
            attendee_name=cliente_nome,
            description=description,
            business_name=(tenant or {}).get("name") or "",
            tenant_id=tenant_id,
            thread_id=thread_id,
        )

        return (
            f"Agendamento confirmado com sucesso no Google Calendar! "
            f"ID do evento: {result['event_id']}. Link: {result.get('link')}."
            f"{invite_result_text(invite)}"
        )

    return agendar_horario


def _registrar_agendamento_local(
    booking_lifecycle, tenant_id, event_id, start_time, end_time, summary,
    cliente_nome, cliente_email, telefone_informado, base_thread_id, thread_id,
) -> None:
    """Grava em `booking_records` (D1). Uma falha aqui nunca desfaz o agendamento."""
    if not event_id:
        return
    try:
        if booking_lifecycle is None:  # sem registro local (ex.: testes, fluxos antigos)
            return
        telefone_canal = telefone_do_canal(base_thread_id)
        booking_lifecycle.on_created(
            BookingRecord(
                tenant_id=tenant_id,
                google_event_id=str(event_id),
                start_at=datetime.fromisoformat(ensure_business_timezone(start_time)),
                end_at=datetime.fromisoformat(ensure_business_timezone(end_time)),
                summary=summary,
                cliente_nome=cliente_nome,
                cliente_email=cliente_email or None,
                # No WhatsApp o número do canal é o JID real (envio e contexto usam ele).
                cliente_telefone=telefone_canal or telefone_informado,
                channel=CHANNEL_WHATSAPP if telefone_canal else CHANNEL_SITE,
                base_thread_id=base_thread_id,
                active_thread_id=thread_id,
            )
        )
    except Exception as exc:
        print(f" -> [BOOKING_RECORD_FAIL] tenant_id={tenant_id} event_id={event_id!r} erro={exc}")