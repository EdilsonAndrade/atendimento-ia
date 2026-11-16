"""D4 — lembrete de retorno."""
import copy
import threading
from datetime import date, timedelta
from unittest.mock import MagicMock

from test_presence_confirmation import FakeBookingRepository, FakeEmail, FakeOptOut, FakeWhatsApp, booking, sp

from modules.presence_confirmation.application.ports import SendResult
from modules.presence_confirmation.domain.booking import PresenceSettings
from modules.return_reminder.application.run_return_cycle import RunReturnCycleUseCase
from modules.return_reminder.domain.models import (
    ReturnService,
    ReturnSettings,
    SettingOutOfRangeError,
    due_date,
    match_service,
)
from modules.waitlist.application.waitlist_service import Messaging

LIMPEZA = ReturnService("Limpeza", 180)
CORTE = ReturnService("Corte", 30)
ON = ReturnSettings(enabled=True, services=(LIMPEZA, CORTE))
TZ = "America/Sao_Paulo"


class FakeReturnSettings:
    def __init__(self, settings):
        self.settings = {"t1": settings}

    def list_enabled(self):
        return {k: v for k, v in self.settings.items() if v.enabled}


class FakeReminders:
    def __init__(self, bookings: FakeBookingRepository):
        self.bookings = bookings
        self.rows: dict[int, dict] = {}
        self._lock = threading.Lock()

    def list_past_bookings(self, tenant_id, start_from, start_to):
        return [copy.copy(b) for b in self.bookings.rows.values() if b.tenant_id == tenant_id
                and b.status in ("agendado", "confirmado") and start_from <= b.start_at < start_to]

    def client_bookings_after(self, tenant_id, phone, email, after):
        return [copy.copy(b) for b in self.bookings.rows.values() if b.tenant_id == tenant_id and b.start_at > after
                and b.status in ("agendado", "confirmado", "nao_confirmou") and b.belongs_to(email, [phone] if phone else [])]

    def claim(self, tenant_id, booking_id, servico, due):
        with self._lock:
            if any(r["booking_id"] == booking_id for r in self.rows.values()):
                return None
            rid = len(self.rows) + 1
            self.rows[rid] = dict(booking_id=booking_id, servico=servico, due=due, status="enviando")
            return rid

    def finish(self, reminder_id, status, channel=None, reason=None):
        self.rows[reminder_id].update(status=status, channel=channel, reason=reason)

    def release(self, reminder_id):
        with self._lock:
            if self.rows.get(reminder_id, {}).get("status") == "enviando":
                del self.rows[reminder_id]


class FakeTexts:
    def get(self, key):
        from prompts.system_prompt_loader import _FALLBACK_RETURN_TEXTS

        return _FALLBACK_RETURN_TEXTS[key]


class World:
    def __init__(self, settings=ON, whatsapp=None, opt_out=(), in_waitlist=False, site_url="https://site.exemplo/chat"):
        self.now = sp(2026, 11, 28, 10)
        self.bookings = FakeBookingRepository(now=lambda: self.now)
        self.reminders = FakeReminders(self.bookings)
        self.whatsapp = whatsapp or FakeWhatsApp()
        self.email = FakeEmail()
        self.waitlist = MagicMock(in_waitlist=MagicMock(return_value=in_waitlist))
        self.settings = FakeReturnSettings(settings)
        self.msg = Messaging(
            whatsapp=self.whatsapp, email=self.email, opt_out=FakeOptOut(opt_out),
            recipients=MagicMock(), texts=FakeTexts(),
            tenants=MagicMock(business_name=MagicMock(return_value="Clínica QA")),
            presence_settings=MagicMock(get=MagicMock(return_value=PresenceSettings(site_chat_url=site_url))),
            link_secret=None, public_base_url="https://api.exemplo.com",
        )
        # Ana fez limpeza em 01/06 (confirmada): retorno de 180 dias cai em 28/11.
        self.ana = self.bookings.add(booking(google_event_id="evt-ana", summary="Limpeza - Ana Souza",
                                             start_at=sp(2026, 6, 1, 14), end_at=sp(2026, 6, 1, 15),
                                             status="confirmado"))

    def cycle(self):
        return RunReturnCycleUseCase(self.settings, self.reminders, self.waitlist, self.msg,
                                     now=lambda: self.now).execute()


