"""EDI-141 — Confirmação automática de agendamento: vários lembretes, segundo aviso,
prazo, liberar vaga, botões, importação do Google, configuração e rotas."""
import importlib.util
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from modules.presence_confirmation.application.button_handler import PresenceButtonHandler
from modules.presence_confirmation.application.calendar_import import ImportCalendarBookingsUseCase
from modules.presence_confirmation.application.confirmation_settings import (
    AppointmentConfirmationService,
    InvalidSettingsError,
)
from modules.presence_confirmation.application.ports import SendResult, TemplateInfo
from modules.presence_confirmation.application.texts import booking_values
from modules.presence_confirmation.domain.booking import (
    REQUEST_CHANNEL_WHATSAPP,
    SOURCE_GOOGLE_CALENDAR,
    STATUS_AGENDADO,
    STATUS_CANCELADO,
    STATUS_CANCELAMENTO_SOLICITADO,
    STATUS_CONFIRMADO,
    STATUS_NAO_CONFIRMOU,
    STATUS_REMARCACAO_SOLICITADA,
    STATUS_REMARCADO,
    PresenceSettings,
    Reminder,
    api_status,
)
from modules.presence_confirmation.domain.buttons import build_payload, classify_button, parse_payload
from modules.presence_confirmation.domain.calendar_import import CalendarEvent, extract_contact
from modules.presence_confirmation.domain.schedule import (
    ACTION_EXPIRE,
    ACTION_FOLLOWUP,
    ACTION_REMINDER,
    NextAction,
    is_quiet,
    next_action,
)
from tests.unit.test_presence_confirmation import (
    FakeBookingRepository,
    FakeEmail,
    FakeSettings,
    FakeTexts,
    FakeWhatsApp,
    booking,
    make_cycle,
    sp,
)

TWO = PresenceSettings(
    enabled=True,
    reminders=(Reminder(48 * 60), Reminder(2 * 60)),
    no_response_followup_minutes=4 * 60,
    no_response_deadline_minutes=60,
)


# ------------------------------------------------------------------ settings
def test_settings_validam_lembretes_prazo_e_silencio():
    s = PresenceSettings().with_changes({
        "enabled": True,
        "reminders": [{"offset_minutes": 2880}, {"offset_minutes": 120}],
        "quiet_hours": {"start": "22:30", "end": "07:15"},
        "pre_appointment_instructions": "  Jejum de 8h  ",
        "no_response_followup_minutes": None,
        "no_response_deadline_minutes": 60,
    })
    assert [r.offset_minutes for r in s.sorted_reminders()] == [2880, 120]
    assert (s.quiet_start, s.quiet_end) == ("22:30", "07:15")
    assert s.pre_appointment_instructions == "Jejum de 8h"
    assert s.no_response_followup_minutes is None

    invalid = [
        {"reminders": [{"offset_minutes": 10}]},
        {"reminders": [{"offset_minutes": 120}, {"offset_minutes": 120}]},
        {"reminders": [{"offset_minutes": 60 * (i + 1)} for i in range(6)]},
        {"reminders": [{"offset_minutes": 120}], "no_response_deadline_minutes": 120},
        {"enabled": True, "reminders": []},
        {"quiet_hours": {"start": "25:00", "end": "08:00"}},
        {"no_response_action": "apagar"},
        {"pre_appointment_instructions": "x" * 1001},
        {"reminders": [{"offset_minutes": 600, "template_variables": ["senha"]}]},
        {"no_response_action": "release_slot", "no_response_deadline_minutes": 120},
    ]
    for changes in invalid:
        with pytest.raises(ValueError):
            PresenceSettings().with_changes(changes)


def test_silencio_com_minutos():
    s = PresenceSettings(quiet_start_hour=22, quiet_start_minute=30, quiet_end_hour=7, quiet_end_minute=15)
    assert not is_quiet(sp(2026, 11, 19, 22, 29), s)
    assert is_quiet(sp(2026, 11, 19, 22, 30), s)
    assert is_quiet(sp(2026, 11, 20, 7, 14), s)
    assert not is_quiet(sp(2026, 11, 20, 7, 15), s)


def test_status_para_a_api():
    assert api_status(booking()) == "scheduled"
    assert api_status(booking(confirmation_requests_sent=1)) == "sent"
    assert api_status(booking(status=STATUS_CANCELAMENTO_SOLICITADO)) == "cancel_requested"
    assert api_status(booking(status=STATUS_NAO_CONFIRMOU)) == "no_response"
    assert api_status(booking(status="remarcado")) == "rescheduled"


