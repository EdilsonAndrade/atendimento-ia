"""Spec 020: convite de agenda (.ics) por e-mail ao cliente final."""
import contextlib
import io
from datetime import datetime, timezone
from unittest.mock import MagicMock

from modules.booking_invite.application.booking_invite_service import (
    BookingInviteService,
    InviteResult,
    invite_result_text,
)
from modules.booking_invite.domain.ics_builder import (
    METHOD_CANCEL,
    METHOD_REQUEST,
    InviteEvent,
    build_ics,
)
from modules.agendamento.tools.google_calendario.agenda_tool import build_agendar_tool
from modules.agendamento.tools.google_calendario.delete_agenda_tool import build_delete_tool
from prompts import system_prompt_loader as loader


def _event(**overrides):
    base = dict(
        uid="evt1@interasis.ai",
        start=datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc),
        end=datetime(2026, 11, 12, 13, 0, tzinfo=timezone.utc),
        summary="Corte, Barba; Ana",
        organizer_email="agenda@interasis.ai",
        organizer_name="InterasisAI",
        attendee_email="ana@outlook.com",
        attendee_name="Ana",
    )
    base.update(overrides)
    return InviteEvent(**base)


class _FakeSender:
    def __init__(self, configured=True, fail=False):
        self.configured = configured
        self.fail = fail
        self.from_address = "agenda@interasis.ai"
        self.from_name = "InterasisAI"
        self.calls = []

    def send(self, to_email, to_name, subject, body, ics, method):
        if self.fail:
            raise OSError("smtp down")
        self.calls.append(dict(to_email=to_email, subject=subject, body=body, ics=ics, method=method))


def _quiet():
    return contextlib.redirect_stdout(io.StringIO())


def _unfold(ics: str) -> str:
    return ics.replace("\r\n ", "")


# --- ics_builder -------------------------------------------------------------

def test_ics_request_tem_campos_de_convite():
    ics = _unfold(build_ics(_event(), METHOD_REQUEST))

    assert "METHOD:REQUEST" in ics
    assert "UID:evt1@interasis.ai" in ics
    assert "SEQUENCE:0" in ics
    assert "DTSTART:20261112T120000Z" in ics
    assert "SUMMARY:Corte\\, Barba\\; Ana" in ics
    assert "ORGANIZER;CN=\"InterasisAI\":mailto:agenda@interasis.ai" in ics
    assert "mailto:ana@outlook.com" in ics
    assert "STATUS:CONFIRMED" in ics
    assert "\r\n" in ics and "\n" not in ics.replace("\r\n", "")


def test_ics_cancel_mantem_uid_e_sobe_sequence():
    ics = _unfold(build_ics(_event(sequence=1), METHOD_CANCEL))

    assert "METHOD:CANCEL" in ics
    assert "UID:evt1@interasis.ai" in ics
    assert "SEQUENCE:1" in ics
    assert "STATUS:CANCELLED" in ics
    assert "VALARM" not in ics


def test_ics_dobra_linhas_longas_em_75_octetos():
    ics = build_ics(_event(description="Agendamento com acentuação " * 20), METHOD_REQUEST)

    for line in ics.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75


# --- BookingInviteService ----------------------------------------------------

def test_service_envia_convite_com_uid_do_evento():
    sender = _FakeSender()
    with _quiet():
        result = BookingInviteService(sender).send_invite(
            uid_seed="evt1", start="2026-11-12T09:00:00-03:00", end="2026-11-12T10:00:00-03:00",
            summary="Corte", attendee_email=" ana@gmail.com ", attendee_name="Ana",
        )

    assert result == InviteResult(sent=True, email="ana@gmail.com")
    assert sender.calls[0]["method"] == "REQUEST"
    assert "UID:evt1@interasis.ai" in _unfold(sender.calls[0]["ics"])
    assert "12/11/2026 às 09:00" in sender.calls[0]["body"]


def test_service_sem_email_nao_envia():
    sender = _FakeSender()
    result = BookingInviteService(sender).send_invite(
        uid_seed="evt1", start="2026-11-12T09:00:00", end="2026-11-12T10:00:00",
        summary="Corte", attendee_email=None,
    )

    assert result.sent is False and result.reason == "cliente_sem_email"
    assert sender.calls == []


def test_service_email_invalido_nao_envia():
    result = BookingInviteService(_FakeSender()).send_invite(
        uid_seed="evt1", start="2026-11-12T09:00:00", end="2026-11-12T10:00:00",
        summary="Corte", attendee_email="ana@",
    )

    assert result.reason == "email_invalido"


def test_service_falha_smtp_nunca_lanca():
    with _quiet():
        result = BookingInviteService(_FakeSender(fail=True)).send_invite(
            uid_seed="evt1", start="2026-11-12T09:00:00", end="2026-11-12T10:00:00",
            summary="Corte", attendee_email="ana@gmail.com",
        )

    assert result.sent is False and result.reason == "falha_envio"
    assert "NÃO" in invite_result_text(result)


def test_service_smtp_nao_configurado():
    with _quiet():
        result = BookingInviteService(_FakeSender(configured=False)).send_invite(
            uid_seed="evt1", start="2026-11-12T09:00:00", end="2026-11-12T10:00:00",
            summary="Corte", attendee_email="ana@gmail.com",
        )

    assert result.reason == "smtp_nao_configurado"


# --- tools Google Calendar ---------------------------------------------------

