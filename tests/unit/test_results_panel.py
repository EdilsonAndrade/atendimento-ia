"""D5 — painel de resultados."""
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints import results_panel as ep
from app.core.admin_api_key import verificar_admin_api_key
from app.core.client_auth import get_current_client
from modules.results_panel.application.results import GetResultsUseCase, SetAverageTicketUseCase
from modules.results_panel.domain.models import (
    InvalidPeriodError,
    InvalidTicketError,
    build_report,
    normalize_ticket,
    resolve_period,
)

SP = ZoneInfo("America/Sao_Paulo")


def sp(*a):
    return datetime(*a, tzinfo=SP)


class FakeRepo:
    def __init__(self):
        self.ev = {"t1": [], "t2": []}
        self.tickets: dict[str, Decimal | None] = {}
        self.tz = {"t1": "America/Sao_Paulo"}
        self.calls = []

    def tenant_exists(self, tenant_id):
        return tenant_id in self.ev

    def timezone(self, tenant_id):
        return self.tz.get(tenant_id)

    def events(self, tenant_id, start, end):
        self.calls.append((tenant_id, start, end))
        return [(m, at) for m, at in self.ev[tenant_id] if start <= at < end]

    def data_since(self, tenant_id):
        return min((at for _, at in self.ev[tenant_id]), default=None)

    def get_average_ticket(self, tenant_id):
        return self.tickets.get(tenant_id)

    def set_average_ticket(self, tenant_id, value):
        self.tickets[tenant_id] = value


def world():
    repo = FakeRepo()
    repo.ev["t1"] = [
        ("confirmacao_enviada", sp(2026, 11, 2, 9)), ("confirmacao_enviada", sp(2026, 11, 3, 9)),
        ("confirmado", sp(2026, 11, 2, 10)), ("cancelado_antecipado", sp(2026, 11, 3, 11)),
        ("vaga_aberta", sp(2026, 11, 3, 11)), ("preenchida_fila", sp(2026, 11, 3, 12)),
        ("preenchida_adiantar", sp(2026, 11, 10, 12)),
        ("lead_contatado", sp(2026, 11, 4, 10)), ("lead_respondeu", sp(2026, 11, 4, 10)),
        ("lead_agendou", sp(2026, 11, 4, 10)),
        ("retorno_enviado", sp(2026, 11, 11, 10)), ("retorno_agendou", sp(2026, 11, 11, 10)),
        ("confirmado", sp(2026, 10, 30, 10)),  # mês anterior: fora do padrão
    ]
    repo.ev["t2"] = [("preenchida_fila", sp(2026, 11, 5, 10))] * 7
    return repo


NOW = lambda: sp(2026, 11, 16, 15)  # noqa: E731


# ----------------------------------------------------------------- domínio
def test_periodo_padrao_e_mes_atual_ate_hoje_no_fuso_do_tenant():
    p = resolve_period(None, None, date(2026, 11, 16))
    assert (p.start, p.end) == (date(2026, 11, 1), date(2026, 11, 16))
    start, end = p.bounds_utc()
    assert start == sp(2026, 11, 1, 0) and end == sp(2026, 11, 17, 0)
    assert resolve_period(date(2026, 10, 1), None, date(2026, 11, 16)).end == date(2026, 11, 16)
    with pytest.raises(InvalidPeriodError):
        resolve_period(date(2026, 11, 10), date(2026, 11, 1), date(2026, 11, 16))
    with pytest.raises(InvalidPeriodError):
        resolve_period(date(2024, 1, 1), date(2026, 1, 1), date(2026, 11, 16))


def test_ticket_medio_valida_e_zero_apaga():
    assert normalize_ticket("150.5") == Decimal("150.50")
    assert normalize_ticket(0) is None and normalize_ticket(None) is None
    for bad in (-1, "abc", "NaN", 10_000_000):
        with pytest.raises(InvalidTicketError):
            normalize_ticket(bad)


def test_recuperados_somam_preenchimentos_recuperacao_e_retorno_e_serie_semanal():
    repo = world()
    r = GetResultsUseCase(repo, now=NOW).execute("t1")
    assert r.totals["confirmado"] == 1 and r.totals["confirmacao_enviada"] == 2
    assert r.recuperados == 4  # fila + adiantar + lead agendou + retorno agendou
    assert [(w.week_start, w.recuperados, w.confirmados) for w in r.weekly] == [
        (date(2026, 10, 26), 0, 0), (date(2026, 11, 2), 2, 1), (date(2026, 11, 9), 2, 0), (date(2026, 11, 16), 0, 0),
    ]
    assert r.data_since == date(2026, 10, 30)