# ------------------------------------------------------------------ agenda
def test_dois_lembretes_saem_48h_e_2h_antes():
    b = booking(created_at=sp(2026, 11, 15, 10))  # horário: 20/11 15h
    assert next_action(b, TWO, sp(2026, 11, 18, 14, 59)) is None
    assert next_action(b, TWO, sp(2026, 11, 18, 15)) == NextAction(ACTION_REMINDER, 0)
    b.confirmation_requests_sent, b.reminders_sent = 1, 1
    b.last_request_at, b.last_request_channel = sp(2026, 11, 18, 15), REQUEST_CHANNEL_WHATSAPP
    assert next_action(b, TWO, sp(2026, 11, 18, 19)) == ACTION_FOLLOWUP
    b.confirmation_requests_sent, b.followup_sent, b.last_request_at = 2, True, sp(2026, 11, 18, 19)
    assert next_action(b, TWO, sp(2026, 11, 20, 12, 59)) is None
    assert next_action(b, TWO, sp(2026, 11, 20, 13)) == NextAction(ACTION_REMINDER, 1)
    b.confirmation_requests_sent, b.reminders_sent = 3, 2
    assert next_action(b, TWO, sp(2026, 11, 20, 14)) == ACTION_EXPIRE


def test_agendamento_recente_pula_o_lembrete_de_48h():
    b = booking(created_at=sp(2026, 11, 19, 9))  # 30h antes
    assert next_action(b, TWO, sp(2026, 11, 19, 10)) is None
    assert next_action(b, TWO, sp(2026, 11, 20, 13)) == NextAction(ACTION_REMINDER, 1)


def test_robo_parado_manda_so_o_lembrete_mais_recente():
    b = booking(created_at=sp(2026, 11, 10, 9))
    assert next_action(b, TWO, sp(2026, 11, 20, 13, 30)) == NextAction(ACTION_REMINDER, 1)


def test_segundo_aviso_espera_o_lembrete_que_chega_antes():
    settings = PresenceSettings(enabled=True, reminders=(Reminder(6 * 60), Reminder(2 * 60)),
                                no_response_followup_minutes=8 * 60, no_response_deadline_minutes=30)
    b = booking(created_at=sp(2026, 11, 10, 9), confirmation_requests_sent=1, reminders_sent=1,
                last_request_at=sp(2026, 11, 20, 9), last_request_channel=REQUEST_CHANNEL_WHATSAPP)
    # segundo aviso venceria às 17h, depois do lembrete das 13h
    assert next_action(b, settings, sp(2026, 11, 20, 12)) is None
    assert next_action(b, settings, sp(2026, 11, 20, 13)) == NextAction(ACTION_REMINDER, 1)


# ------------------------------------------------------------------ ciclo
class FakeTemplates:
    def __init__(self, info=None):
        self.info = info

    def get_approved(self, tenant_id, name, language=None):
        return self.info if self.info and self.info.name == name else None


CONFIRM_TPL = TemplateInfo(
    name="confirmacao_consulta", language="pt_BR",
    body="Olá, {{1}}! Sua consulta com {{2}} está marcada para {{3}}. Podemos confirmar?",
    variable_count=3, button_texts=("Confirmar", "Remarcar", "Cancelar"),
)


def test_lembrete_com_template_envia_variaveis_e_botoes():
    settings = PresenceSettings(enabled=True, reminders=(
        Reminder(24 * 60, "confirmacao_consulta", "pt_BR", ("nome", "empresa", "data_hora")),
    ))
    repo = FakeBookingRepository()
    repo.add(booking())
    wa = FakeWhatsApp()
    make_cycle(repo, sp(2026, 11, 19, 15, 5), whatsapp=wa, settings=FakeSettings(settings),
               templates=FakeTemplates(CONFIRM_TPL)).execute()
    _, _, params = wa.sent[0]
    assert params == ["Ana", "Barbearia QA", "20/11 às 15:00"]
    call = wa.calls[0]
    assert call["settings"].meta_template_name == "confirmacao_consulta"
    assert call["payloads"] == ["presence:1:confirm", "presence:1:reschedule", "presence:1:cancel"]
    assert "Barbearia QA" in call["template_text"]
    assert repo.rows[1].reminders_sent == 1


def test_instrucoes_pre_consulta_vao_no_texto():
    settings = PresenceSettings(enabled=True, pre_appointment_instructions="Venha em jejum.")
    repo = FakeBookingRepository()
    repo.add(booking())
    wa = FakeWhatsApp()
    make_cycle(repo, sp(2026, 11, 19, 15, 5), whatsapp=wa, settings=FakeSettings(settings)).execute()
    assert wa.sent[0][1].endswith("Orientações para o seu atendimento: Venha em jejum.")


