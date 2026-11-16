#Consulta a agenda do Google Calendar para verificar se há conflitos de horário antes de agendar um novo compromisso.
from typing import Callable, Optional

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from util.tool_error_handling import safe_tool_result
from modules.observability.interface.logger_factory import get_logger
from modules.agendamento.tools.google_calendario.ownership import (
    evento_pertence_ao_cliente,
    identificadores_do_cliente,
)

class SearchAppointmentInput(BaseModel):
    # CRITICO: NAO usar data de exemplo aqui. Um literal fixo nesta descricao e enviado
    # ao LLM em toda chamada e pode ser copiado como se fosse a data real (bug ja visto
    # em producao). A data DEVE vir sempre da tabela CALENDAR REFERENCE do system prompt.
    start_time: str = Field(description="Data/hora inicial para busca no formato ISO (YYYY-MM-DDTHH:MM:SS-03:00). SEMPRE calcule a partir da tabela CALENDAR REFERENCE do prompt, nunca invente ou reutilize uma data de exemplo.")
    end_time: str = Field(description="Data/hora final para busca no formato ISO (YYYY-MM-DDTHH:MM:SS-03:00). SEMPRE calcule a partir da tabela CALENDAR REFERENCE do prompt, nunca invente ou reutilize uma data de exemplo.")
    query: str = Field(default="", description="Nome ou telefone do cliente para filtrar os eventos (opcional)")

def build_consulta_tool(
    tenant_id: str,
    tenant_service,
    calendar_service,
    thread_id: str = "unknown",
    customer_profile: Optional[dict] = None,
    base_thread_id: Optional[str] = None,
) -> Callable:
    """
    Fábrica da Tool de Consulta para verificar disponibilidade ou localizar agendamento existente.
    """
    @tool("consultar_agenda", args_schema=SearchAppointmentInput)
    @safe_tool_result(
        fallback="Não foi possível consultar a agenda no Google Calendar agora. Por favor, tente novamente em instantes.",
        tenant_id=tenant_id,
    )
    def consultar_agenda(start_time: str, end_time: str, query: str = "") -> str:
        """Utilize para verificar horários ocupados/livres ou para localizar o event_id de um agendamento existente."""

        logger = get_logger(tenant_id=tenant_id, tenant_name=tenant_id, agent="agendamento_google_calendar")
        logger.info(
            message="Calendar query started",
            method="modules.agendamento.tools.google_calendario.consulta_agenda_tool.consultar_agenda",
            line=26,
            thread_id=thread_id,
            extra={"start_time": start_time, "end_time": end_time, "has_query_filter": bool(query)},
        )

        print(
            f" -> [TOOL: consultar_agenda] tenant_id={tenant_id} "
            f"periodo={start_time} até {end_time}"
        )
        tenant = tenant_service.get_tenant_by_id(tenant_id)
        google_calendar_id = tenant.get("google_calendar_id") if tenant else None
        print(
            f" -> [TOOL: consultar_agenda] tenant_encontrado={tenant is not None} "
            f"google_calendar_id={google_calendar_id!r}"
        )
        if not google_calendar_id:
            print(
                f" -> [CALENDAR_QUERY] tenant_id={tenant_id} google_calendar_id=None "
                f"periodo={start_time} até {end_time} resultado=erro motivo=tenant_sem_google_calendar_id"
            )
            return "Erro: O tenant não possui um Google Calendar ID configurado."

        events = calendar_service.list_events(
            calendar_id=google_calendar_id,
            start_time=start_time,
            end_time=end_time,
            query=query if query else None,
            tenant_id=tenant_id,
            thread_id=thread_id,
        )

        print(
            f" -> [CALENDAR_QUERY] tenant_id={tenant_id} google_calendar_id={google_calendar_id!r} "
            f"periodo={start_time} até {end_time} resultado=ok eventos_encontrados={len(events)}"
        )

        if not events:
            return "Nenhum agendamento ou compromisso encontrado para esse período/filtro."

        # Privacidade no CÓDIGO (não só no prompt): evento de outro cliente aparece só
        # como "Ocupado", sem título e sem ID — o modelo não consegue revelar nem
        # cancelar o que não é do cliente atual (ver ownership.py).
        ids_cliente = identificadores_do_cliente(customer_profile, base_thread_id)
        linhas_cliente = []
        linhas_ocupado = []
        for ev in events:
            if evento_pertence_ao_cliente(ev, ids_cliente):
                linhas_cliente.append(
                    f"- ID: {ev['event_id']} | Título: {ev['summary']} | Início: {ev['start']} | Fim: {ev['end']}"
                )
            elif ev.get("blocks_time", True):
                linhas_ocupado.append(f"- (ocupado) | Início: {ev['start']} | Fim: {ev['end']}")

        partes = []
        if linhas_cliente:
            partes.append("Agendamentos DESTE cliente no período:\n" + "\n".join(linhas_cliente))
        elif query:
            partes.append(
                "Nenhum agendamento deste cliente encontrado no período. Se ele disser que tem um "
                "agendamento, peça o e-mail ou telefone usado na reserva antes de procurar de novo."
            )
        if linhas_ocupado:
            partes.append(
                "Horários ocupados por outros compromissos (não revele detalhes, não cancele):\n"
                + "\n".join(linhas_ocupado)
            )
        if not partes:
            return "Nenhum agendamento ou compromisso encontrado para esse período/filtro."
        return "\n\n".join(partes)

    return consultar_agenda