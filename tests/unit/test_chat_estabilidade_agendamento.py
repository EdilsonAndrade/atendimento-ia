"""Regressões dos bugs achados no teste de estresse do chat do site (16/11/2026)."""
from unittest.mock import MagicMock

import pytest
from starlette.requests import Request

from app.core.limiter import get_client_ip
from modules.agendamento.tools.google_calendario.consulta_agenda_tool import build_consulta_tool
from modules.agendamento.tools.google_calendario.delete_agenda_tool import build_delete_tool
from modules.agendamento.tools.google_calendario.ownership import (
    evento_pertence_ao_cliente,
    identificadores_do_cliente,
    telefone_do_canal,
)
from modules.google_calendar.google_calendar_service import (
    GoogleCalendarService,
    _evento_bloqueia_horario,
)


def _request(headers: dict, client_host: str = "172.18.0.5") -> Request:
    scope = {
        "type": "http",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": (client_host, 1234),
    }
    return Request(scope)


# --- rate limit por IP real (antes: IP do Nginx Proxy Manager = limite global) ------
def test_rate_limit_usa_ip_real_do_proxy():
    assert get_client_ip(_request({"X-Real-IP": "200.1.2.3"})) == "200.1.2.3"
    assert get_client_ip(_request({"X-Forwarded-For": "200.1.2.3, 172.18.0.5"})) == "200.1.2.3"


def test_rate_limit_visitantes_diferentes_tem_chaves_diferentes():
    a = get_client_ip(_request({"X-Real-IP": "200.1.2.3"}))
    b = get_client_ip(_request({"X-Real-IP": "189.9.9.9"}))
    assert a != b


def test_rate_limit_sem_proxy_usa_ip_da_conexao():
    assert get_client_ip(_request({}, client_host="10.0.0.7")) == "10.0.0.7"


# --- disponibilidade: só evento que bloqueia conta como ocupado ----------------------
@pytest.mark.parametrize(
    "evento, bloqueia",
    [
        ({"start": {"dateTime": "2026-11-19T15:00:00-03:00"}}, True),
        ({"start": {"dateTime": "x"}, "transparency": "transparent"}, False),
        ({"start": {"date": "2026-11-19"}, "transparency": "transparent"}, False),
        ({"start": {"date": "2026-11-19"}}, True),  # dia inteiro "Ocupado" (ex.: férias)
        ({"start": {"dateTime": "x"}, "status": "cancelled"}, False),
        ({"start": {"dateTime": "x"}, "eventType": "workingLocation"}, False),
        ({"start": {"dateTime": "x"}, "attendees": [{"self": True, "responseStatus": "declined"}]}, False),
    ],
)
def test_evento_bloqueia_horario(evento, bloqueia):
    assert _evento_bloqueia_horario(evento) is bloqueia


def test_check_availability_ignora_eventos_disponiveis():
    svc = GoogleCalendarService.__new__(GoogleCalendarService)
    fake_service = MagicMock()
    fake_service.events.return_value.list.return_value.execute.return_value = {
        "items": [{"start": {"date": "2026-11-19"}, "transparency": "transparent", "summary": "Feriado"}]
    }
    type(svc).service = property(lambda self: fake_service)
    try:
        assert svc.check_availability("cal", "2026-11-19T15:00:00", "2026-11-19T16:00:00") is True
    finally:
        del type(svc).service


# --- posse do evento: um cliente não vê nem cancela a reserva de outro -------------
EVENTO_QA8B = {
    "event_id": "evt_b",
    "summary": "QA Oito B - Sessão de Diagnóstico",
    "description": "WhatsApp 19999990018",
    "start": "2026-11-20T11:00:00-03:00",
    "end": "2026-11-20T12:00:00-03:00",
    "private": {"cliente_email": "qa8b@example.com"},
    "blocks_time": True,
}
EVENTO_QA8 = {
    "event_id": "evt_a",
    "summary": "QA Oito - Sessão de Diagnóstico",
    "description": "",
    "start": "2026-11-18T16:00:00-03:00",
    "end": "2026-11-18T17:00:00-03:00",
    "private": {"cliente_email": "qa8@example.com"},
    "blocks_time": True,
}
PERFIL_QA8 = {"nome": "QA Oito", "email": "qa8@example.com", "telefone": "19999990008"}


def test_posse_por_email_e_telefone():
    ids = identificadores_do_cliente(PERFIL_QA8)
    assert evento_pertence_ao_cliente(EVENTO_QA8, ids)
    assert not evento_pertence_ao_cliente(EVENTO_QA8B, ids)
    # telefone formatado na descrição
    assert evento_pertence_ao_cliente({"description": "Tel: (19) 99999-0008", "private": {}}, ids)
    # data na descrição não pode "parecer" telefone
    assert not evento_pertence_ao_cliente({"description": "2026-11-18 16:00", "private": {}}, ids)


