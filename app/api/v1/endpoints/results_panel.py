"""Painel de resultados (D5).

- Portal do cliente (`/client/results*`): o tenant vem sempre do token; o front não
  informa tenant e nunca vê números de outro.
- Admin (`X-Admin-Key`, `/tenants/{tenant_id}/results*`): os mesmos números por tenant.

Período em dias locais do tenant (`start`/`end` inclusivos, AAAA-MM-DD); sem nenhum
dos dois, mês atual até hoje. Valores em R$ só aparecem com ticket médio cadastrado.
"""
from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.core.admin_api_key import verificar_admin_api_key
from app.core.client_auth import get_current_client
from modules.client_portal.application.auth import ClientPrincipal
from modules.results_panel.application.results import GetResultsUseCase, SetAverageTicketUseCase
from modules.results_panel.domain.models import InvalidPeriodError, InvalidTicketError, ResultsReport
from modules.results_panel.infrastructure.postgres_results_repository import PostgresResultsRepository

client_router = APIRouter(prefix="/client/results", tags=["Portal do Cliente - Resultados"])
admin_router = APIRouter(tags=["Painel de resultados (admin)"], dependencies=[Depends(verificar_admin_api_key)])


class PeriodBody(BaseModel):
    start: date
    end: date
    timezone: str


class ConfirmacaoBody(BaseModel):
    pedidos_enviados: int
    confirmados: int
    cancelados_antecipado: int
    nao_confirmou: int


class FilaBody(BaseModel):
    vagas_abertas: int
    preenchidas_fila: int
    preenchidas_adiantar: int


class RecuperacaoBody(BaseModel):
    leads_contatados: int
    responderam: int
    agendaram: int


class RetornoBody(BaseModel):
    lembretes_enviados: int
    agendaram: int


class RecuperadosBody(BaseModel):
    total: int
    preenchimentos: int
    recuperacao_leads: int
    retorno: int
    valor: Optional[Decimal] = Field(None, description="Só preenchido com ticket médio cadastrado.")


class WeekBody(BaseModel):
    semana_inicio: date
    recuperados: int
    confirmados: int


class ResultsResponse(BaseModel):
    periodo: PeriodBody
    dados_desde: Optional[date] = Field(None, description="Primeiro registro do tenant nas tabelas de D1 a D4.")
    ticket_medio: Optional[Decimal] = None
    confirmacao: ConfirmacaoBody
    fila_espera: FilaBody
    recuperacao_leads: RecuperacaoBody
    retorno: RetornoBody
    horarios_recuperados: RecuperadosBody
    semanal: list[WeekBody]


class ResultsSettingsBody(BaseModel):
    average_ticket: Optional[Decimal] = Field(None, description="Ticket médio em R$. null ou 0 apaga.")


def get_repository() -> PostgresResultsRepository:
    return PostgresResultsRepository()


def to_response(r: ResultsReport) -> ResultsResponse:
    t = r.totals
    return ResultsResponse(
        periodo=PeriodBody(start=r.period.start, end=r.period.end, timezone=r.period.timezone),
        dados_desde=r.data_since,
        ticket_medio=r.average_ticket,
        confirmacao=ConfirmacaoBody(
            pedidos_enviados=t["confirmacao_enviada"], confirmados=t["confirmado"],
            cancelados_antecipado=t["cancelado_antecipado"], nao_confirmou=t["nao_confirmou"],
        ),
        fila_espera=FilaBody(vagas_abertas=t["vaga_aberta"], preenchidas_fila=t["preenchida_fila"],
                             preenchidas_adiantar=t["preenchida_adiantar"]),
        recuperacao_leads=RecuperacaoBody(leads_contatados=t["lead_contatado"], responderam=t["lead_respondeu"],
                                          agendaram=t["lead_agendou"]),
        retorno=RetornoBody(lembretes_enviados=t["retorno_enviado"], agendaram=t["retorno_agendou"]),
        horarios_recuperados=RecuperadosBody(
            total=r.recuperados, preenchimentos=t["preenchida_fila"] + t["preenchida_adiantar"],
            recuperacao_leads=t["lead_agendou"], retorno=t["retorno_agendou"], valor=r.valor_recuperado,
        ),
        semanal=[WeekBody(semana_inicio=w.week_start, recuperados=w.recuperados, confirmados=w.confirmados)
                 for w in r.weekly],
    )


def _report(repo, tenant_id: str, start: date | None, end: date | None) -> ResultsResponse:
    try:
        return to_response(GetResultsUseCase(repo).execute(tenant_id, start, end))
    except InvalidPeriodError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _set_ticket(repo, tenant_id: str, payload: ResultsSettingsBody) -> ResultsSettingsBody:
    try:
        return ResultsSettingsBody(average_ticket=SetAverageTicketUseCase(repo).execute(tenant_id, payload.average_ticket))
    except InvalidTicketError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


_START = Query(None, description="Primeiro dia (AAAA-MM-DD), no fuso do tenant.")
_END = Query(None, description="Último dia (AAAA-MM-DD), incluído.")


# ------------------------------------------------------------------ portal do cliente
@client_router.get("", response_model=ResultsResponse, summary="Painel de resultados do próprio tenant")
def get_client_results(start: Optional[date] = _START, end: Optional[date] = _END,
                       principal: ClientPrincipal = Depends(get_current_client),
                       repo: PostgresResultsRepository = Depends(get_repository)):
    return _report(repo, principal.tenant_id, start, end)


@client_router.get("/settings", response_model=ResultsSettingsBody, summary="Ticket médio do próprio tenant")
def get_client_results_settings(principal: ClientPrincipal = Depends(get_current_client),
                                repo: PostgresResultsRepository = Depends(get_repository)):
    return ResultsSettingsBody(average_ticket=repo.get_average_ticket(principal.tenant_id))


@client_router.patch("/settings", response_model=ResultsSettingsBody, summary="Cadastra ou apaga o ticket médio")
def update_client_results_settings(payload: ResultsSettingsBody,
                                   principal: ClientPrincipal = Depends(get_current_client),
                                   repo: PostgresResultsRepository = Depends(get_repository)):
    return _set_ticket(repo, principal.tenant_id, payload)


# ------------------------------------------------------------------ admin
def _ensure_tenant(repo: PostgresResultsRepository, tenant_id: str) -> None:
    if not repo.tenant_exists(tenant_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")


@admin_router.get("/tenants/{tenant_id}/results", response_model=ResultsResponse,
                  summary="Painel de resultados de um tenant")
def get_admin_results(tenant_id: str, start: Optional[date] = _START, end: Optional[date] = _END,
                      repo: PostgresResultsRepository = Depends(get_repository)):
    _ensure_tenant(repo, tenant_id)
    return _report(repo, tenant_id, start, end)


@admin_router.get("/tenants/{tenant_id}/results-settings", response_model=ResultsSettingsBody)
def get_admin_results_settings(tenant_id: str, repo: PostgresResultsRepository = Depends(get_repository)):
    _ensure_tenant(repo, tenant_id)
    return ResultsSettingsBody(average_ticket=repo.get_average_ticket(tenant_id))


@admin_router.put("/tenants/{tenant_id}/results-settings", response_model=ResultsSettingsBody)
def update_admin_results_settings(tenant_id: str, payload: ResultsSettingsBody,
                                  repo: PostgresResultsRepository = Depends(get_repository)):
    _ensure_tenant(repo, tenant_id)
    return _set_ticket(repo, tenant_id, payload)