def test_sem_ticket_medio_nao_ha_valor_em_reais():
    repo = world()
    r = GetResultsUseCase(repo, now=NOW).execute("t1")
    assert r.average_ticket is None and r.valor_recuperado is None
    SetAverageTicketUseCase(repo).execute("t1", "120")
    r = GetResultsUseCase(repo, now=NOW).execute("t1")
    assert r.valor_recuperado == Decimal("480.00")
    SetAverageTicketUseCase(repo).execute("t1", 0)
    assert GetResultsUseCase(repo, now=NOW).execute("t1").valor_recuperado is None


def test_evento_conta_no_dia_local():
    # 23h30 de 31/10 em SP é 01/11 em UTC: fica fora de novembro
    p = resolve_period(None, None, date(2026, 11, 16))
    r = build_report(p, [("confirmado", sp(2026, 10, 31, 23, 30))])
    assert r.totals["confirmado"] == 0


# ----------------------------------------------------------------- HTTP
def client_for(repo, tenant="t1"):
    app = FastAPI()
    app.include_router(ep.client_router, prefix="/api/v1")
    app.include_router(ep.admin_router, prefix="/api/v1")
    app.dependency_overrides[ep.get_repository] = lambda: repo
    app.dependency_overrides[get_current_client] = lambda: SimpleNamespace(tenant_id=tenant)
    app.dependency_overrides[verificar_admin_api_key] = lambda: None
    return TestClient(app)


def test_portal_so_ve_o_proprio_tenant(monkeypatch):
    monkeypatch.setattr(ep, "GetResultsUseCase", lambda repo: GetResultsUseCase(repo, now=NOW))
    repo = world()
    c = client_for(repo, tenant="t1")
    body = c.get("/api/v1/client/results", params={"tenant_id": "t2"}).json()
    assert body["horarios_recuperados"]["total"] == 4 and body["fila_espera"]["preenchidas_fila"] == 1
    assert {call[0] for call in repo.calls} == {"t1"}
    assert body["horarios_recuperados"]["valor"] is None and body["ticket_medio"] is None
    assert body["periodo"] == {"start": "2026-11-01", "end": "2026-11-16", "timezone": "America/Sao_Paulo"}

    assert c.patch("/api/v1/client/results/settings", json={"average_ticket": 100}).json() == {"average_ticket": "100.00"}
    assert repo.tickets == {"t1": Decimal("100.00")}
    assert c.get("/api/v1/client/results").json()["horarios_recuperados"]["valor"] == "400.00"
    assert c.patch("/api/v1/client/results/settings", json={"average_ticket": -5}).status_code == 422
    assert c.get("/api/v1/client/results", params={"start": "2026-11-10", "end": "2026-11-01"}).status_code == 422


def test_admin_por_tenant_e_tenant_inexistente(monkeypatch):
    monkeypatch.setattr(ep, "GetResultsUseCase", lambda repo: GetResultsUseCase(repo, now=NOW))
    repo = world()
    c = client_for(repo)
    body = c.get("/api/v1/tenants/t2/results", params={"start": "2026-11-01", "end": "2026-11-30"}).json()
    assert body["horarios_recuperados"]["total"] == 7 and body["periodo"]["timezone"] == "America/Sao_Paulo"
    assert c.get("/api/v1/tenants/xx/results").status_code == 404
    assert c.put("/api/v1/tenants/t2/results-settings", json={"average_ticket": "80.5"}).json() == {
        "average_ticket": "80.50"}
    assert repo.tickets == {"t2": Decimal("80.50")}


def test_portal_exige_login():
    app = FastAPI()
    app.include_router(ep.client_router, prefix="/api/v1")
    assert TestClient(app).get("/api/v1/client/results").status_code == 401


def test_cada_metrica_tem_consulta_filtrada_por_tenant():
    from modules.results_panel.domain.models import METRICS
    from modules.results_panel.infrastructure.postgres_results_repository import EVENT_QUERIES

    assert set(EVENT_QUERIES) == set(METRICS)
    for sql in EVENT_QUERIES.values():
        assert "tenant_id = %(t)s" in sql and "%(s)s" in sql and "%(e)s" in sql