def test_sem_resposta_com_release_slot_libera_a_vaga_e_avisa():
    settings = PresenceSettings(enabled=True, no_response_action="release_slot")
    repo = FakeBookingRepository()
    repo.add(booking(confirmation_requests_sent=2, reminders_sent=1, followup_sent=True,
                     last_request_at=sp(2026, 11, 19, 19), last_request_channel=REQUEST_CHANNEL_WHATSAPP))
    wa, email = FakeWhatsApp(), FakeEmail()
    canceller = MagicMock(cancel=MagicMock(return_value=True))
    stats = make_cycle(repo, sp(2026, 11, 20, 12, 1), whatsapp=wa, email=email,
                       settings=FakeSettings(settings), canceller=canceller).execute()
    assert stats.released == 1
    assert repo.rows[1].status == STATUS_CANCELADO and repo.rows[1].status_thread_id == "no_response_release"
    canceller.cancel.assert_called_once()
    assert "liberamos o horário" in wa.sent[0][1]
    assert "Vaga liberada" in email.sent[0][1]  # aviso à clínica
    # a vaga entra no encaixe (D2) pelo list_freed
    assert repo.list_freed(["t1"], sp(2026, 11, 20, 12), sp(2026, 11, 20, 12, 30))


def test_sem_resposta_com_notify_so_avisa():
    repo = FakeBookingRepository()
    repo.add(booking(confirmation_requests_sent=1, reminders_sent=1, followup_sent=True,
                     last_request_at=sp(2026, 11, 19, 15), last_request_channel=REQUEST_CHANNEL_WHATSAPP))
    canceller = MagicMock()
    make_cycle(repo, sp(2026, 11, 20, 12, 1), canceller=canceller).execute()
    assert repo.rows[1].status == STATUS_NAO_CONFIRMOU
    canceller.cancel.assert_not_called()


# ------------------------------------------------------------------ botões
def test_classifica_botoes_e_payload():
    assert [classify_button(t) for t in ("Confirmar", "Remarcar", "Cancelar", "Quero antecipar")] == [
        "confirm", "reschedule", "cancel", "other"]
    assert parse_payload(build_payload(7, "cancel_yes")).booking_id == 7
    assert parse_payload("presence:x:confirm") is None and parse_payload(None) is None


def _handler(repo, canceller=None, sender=None):
    return PresenceButtonHandler(
        bookings=repo, settings=FakeSettings(), sender=sender or FakeWhatsApp(), texts=FakeTexts(),
        tenants=MagicMock(business_name=MagicMock(return_value="Clínica QA")),
        canceller=canceller, now=lambda: sp(2026, 11, 19, 16),
    )


def _click(action, booking_id=1, phone="5519999990001"):
    return SimpleNamespace(payload=build_payload(booking_id, action), sender_phone=phone, text=action)


def test_botao_confirmar():
    repo = FakeBookingRepository()
    repo.add(booking(confirmation_requests_sent=1))
    sender = FakeWhatsApp()
    assert _handler(repo, sender=sender).handle("t1", _click("confirm")) is True
    assert repo.rows[1].status == STATUS_CONFIRMADO
    assert "Presença confirmada" in sender.replies[0][1]


def test_botao_cancelar_pergunta_e_sim_cancela():
    repo = FakeBookingRepository()
    repo.add(booking(confirmation_requests_sent=1))
    sender = FakeWhatsApp()
    canceller = MagicMock(cancel=MagicMock(return_value=True))
    handler = _handler(repo, canceller, sender)
    assert handler.handle("t1", _click("cancel")) is True
    assert repo.rows[1].status == STATUS_CANCELAMENTO_SOLICITADO
    _, text, buttons = sender.replies[0]
    assert "Quer mesmo cancelar" in text
    assert [b[0] for b in buttons] == ["presence:1:cancel_yes", "presence:1:cancel_no"]
    assert handler.handle("t1", _click("cancel_yes")) is True
    assert repo.rows[1].status == STATUS_CANCELADO
    canceller.cancel.assert_called_once()


def test_botao_cancelar_e_nao_mantem_confirmado():
    repo = FakeBookingRepository()
    repo.add(booking(status=STATUS_CANCELAMENTO_SOLICITADO))
    handler = _handler(repo, MagicMock())
    assert handler.handle("t1", _click("cancel_no")) is True
    assert repo.rows[1].status == STATUS_CONFIRMADO


def test_botao_remarcar_segue_para_a_ia():
    repo = FakeBookingRepository()
    repo.add(booking(confirmation_requests_sent=1))
    assert _handler(repo).handle("t1", _click("reschedule")) is False
    assert repo.rows[1].status == STATUS_REMARCACAO_SOLICITADA


def test_clique_de_outro_telefone_ou_tenant_nao_muda_nada():
    repo = FakeBookingRepository()
    repo.add(booking())
    handler = _handler(repo)
    assert handler.handle("t1", _click("confirm", phone="5511900000000")) is True
    assert handler.handle("t2", _click("confirm")) is True
    assert repo.rows[1].status == STATUS_AGENDADO
    assert handler.handle("t1", SimpleNamespace(payload="outro:1", sender_phone="x", text="x")) is False


