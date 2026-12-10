"""Tools da fila de espera (D2): entrar_fila_espera, sair_fila_espera,
avisar_se_abrir_antes e aceitar_vaga.

O cliente é sempre o da conversa (ownership.py). `aceitar_vaga` só aceita o telefone
verificado do canal do WhatsApp: no site o telefone/e-mail é digitado, e a oferta por
e-mail é aceita pelo link (que só o dono do e-mail recebe).
"""
from datetime import date
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from modules.agendamento.tools.google_calendario.ownership import (
    cliente_identificado,
    identificadores_do_cliente,
    telefone_do_canal,
)
from util.tool_error_handling import safe_tool_result


class JoinWaitlistInput(BaseModel):
    servico: Optional[str] = Field(default=None, description="Serviço desejado (ex.: 'corte'). Vazio = qualquer serviço.")
    data_inicio: str = Field(description="Primeiro dia aceito, formato YYYY-MM-DD (use a tabela CALENDAR REFERENCE).")
    data_fim: str = Field(description="Último dia aceito, formato YYYY-MM-DD (use a tabela CALENDAR REFERENCE).")
    periodo: Optional[str] = Field(default=None, description="manha, tarde ou noite; vazio se o cliente não disse.")
    cliente_nome: Optional[str] = Field(default=None, description="Nome do cliente")
    cliente_email: Optional[str] = Field(default=None, description="E-mail do cliente (obrigatório se não for WhatsApp)")


class EmptyInput(BaseModel):
    pass


def _phones(ids) -> list[str]:
    return list(ids.get("telefones") or ())


def build_waitlist_tools(
    tenant_id: str,
    waitlist_use_case,
    customer_profile: Optional[dict] = None,
    base_thread_id: Optional[str] = None,
    timezone_name: str = "America/Sao_Paulo",
) -> list[Callable]:
    profile = customer_profile or {}

    @tool("entrar_fila_espera", args_schema=JoinWaitlistInput)
    @safe_tool_result(fallback="Não foi possível colocar o cliente na fila de espera agora. Tente novamente em instantes.",
                      tenant_id=tenant_id)
    def entrar_fila_espera(data_inicio: str, data_fim: str, servico: Optional[str] = None,
                           periodo: Optional[str] = None, cliente_nome: Optional[str] = None,
                           cliente_email: Optional[str] = None) -> str:
        """Coloca o cliente na fila de espera quando não há horário livre no dia/período que ele quer."""
        try:
            inicio, fim = date.fromisoformat(data_inicio[:10]), date.fromisoformat(data_fim[:10])
        except ValueError:
            return "Fila NÃO registrada: datas inválidas. Use YYYY-MM-DD."
        telefone = telefone_do_canal(base_thread_id) or profile.get("telefone")
        email = (cliente_email or "").strip() or profile.get("email") or None
        if not telefone and not email:
            return "Fila NÃO registrada: peça o e-mail ou o telefone do cliente para avisarmos quando abrir vaga."
        entry = waitlist_use_case.join(
            tenant_id, cliente_nome or profile.get("nome"), telefone, email, servico, inicio, fim,
            (periodo or "").strip().lower() or None, base_thread_id,
        )
        print(f" -> [TOOL: entrar_fila_espera] tenant_id={tenant_id} entry_id={entry.id}")
        return (
            f"Cliente colocado na fila de espera de {entry.window_start:%d/%m} a {entry.window_end:%d/%m}"
            f"{' (' + entry.period + ')' if entry.period else ''}. Se abrir vaga, ele recebe uma mensagem "
            f"e quem confirmar primeiro fica com o horário. A fila vale até {entry.expires_at:%d/%m}."
        )

    @tool("sair_fila_espera", args_schema=EmptyInput)
    @safe_tool_result(fallback="Não foi possível tirar o cliente da fila agora. Tente novamente em instantes.",
                      tenant_id=tenant_id)
    def sair_fila_espera() -> str:
        """Tira o cliente da fila de espera quando ele pedir."""
        ids = identificadores_do_cliente(profile, base_thread_id)
        if not cliente_identificado(ids):
            return "Não consegui identificar o cliente. Peça o e-mail ou o telefone usado na fila."
        left = waitlist_use_case.leave(tenant_id, ids.get("email"), _phones(ids))
        return "Cliente retirado da fila de espera." if left else "O cliente não está em nenhuma fila de espera ativa."

    @tool("avisar_se_abrir_antes", args_schema=EmptyInput)
    @safe_tool_result(fallback="Não foi possível registrar o pedido agora. Tente novamente em instantes.",
                      tenant_id=tenant_id)
    def avisar_se_abrir_antes() -> str:
        """Registra que o cliente quer ser avisado se abrir um horário antes do agendamento dele."""
        ids = identificadores_do_cliente(profile, base_thread_id)
        if not cliente_identificado(ids):
            return "Não consegui identificar o cliente. Peça o e-mail ou o telefone usado no agendamento."
        booking = waitlist_use_case.want_earlier(tenant_id, ids.get("email"), _phones(ids))
        if booking is None:
            return "Pedido NÃO registrado: o cliente não tem agendamento a mais de 2 dias."
        inicio = booking.start_at.astimezone(ZoneInfo(timezone_name))
        return f"Combinado: se abrir vaga antes de {inicio:%d/%m às %H:%M}, o cliente será avisado."

    @tool("aceitar_vaga", args_schema=EmptyInput)
    @safe_tool_result(fallback="Não foi possível confirmar a vaga agora. Tente novamente em instantes.",
                      tenant_id=tenant_id)
    def aceitar_vaga() -> str:
        """Use quando o cliente aceitar (ex.: 'sim', 'quero') uma vaga que foi oferecida a ele numa mensagem anterior."""
        phone = telefone_do_canal(base_thread_id)
        if not phone:
            return "Vaga NÃO confirmada: o aceite por aqui só vale no WhatsApp. Peça para usar o link do e-mail da oferta."
        result = waitlist_use_case.accept_for_client(tenant_id, None, [phone])
        print(f" -> [TOOL: aceitar_vaga] tenant_id={tenant_id} resultado={result.result}")
        if result.result == "accepted":
            inicio = result.booking.start_at.astimezone(ZoneInfo(timezone_name))
            return f"Vaga confirmada: {result.booking.summary} em {inicio:%d/%m/%Y} às {inicio:%H:%M}. O horário é do cliente."
        if result.result in ("filled", "too_late"):
            return "Vaga NÃO confirmada: a vaga já foi preenchida por outra pessoa (ou não dá mais tempo). Avise com gentileza."
        if result.result == "not_found":
            return "Vaga NÃO confirmada: não há oferta de vaga aberta para este cliente."
        return "Vaga NÃO confirmada: houve uma falha ao criar o agendamento. Peça para tentar de novo em instantes."

    return [entrar_fila_espera, sair_fila_espera, avisar_se_abrir_antes, aceitar_vaga]