# ----------------------------------------------------------------- domínio
def test_retorno_de_180_dias_de_01_06_cai_em_28_11():
    assert due_date(sp(2026, 6, 1, 14), 180, TZ) == date(2026, 11, 28)
    assert match_service("Limpeza - Ana Souza", "Ana Souza", ON.services) == LIMPEZA
    assert match_service("Corte e barba - Ana", "Ana", ON.services) == CORTE
    assert match_service("Consulta", None, ON.services) is None
    both = (ReturnService("Limpeza", 180), ReturnService("Limpeza de pele", 30))
    assert match_service("Limpeza de pele - Bia", "Bia", both).servico == "Limpeza de pele"


def test_configuracao_valida_servicos():
    s = ReturnSettings().with_changes({"enabled": True, "services": [{"servico": "Limpeza", "interval_days": 180}]})
    assert s.services == (LIMPEZA,)
    for bad in ([{"servico": "", "interval_days": 10}], [{"servico": "X", "interval_days": 0}],
                [{"servico": "Corte", "interval_days": 30}, {"servico": "corte", "interval_days": 20}]):
        try:
            ReturnSettings().with_changes({"services": bad})
            raise AssertionError(bad)
        except SettingOutOfRangeError:
            pass


# ----------------------------------------------------------------- envio
def test_lembrete_sai_uma_vez_em_28_11_as_10h():
    w = World()
    w.now = sp(2026, 11, 28, 9, 59)
    assert w.cycle().sent == 0
    w.now = sp(2026, 11, 28, 10)
    assert w.cycle().sent == 1
    phone, texto, params = w.whatsapp.sent[0]
    assert phone == "5519999990001"
    assert texto.startswith("Olá, Ana! Já está na hora de voltar na Clínica QA para Limpeza.")
    assert "R$" not in texto
    w.now = sp(2026, 11, 28, 15)
    assert w.cycle().sent == 0 and len(w.whatsapp.sent) == 1
    assert w.reminders.rows[1]["status"] == "enviado" and w.reminders.rows[1]["due"] == date(2026, 11, 28)