@pytest.mark.parametrize("action", ["confirm", "cancel", "cancel_yes", "cancel_no", "reschedule"])
@pytest.mark.parametrize("status", [STATUS_AGENDADO, STATUS_CONFIRMADO, STATUS_NAO_CONFIRMOU])
def test_clique_depois_do_horario_explica_que_ja_passou(action, status):
    repo = FakeBookingRepository()
    repo.add(booking(start_at=sp(2026, 11, 19, 10), end_at=sp(2026, 11, 19, 11), status=status))
    sender = FakeWhatsApp()
    canceller = MagicMock()
    assert _handler(repo, canceller, sender).handle("t1", _click(action)) is True
    assert "19/11 às 10:00 já passou" in sender.replies[0][1]
    assert "{" not in sender.replies[0][1]
    assert repo.rows[1].status == status
    canceller.cancel.assert_not_called()


@pytest.mark.parametrize("status", [STATUS_CANCELADO, STATUS_REMARCADO])
def test_clique_em_horario_antigo_ja_cancelado_ou_remarcado(status):
    repo = FakeBookingRepository()
    repo.add(booking(start_at=sp(2026, 11, 19, 10), end_at=sp(2026, 11, 19, 11), status=status))
    sender = FakeWhatsApp()
    assert _handler(repo, sender=sender).handle("t1", _click("cancel")) is True
    assert "já foi atualizado" in sender.replies[0][1]


def test_regra_de_horario_passado_nos_nos_de_resposta_e_migration():
    import inspect
    from importlib import import_module

    from modules.ia import agent_graph
    from prompts.system_prompt_loader import _FALLBACK_PAST_BOOKING_TEXTS

    migration = import_module("migrations.versions.0024_past_booking_reply")
    assert len(migration.revision) <= 32 and migration.down_revision == "0023_appt_confirmation"
    assert {k: v[1] for k, v in migration.PAST_BOOKING_TEXTS.items()} == _FALLBACK_PAST_BOOKING_TEXTS
    for node in (agent_graph.institutional_node, agent_graph.operational_node, agent_graph.chitchat_node):
        assert "carregar_past_booking_rule()" in inspect.getsource(node), node.__name__


# ------------------------------------------------------------------ Google
def test_extrai_contato_do_evento():
    event = CalendarEvent("e1", "Maria Silva - (11) 98888-7777", "email: maria@ex.com", sp(2026, 11, 20, 10),
                          sp(2026, 11, 20, 11))
    contact = extract_contact(event)
    assert (contact.name, contact.phone, contact.email) == ("Maria Silva", "5511988887777", "maria@ex.com")
    assert extract_contact(CalendarEvent("e2", "Reunião", "", sp(2026, 11, 20, 10), sp(2026, 11, 20, 11))) is None


@pytest.mark.parametrize("summary, nome, servico", [
    ("Edilson 19 999525342", "Edilson", "atendimento"),
    ("Maria Silva - (11) 98888-7777", "Maria Silva", "atendimento"),
    ("Corte - Ana Souza", "Ana Souza", "Corte"),
    ("Limpeza de pele", "Ana", "Limpeza de pele"),
    ("Sessão 2 de 10", None, "Sessão 2 de 10"),
    (None, "Ana", "atendimento"),
])
def test_texto_ao_cliente_nao_repete_nome_e_telefone_do_titulo(summary, nome, servico):
    values = booking_values(booking(summary=summary, cliente_nome=nome), PresenceSettings())
    assert values["servico"] == servico


class FakeEvents:
    def __init__(self, events, fetched=None):
        self.events = events
        self.fetched = fetched or {}  # event_id → CalendarEvent | "gone" | Exception

    def list_events(self, tenant_id, start, end):
        return self.events

    def fetch_event(self, tenant_id, event_id):
        from modules.presence_confirmation.application.ports import EVENT_GONE

        value = self.fetched.get(event_id, EVENT_GONE)
        if isinstance(value, Exception):
            raise value
        return value