def test_agendar_horario_grava_email_no_evento_e_envia_convite():
    tenant_service = MagicMock()
    tenant_service.get_tenant_by_id.return_value = {"google_calendar_id": "cal@x.com", "name": "Barbearia X"}
    calendar_service = MagicMock()
    calendar_service.check_availability.return_value = True
    calendar_service.create_event.return_value = {"event_id": "evt1", "link": "http://x/evt1"}
    sender = _FakeSender()

    tool = build_agendar_tool("t1", tenant_service, calendar_service, invite_service=BookingInviteService(sender))
    with _quiet():
        saida = tool.invoke({
            "summary": "Corte - Ana",
            "start_time": "2026-11-12T09:00:00-03:00",
            "end_time": "2026-11-12T10:00:00-03:00",
            "cliente_nome": "Ana",
            "cliente_email": "ana@gmail.com",
        })

    props = calendar_service.create_event.call_args.kwargs["private_properties"]
    assert props == {"cliente_nome": "Ana", "cliente_email": "ana@gmail.com"}
    assert len(sender.calls) == 1
    assert "convite de agenda foi enviado para o e-mail ana@gmail.com" in saida


def test_agendar_horario_sem_email_agenda_sem_convite():
    tenant_service = MagicMock()
    tenant_service.get_tenant_by_id.return_value = {"google_calendar_id": "cal@x.com"}
    calendar_service = MagicMock()
    calendar_service.check_availability.return_value = True
    calendar_service.create_event.return_value = {"event_id": "evt1", "link": "http://x/evt1"}
    sender = _FakeSender()

    tool = build_agendar_tool("t1", tenant_service, calendar_service, invite_service=BookingInviteService(sender))
    with _quiet():
        saida = tool.invoke({
            "summary": "Corte",
            "start_time": "2026-11-12T09:00:00-03:00",
            "end_time": "2026-11-12T10:00:00-03:00",
        })

    assert "Agendamento confirmado" in saida
    assert "Nenhum convite" in saida
    assert sender.calls == []


def test_cancelar_evento_envia_cancel_com_mesmo_uid():
    tenant_service = MagicMock()
    tenant_service.get_tenant_by_id.return_value = {"google_calendar_id": "cal@x.com"}
    calendar_service = MagicMock()
    calendar_service.get_event.return_value = {
        "event_id": "evt1",
        "summary": "Corte - Ana",
        "start": "2026-11-12T09:00:00-03:00",
        "end": "2026-11-12T10:00:00-03:00",
        "private": {"cliente_email": "ana@gmail.com", "cliente_nome": "Ana"},
    }
    calendar_service.delete_event.return_value = {"status": "deleted", "event_id": "evt1"}
    sender = _FakeSender()

    # O cancelamento só passa para evento do próprio cliente (e-mail da conversa = e-mail do evento).
    tool = build_delete_tool(
        "t1", tenant_service, calendar_service,
        invite_service=BookingInviteService(sender),
        customer_profile={"email": "ana@gmail.com"},
    )
    with _quiet():
        saida = tool.invoke({"event_id": "evt1"})

    assert sender.calls[0]["method"] == "CANCEL"
    assert "UID:evt1@interasis.ai" in _unfold(sender.calls[0]["ics"])
    assert "SEQUENCE:1" in _unfold(sender.calls[0]["ics"])
    assert "cancelado com sucesso" in saida
    assert "cancelamento foi enviado" in saida


def test_cancelar_evento_sem_email_no_evento_nao_envia():
    tenant_service = MagicMock()
    tenant_service.get_tenant_by_id.return_value = {"google_calendar_id": "cal@x.com"}
    calendar_service = MagicMock()
    # Evento antigo, sem e-mail gravado: a posse é provada pelo telefone na descrição.
    calendar_service.get_event.return_value = {
        "event_id": "evt1",
        "summary": "Corte - Ana",
        "description": "Telefone: (19) 99999-0001",
        "start": "2026-11-12T09:00:00-03:00",
        "end": "2026-11-12T10:00:00-03:00",
        "private": {},
    }
    calendar_service.delete_event.return_value = {"status": "deleted", "event_id": "evt1"}
    sender = _FakeSender()

    tool = build_delete_tool(
        "t1", tenant_service, calendar_service,
        invite_service=BookingInviteService(sender),
        customer_profile={"telefone": "19999990001"},
    )
    with _quiet():
        saida = tool.invoke({"event_id": "evt1"})

    assert sender.calls == []
    assert saida == "Agendamento (ID: evt1) foi cancelado com sucesso."


# --- prompt -----------------------------------------------------------------

def test_booking_invite_rule_cai_no_fallback_quando_banco_falha(monkeypatch):
    class _DbError:
        def get_by_key(self, prompt_key):
            raise RuntimeError("connection refused")

    monkeypatch.setattr(loader, "SystemPromptsRepository", lambda get_connection_func: _DbError())

    with _quiet():
        assert loader.carregar_booking_invite_rule() == loader._FALLBACK_BOOKING_INVITE_RULE


def test_booking_invite_rule_usa_valor_do_banco(monkeypatch):
    class _Ok:
        def get_by_key(self, prompt_key):
            assert prompt_key == "booking_invite_rule"
            return {"current_version": "regra editada no admin"}

    monkeypatch.setattr(loader, "SystemPromptsRepository", lambda get_connection_func: _Ok())

    assert loader.carregar_booking_invite_rule() == "regra editada no admin"