def test_robos_em_paralelo_nao_duplicam():
    w = World(whatsapp=FakeWhatsApp(delay=0.02))
    threads = [threading.Thread(target=w.cycle) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(w.whatsapp.sent) == 1


def test_fora_da_janela_nao_envia():
    w = World()
    w.now = sp(2026, 11, 27, 15)
    assert w.cycle().sent == 0
    w.now = sp(2026, 12, 1, 10)  # passou da folga de 2 dias
    assert w.cycle().sent == 0
    w.now = sp(2026, 11, 30, 18)  # robô parado no dia: ainda sai dentro da folga
    assert w.cycle().sent == 1


def test_outro_horario_marcado_ou_fila_nao_envia():
    w = World()
    w.bookings.add(booking(google_event_id="evt-ana-2", summary="Consulta - Ana", start_at=sp(2026, 12, 5, 9),
                           end_at=sp(2026, 12, 5, 10), cliente_email=None))
    stats = w.cycle()
    assert stats.sent == 0 and stats.skipped == 1 and w.whatsapp.sent == []
    assert w.reminders.rows[1]["reason"] == "cliente já tem horário marcado"

    w = World(in_waitlist=True)
    assert w.cycle().skipped == 1 and w.whatsapp.sent == []


def test_ja_voltou_para_o_mesmo_servico_so_o_mais_recente_conta():
    w = World()
    w.bookings.add(booking(google_event_id="evt-ana-ago", summary="Limpeza - Ana", start_at=sp(2026, 8, 1, 14),
                           end_at=sp(2026, 8, 1, 15), status="confirmado"))
    stats = w.cycle()
    assert stats.sent == 0 and w.reminders.rows[1]["reason"] == "cliente já voltou para o mesmo serviço"


def test_cancelado_remarcado_e_nao_confirmou_nao_geram_retorno():
    for status in ("cancelado", "remarcado", "nao_confirmou"):
        w = World()
        w.bookings.rows[w.ana.id].status = status
        assert w.cycle().sent == 0 and w.reminders.rows == {}, status


def test_desligado_sem_servico_optout_e_madrugada_nada_sai():
    w = World(settings=ReturnSettings(enabled=False, services=(LIMPEZA,)))
    assert w.cycle().sent == 0
    w = World(settings=ReturnSettings(enabled=True, services=(CORTE,)))
    assert w.cycle().sent == 0
    w = World(opt_out={"5519999990001"})
    assert w.cycle().skipped == 1 and w.whatsapp.sent == [] and w.email.sent == []
    w = World()
    w.now = sp(2026, 11, 28, 22)
    assert w.cycle().sent == 0


def test_sem_telefone_vai_por_email_com_link_do_chat():
    w = World()
    w.bookings.rows[w.ana.id].cliente_telefone = None
    assert w.cycle().sent == 1
    to, subject, body = w.email.sent[0]
    assert to == ["ana@example.com"] and subject == "Hora de voltar: Limpeza"
    assert "https://site.exemplo/chat" in body and w.reminders.rows[1]["channel"] == "email"


def test_falha_transitoria_tenta_de_novo_e_sem_canal_nao_insiste():
    w = World(whatsapp=FakeWhatsApp(SendResult(False, "evolution fora", transient=True)))
    w.bookings.rows[w.ana.id].cliente_email = None
    stats = w.cycle()
    assert stats.retry_later == 1 and w.reminders.rows == {}
    w.whatsapp.result = SendResult(True)
    assert w.cycle().sent == 1

    w = World(whatsapp=FakeWhatsApp(SendResult(False, "meta fora da janela de 24h e sem template configurado")))
    w.bookings.rows[w.ana.id].cliente_email = None
    assert w.cycle().not_sent == 1
    assert w.cycle().not_sent == 0 and w.reminders.rows[1]["status"] == "nao_enviado"


def test_lembrete_entra_no_contexto_e_textos_sao_os_da_migration():
    import importlib.util
    from pathlib import Path

    from modules.conversation_history.domain.conversation_message import VALID_SOURCES
    from modules.presence_confirmation.application.graph_context import (
        PRESENCE_ROUTING_MARK,
        pending_to_graph_messages,
    )
    from prompts.system_prompt_loader import _FALLBACK_RETURN_TEXTS

    assert "retorno" in VALID_SOURCES
    msgs = pending_to_graph_messages([MagicMock(role="ai", source="retorno", content="Olá!")])
    assert [m.content for m in msgs] == ["Olá!", PRESENCE_ROUTING_MARK]
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0021_return_reminder.py"
    spec = importlib.util.spec_from_file_location("m0021", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert {k: v[1] for k, v in mod.RETURN_TEXTS.items()} == _FALLBACK_RETURN_TEXTS
    assert len(mod.revision) <= 32
    for texto in _FALLBACK_RETURN_TEXTS.values():
        assert "R$" not in texto and "preço" not in texto.lower()


def test_dia_do_retorno_conta_no_fuso_do_tenant():
    # atendimento às 22h30 de 31/05 em SP é 01/06 em UTC: o dia que vale é o local (31/05)
    assert due_date(sp(2026, 5, 31, 22, 30), 180, TZ) == date(2026, 11, 27)
    assert due_date(sp(2026, 5, 31, 22, 30), 180, TZ) == sp(2026, 5, 31, 22, 30).date() + timedelta(days=180)