def test_importa_atualiza_e_cancela_eventos_do_google():
    now = sp(2026, 11, 18, 9)
    repo = FakeBookingRepository(now=lambda: now)
    repo.add(booking(google_event_id="ia-1"))  # criado pela IA: não é tocado
    e1 = CalendarEvent("g1", "Maria 11988887777", "", sp(2026, 11, 20, 10), sp(2026, 11, 20, 11),
                       created_at=sp(2026, 11, 10, 9))
    e2 = CalendarEvent("ia-1", "Corte 19999990001", "", sp(2026, 11, 20, 15), sp(2026, 11, 20, 16))
    importer = ImportCalendarBookingsUseCase(repo, FakeEvents([e1, e2, CalendarEvent(
        "g2", "Bloqueio", "", sp(2026, 11, 20, 12), sp(2026, 11, 20, 13))]))
    assert importer.execute("t1", TWO, now) == 1
    imported = repo.get_by_event("t1", "g1")
    assert imported.source == SOURCE_GOOGLE_CALENDAR and imported.cliente_telefone == "5511988887777"
    assert repo.get_by_event("t1", "ia-1").source == "agendamentos"
    assert importer.execute("t1", TWO, now) == 0  # idempotente

    repo.rows[imported.id].confirmation_requests_sent = 1
    moved = CalendarEvent("g1", "Maria 11988887777", "", sp(2026, 11, 20, 18), sp(2026, 11, 20, 19))
    ImportCalendarBookingsUseCase(repo, FakeEvents([moved])).execute("t1", TWO, now)
    assert repo.rows[imported.id].start_at == sp(2026, 11, 20, 18)
    assert repo.rows[imported.id].confirmation_requests_sent == 0

    # não veio na leitura e o Google não respondeu: não mexe
    ImportCalendarBookingsUseCase(repo, FakeEvents([], {"g1": RuntimeError("Google 500")})).execute("t1", TWO, now)
    assert repo.rows[imported.id].status == STATUS_AGENDADO
    # não veio na leitura, mas existe (movido para fora da janela): atualiza o horário
    far = CalendarEvent("g1", "Maria 11988887777", "", sp(2026, 11, 28, 10), sp(2026, 11, 28, 11))
    ImportCalendarBookingsUseCase(repo, FakeEvents([], {"g1": far})).execute("t1", TWO, now)
    assert repo.rows[imported.id].status == STATUS_AGENDADO
    assert repo.rows[imported.id].start_at == sp(2026, 11, 28, 10)
    # apagado no Google: cancela
    repo.rows[imported.id].start_at = sp(2026, 11, 20, 18)
    ImportCalendarBookingsUseCase(repo, FakeEvents([])).execute("t1", TWO, now)
    assert repo.rows[imported.id].status == STATUS_CANCELADO
    assert repo.get_by_event("t1", "ia-1").status == STATUS_AGENDADO


def test_falha_na_agenda_nao_para_o_ciclo():
    repo = FakeBookingRepository()
    repo.add(booking())
    importer = MagicMock(execute=MagicMock(side_effect=RuntimeError("Google 500")))
    wa = FakeWhatsApp()
    stats = make_cycle(repo, sp(2026, 11, 19, 15, 5), whatsapp=wa, importer=importer).execute()
    assert stats.errors == 1 and len(wa.sent) == 1


# ------------------------------------------------------------------ serviço
class MemorySettings(FakeSettings):
    def save(self, tenant_id, settings):
        self.settings[tenant_id] = settings


def _service(info=CONFIRM_TPL, repo=None):
    return AppointmentConfirmationService(MemorySettings(PresenceSettings()), repo or FakeBookingRepository(),
                                          FakeTemplates(info))


def test_servico_valida_template_aprovado_e_variaveis():
    service = _service()
    saved = service.update_settings("t1", {"enabled": True, "reminders": [
        {"offset_minutes": 1440, "template_name": "confirmacao_consulta"}]})
    assert saved.reminders[0].template_language == "pt_BR"
    assert saved.reminders[0].template_variables == ("nome", "empresa", "data_hora")
    with pytest.raises(InvalidSettingsError, match="aprovado"):
        service.update_settings("t1", {"reminders": [{"offset_minutes": 1440, "template_name": "outro"}]})
    with pytest.raises(InvalidSettingsError, match="variável"):
        service.update_settings("t1", {"reminders": [
            {"offset_minutes": 1440, "template_name": "confirmacao_consulta", "template_variables": ["nome"]}]})


def test_lista_de_confirmacoes_filtra_por_periodo_e_status():
    repo = FakeBookingRepository()
    repo.add(booking(start_at=sp(2026, 11, 20, 15)))
    repo.add(booking(google_event_id="e2", start_at=sp(2026, 11, 21, 9), status=STATUS_CONFIRMADO))
    repo.add(booking(google_event_id="e3", start_at=sp(2026, 12, 30, 9)))
    service = _service(repo=repo)
    from datetime import date

    items = service.list_confirmations("t1", date(2026, 11, 20), date(2026, 11, 21))
    assert [i.status for i in items] == ["scheduled", "confirmed"]
    assert [i.appointment_id for i in service.list_confirmations(
        "t1", date(2026, 11, 20), date(2026, 11, 21), "confirmed")] == [2]
    with pytest.raises(InvalidSettingsError):
        service.list_confirmations("t1", date(2026, 11, 21), date(2026, 11, 20))