def test_cliente_sem_identificacao_nao_e_dono_de_nada():
    assert not evento_pertence_ao_cliente(EVENTO_QA8, identificadores_do_cliente({}))


def test_telefone_do_canal_whatsapp():
    assert telefone_do_canal("1234:5519999990008") == "5519999990008"
    assert telefone_do_canal("1234:5363330b-d36d-44f3-87eb-24b63f576389") is None


def _servicos(eventos, evento_get=None):
    tenant_service = MagicMock()
    tenant_service.get_tenant_by_id.return_value = {"google_calendar_id": "cal", "name": "Interasis"}
    calendar_service = MagicMock()
    calendar_service.list_events.return_value = eventos
    calendar_service.get_event.return_value = evento_get
    calendar_service.delete_event.return_value = {"status": "deleted", "event_id": "x"}
    return tenant_service, calendar_service


def test_consulta_esconde_evento_de_outro_cliente():
    ts, cs = _servicos([EVENTO_QA8B])
    tool = build_consulta_tool("1234", ts, cs, customer_profile=PERFIL_QA8)
    saida = tool.invoke({"start_time": "2026-11-20T00:00:00-03:00", "end_time": "2026-11-21T00:00:00-03:00", "query": "QA Oito"})
    assert "evt_b" not in saida
    assert "QA Oito B" not in saida
    assert "(ocupado)" in saida
    assert "Nenhum agendamento deste cliente" in saida


def test_consulta_mostra_evento_do_proprio_cliente():
    ts, cs = _servicos([EVENTO_QA8])
    tool = build_consulta_tool("1234", ts, cs, customer_profile=PERFIL_QA8)
    saida = tool.invoke({"start_time": "2026-11-18T00:00:00-03:00", "end_time": "2026-11-19T00:00:00-03:00"})
    assert "evt_a" in saida


def test_cancelamento_bloqueado_para_evento_de_outro_cliente():
    ts, cs = _servicos([], evento_get=EVENTO_QA8B)
    tool = build_delete_tool("1234", ts, cs, customer_profile=PERFIL_QA8)
    saida = tool.invoke({"event_id": "evt_b"})
    assert "NÃO realizado" in saida
    cs.delete_event.assert_not_called()


def test_cancelamento_bloqueado_sem_identificar_cliente():
    ts, cs = _servicos([], evento_get=EVENTO_QA8)
    tool = build_delete_tool("1234", ts, cs, customer_profile={})
    assert "NÃO realizado" in tool.invoke({"event_id": "evt_a"})
    cs.delete_event.assert_not_called()


def test_cancelamento_do_proprio_evento_funciona():
    ts, cs = _servicos([], evento_get=EVENTO_QA8)
    tool = build_delete_tool("1234", ts, cs, customer_profile=PERFIL_QA8)
    assert "cancelado com sucesso" in tool.invoke({"event_id": "evt_a"})
    cs.delete_event.assert_called_once()


def test_cancelamento_pelo_numero_do_whatsapp():
    evento = {**EVENTO_QA8B, "private": {}, "description": "cliente +55 19 99999-0018"}
    ts, cs = _servicos([], evento_get=evento)
    tool = build_delete_tool("1234", ts, cs, customer_profile={}, base_thread_id="1234:5519999990018")
    assert "cancelado com sucesso" in tool.invoke({"event_id": "evt_b"})


def test_cancelamento_bloqueado_quando_evento_nao_pode_ser_lido():
    # get_event devolve None em erro da API: sem ler o evento não dá para provar a posse.
    ts, cs = _servicos([], evento_get=None)
    tool = build_delete_tool("1234", ts, cs, customer_profile=PERFIL_QA8)
    assert "NÃO realizado" in tool.invoke({"event_id": "evt_a"})
    cs.delete_event.assert_not_called()


def test_agendamento_grava_telefone_da_conversa_no_evento():
    from modules.agendamento.tools.google_calendario.agenda_tool import build_agendar_tool

    ts, cs = _servicos([])
    cs.check_availability.return_value = True
    cs.create_event.return_value = {"event_id": "evt1", "link": "http://x"}
    tool = build_agendar_tool("1234", ts, cs, customer_profile=PERFIL_QA8)
    tool.invoke({
        "summary": "Sessão - QA Oito",
        "start_time": "2026-11-18T16:00:00-03:00",
        "end_time": "2026-11-18T17:00:00-03:00",
        "cliente_nome": "QA Oito",
        "cliente_email": "qa8@example.com",
    })
    props = cs.create_event.call_args.kwargs["private_properties"]
    assert props == {"cliente_nome": "QA Oito", "cliente_email": "qa8@example.com", "cliente_telefone": "19999990008"}