# ------------------------------------------------------------------ rotas
def _client(service, exists=True):
    import app.api.v1.endpoints.appointment_confirmation as ep
    from app.core.admin_api_key import verificar_admin_api_key
    from app.core.client_auth import get_current_client

    app = FastAPI()
    app.include_router(ep.client_router, prefix="/api/v1")
    app.include_router(ep.admin_router, prefix="/api/v1")
    app.dependency_overrides[ep.get_service] = lambda: service
    app.dependency_overrides[ep.get_tenant_checker] = lambda: (lambda tenant_id: exists)
    app.dependency_overrides[get_current_client] = lambda: SimpleNamespace(tenant_id="t1")
    app.dependency_overrides[verificar_admin_api_key] = lambda: None
    return TestClient(app)


def test_rotas_do_portal():
    client = _client(_service())
    body = client.get("/api/v1/client/appointment-confirmation/settings").json()
    assert body["enabled"] is False and body["quiet_hours"] == {"start": "21:00", "end": "08:00"}
    ok = client.put("/api/v1/client/appointment-confirmation/settings", json={
        "enabled": True, "no_response_action": "release_slot",
        "reminders": [{"offset_minutes": 2880, "template_name": "confirmacao_consulta"}, {"offset_minutes": 180}],
        "no_response_deadline_minutes": 150, "quiet_hours": {"start": "22:00", "end": "08:00"},
        "site_chat_url": "https://site.com/chat",
    })
    assert ok.status_code == 200, ok.text
    assert ok.json()["site_chat_url"] == "https://site.com/chat"
    assert [r["offset_minutes"] for r in ok.json()["reminders"]] == [2880, 180]
    bad = client.put("/api/v1/client/appointment-confirmation/settings",
                     json={"reminders": [{"offset_minutes": 2880, "template_name": "nao_existe"}]})
    assert bad.status_code == 422 and "aprovado" in bad.json()["detail"]
    assert client.get("/api/v1/client/appointment-confirmations?from=2026-11-20&to=2026-11-21").json() == []
    assert client.get("/api/v1/client/appointment-confirmations?status=xpto").status_code == 422


def test_rotas_do_admin():
    client = _client(_service())
    assert client.get("/api/v1/tenants/t1/appointment-confirmation/settings").status_code == 200
    assert client.get("/api/v1/tenants/t1/appointment-confirmations").status_code == 200
    missing = _client(_service(), exists=False)
    assert missing.get("/api/v1/tenants/x/appointment-confirmation/settings").status_code == 404
    assert missing.put("/api/v1/tenants/x/appointment-confirmation/settings", json={}).status_code == 404


def test_portal_sem_login_recebe_401():
    import app.api.v1.endpoints.appointment_confirmation as ep

    app = FastAPI()
    app.include_router(ep.client_router, prefix="/api/v1")
    assert TestClient(app).get("/api/v1/client/appointment-confirmation/settings").status_code == 401


# ------------------------------------------------------------------ migration
def test_migration_textos_iguais_ao_fallback_e_revision_curta():
    from prompts.system_prompt_loader import _FALLBACK_APPT_CONFIRMATION_TEXTS

    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0023_appt_confirmation.py"
    spec = importlib.util.spec_from_file_location("m0023", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert len(module.revision) <= 32 and module.down_revision == "0022_results_panel"
    assert {k: v[1] for k, v in module.APPT_CONFIRMATION_TEXTS.items()} == _FALLBACK_APPT_CONFIRMATION_TEXTS
    assert len(_FALLBACK_APPT_CONFIRMATION_TEXTS["presence_cancel_yes_button"]) <= 20
    assert len(_FALLBACK_APPT_CONFIRMATION_TEXTS["presence_cancel_no_button"]) <= 20


# ------------------------------------------------------------------ correções da validação
def test_clicou_cancelar_e_sumiu_vira_nao_confirmou_no_prazo():
    repo = FakeBookingRepository()
    repo.add(booking(status=STATUS_CANCELAMENTO_SOLICITADO, confirmation_requests_sent=1, reminders_sent=1,
                     status_changed_at=sp(2026, 11, 19, 16),
                     last_request_at=sp(2026, 11, 19, 15), last_request_channel=REQUEST_CHANNEL_WHATSAPP))
    email = FakeEmail()
    make_cycle(repo, sp(2026, 11, 20, 11), email=email).execute()
    assert repo.rows[1].status == STATUS_CANCELAMENTO_SOLICITADO  # antes do prazo: espera
    make_cycle(repo, sp(2026, 11, 20, 12, 1), email=email).execute()
    assert repo.rows[1].status == STATUS_NAO_CONFIRMOU and len(email.sent) == 1


def test_falha_num_lembrete_posterior_nao_apaga_o_alerta():
    repo = FakeBookingRepository()
    repo.add(booking(cliente_email=None, created_at=sp(2026, 11, 10, 9), confirmation_requests_sent=1,
                     reminders_sent=1, followup_sent=True, last_request_at=sp(2026, 11, 18, 15),
                     last_request_channel=REQUEST_CHANNEL_WHATSAPP))
    wa = FakeWhatsApp(SendResult(False, "meta fora da janela de 24h e sem template configurado"))
    make_cycle(repo, sp(2026, 11, 20, 13, 5), whatsapp=wa, settings=FakeSettings(TWO)).execute()
    assert repo.rows[1].last_request_channel == REQUEST_CHANNEL_WHATSAPP  # não virou "none"
    make_cycle(repo, sp(2026, 11, 20, 14, 1), whatsapp=wa, settings=FakeSettings(TWO)).execute()
    assert repo.rows[1].status == STATUS_NAO_CONFIRMOU


def test_migration_aumenta_status_e_mantem_variaveis_da_d1():
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0023_appt_confirmation.py"
    source = path.read_text(encoding="utf-8")
    assert "ALTER COLUMN status TYPE character varying(32)" in source
    assert '["nome", "data", "hora"]' in source
    assert max(len(s) for s in ("cancelamento_solicitado", "remarcacao_solicitada")) <= 32


def test_clique_depois_do_prazo_nao_expira_na_hora():
    late = booking(status=STATUS_REMARCACAO_SOLICITADA, confirmation_requests_sent=1,
                   status_changed_at=sp(2026, 11, 20, 13), last_request_channel=REQUEST_CHANNEL_WHATSAPP)
    assert next_action(late, PresenceSettings(enabled=True), sp(2026, 11, 20, 13, 10)) is None


def test_importador_cancela_evento_apagado_mesmo_em_status_intermediario():
    now = sp(2026, 11, 18, 9)
    repo = FakeBookingRepository(now=lambda: now)
    b = repo.add(booking(google_event_id="g9", source=SOURCE_GOOGLE_CALENDAR, status=STATUS_CANCELAMENTO_SOLICITADO,
                         start_at=sp(2026, 11, 19, 10), end_at=sp(2026, 11, 19, 11)))
    ImportCalendarBookingsUseCase(repo, FakeEvents([])).execute("t1", TWO, now)
    assert repo.rows[b.id].status == STATUS_CANCELADO


# ------------------------------------------------------------------ aviso de vaga liberada
RELEASE_TPL = TemplateInfo(
    name="cancelamento_consulta", language="pt_BR",
    body="Olá, {{1}}! Como não recebemos sua confirmação, seu horário de {{2}} foi cancelado.",
    variable_count=2,
)


def _release(wa, *, template="cancelamento_consulta", info=RELEASE_TPL, email_ok=True, **overrides):
    """Expira um agendamento sem resposta com `release_slot` e devolve (repo, e-mails enviados)."""
    settings = PresenceSettings(
        enabled=True, no_response_action="release_slot", release_template_name=template,
        release_template_language="pt_BR" if template else None,
        release_template_variables=("nome", "data_hora") if template else (),
    )
    repo = FakeBookingRepository()
    values = dict(confirmation_requests_sent=1, reminders_sent=1, followup_sent=True,
                  last_request_at=sp(2026, 11, 19, 15), last_request_channel=REQUEST_CHANNEL_WHATSAPP)
    repo.add(booking(**{**values, **overrides}))
    email = FakeEmail(ok=email_ok)
    make_cycle(repo, sp(2026, 11, 20, 12, 1), whatsapp=wa, email=email, settings=FakeSettings(settings),
               canceller=MagicMock(cancel=MagicMock(return_value=True)), templates=FakeTemplates(info)).execute()
    assert repo.rows[1].status == STATUS_CANCELADO
    return repo, email.sent


def test_vaga_liberada_avisa_pelo_template():
    wa = FakeWhatsApp()
    _, emails = _release(wa)
    assert not getattr(wa, "replies", [])  # texto livre é recusado fora da janela de 24h
    call = wa.calls[0]
    assert call["settings"].meta_template_name == "cancelamento_consulta"
    assert wa.sent[0][2] == ["Ana", "20/11 às 15:00"]
    assert "foi cancelado" in call["template_text"]
    assert len(emails) == 1 and "ATENÇÃO" not in emails[0][2]


def test_vaga_liberada_sem_whatsapp_cai_no_email_do_cliente():
    wa = FakeWhatsApp(result=SendResult(False, "fora da janela"))
    _, emails = _release(wa, template=None, cliente_email="ana@example.com")
    assert wa.calls[0]["settings"].meta_template_name is None
    assert emails[0][0] == ["ana@example.com"]
    assert "ATENÇÃO" not in emails[1][2]


def test_vaga_liberada_sem_canal_avisa_a_empresa():
    wa = FakeWhatsApp(result=SendResult(False, "fora da janela"))
    _, emails = _release(wa, template=None, cliente_email=None)
    assert len(emails) == 1 and "não conseguimos avisar o cliente" in emails[0][2]


def test_vaga_liberada_depois_de_clique_recente_usa_texto():
    wa = FakeWhatsApp()
    _release(wa, status=STATUS_CANCELAMENTO_SOLICITADO, status_changed_at=sp(2026, 11, 20, 9))
    assert "liberamos o horário" in wa.replies[0][1] and not wa.sent


@pytest.mark.parametrize("action", ["confirm", "cancel", "cancel_yes", "cancel_no", "reschedule"])
@pytest.mark.parametrize("thread", ["no_response_release", "no_show_release"])
@pytest.mark.parametrize("day", [18, 20])  # horário já passou / ainda vai chegar
def test_clique_em_horario_liberado_diz_que_foi_cancelado(action, thread, day):
    repo = FakeBookingRepository()
    repo.add(booking(start_at=sp(2026, 11, day, 15), end_at=sp(2026, 11, day, 16), status=STATUS_CANCELADO,
                     status_thread_id=thread))
    sender, canceller = FakeWhatsApp(), MagicMock()
    assert _handler(repo, canceller, sender).handle("t1", _click(action)) is True
    assert f"{day}/11 às 15:00 foi cancelado" in sender.replies[0][1]
    assert repo.rows[1].status == STATUS_CANCELADO
    canceller.cancel.assert_not_called()


def test_ia_sabe_que_o_horario_foi_liberado():
    from modules.presence_confirmation.application.released_context import phone_from_thread, released_booking_block

    assert phone_from_thread("t1", "t1:5519999990001") == "5519999990001"
    assert phone_from_thread("t1", "t1:visitante-abc") is None
    assert phone_from_thread("t1", "t2:5519999990001") is None and phone_from_thread("t1", None) is None

    repo = FakeBookingRepository()
    repo.add(booking(status=STATUS_CANCELADO, status_thread_id="no_response_release",
                     status_changed_at=sp(2026, 11, 20, 12)))

    def block(phone, now):
        return released_booking_block(repo, FakeSettings(), FakeTexts(), "t1", phone, now)

    text = block("5519999990001", sp(2026, 11, 20, 13))
    assert "20/11 às 15:00" in text and "{" not in text
    assert "Ana Souza" in text and "ana@example.com" in text and "older appointment" in text
    # mesmo final com outro DDD: pode ser outra pessoa, não expõe o cadastro
    other = block("5511999990001", sp(2026, 11, 20, 13))
    assert "Ana" not in other and "ana@example.com" not in other and "5519999990001" not in other
    assert block("5511900000000", sp(2026, 11, 20, 13)) == ""
    assert block("5519999990001", sp(2026, 11, 25, 13)) == ""


def test_bloco_de_horario_liberado_entra_nos_tres_nos():
    import inspect

    from modules.ia import agent_graph

    for node in (agent_graph.institutional_node, agent_graph.operational_node, agent_graph.chitchat_node):
        assert "_released_booking_block(" in inspect.getsource(node), node.__name__


def test_template_do_aviso_e_validado_e_volta_na_api():
    client = _client(_service(info=RELEASE_TPL))
    url = "/api/v1/client/appointment-confirmation/settings"
    saved = client.put(url, json={"release_template_name": "cancelamento_consulta"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["release_template_variables"] == ["nome", "data_hora"]
    # corpo parcial sem os campos novos (portal antigo) não apaga o template
    assert client.put(url, json={"enabled": True}).json()["release_template_name"] == "cancelamento_consulta"
    assert client.put(url, json={"release_template_name": "nao_existe"}).status_code == 422
    assert client.put(url, json={"release_template_variables": ["nome"]}).status_code == 422
    cleared = client.put(url, json={"release_template_name": None}).json()
    assert cleared["release_template_name"] is None and cleared["release_template_variables"] == []


def test_migration_do_aviso_igual_ao_fallback():
    from importlib import import_module

    from prompts.system_prompt_loader import _FALLBACK_RELEASE_NOTICE_TEXTS

    migration = import_module("migrations.versions.0025_release_notice")
    assert len(migration.revision) <= 32 and migration.down_revision == "0024_past_booking_reply"
    assert {k: v[1] for k, v in migration.RELEASE_NOTICE_TEXTS.items()} == _FALLBACK_RELEASE_NOTICE_TEXTS
