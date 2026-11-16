"""D3 — recuperação de quem conversou e não agendou."""
import copy
import threading
from datetime import date, timedelta
from unittest.mock import MagicMock

from test_presence_confirmation import FakeWhatsApp, sp

from modules.lead_recovery.application.run_recovery_cycle import RunRecoveryCycleUseCase, phone_of
from modules.lead_recovery.domain.recovery import (
    MODE_AUTOMATIC,
    RecoveryEntry,
    RecoverySettings,
    SettingOutOfRangeError,
    draft_is_safe,
    mentions_money,
)
from modules.presence_confirmation.application.ports import SendResult
from modules.presence_confirmation.domain.booking import PresenceSettings

AUTO = RecoverySettings(enabled=True, mode=MODE_AUTOMATIC)
APPROVAL = RecoverySettings(enabled=True)
PHONE = "5519999990001"
THREAD = f"t1:{PHONE}"
LAST_MSG = sp(2026, 11, 16, 10)  # última mensagem do cliente


class FakeQueue:
    """Mesmo CAS do adapter Postgres, com trava real."""

    def __init__(self):
        self.rows: dict[int, RecoveryEntry] = {}
        self.closed: dict[int, str] = {}
        self._lock = threading.Lock()

    def add(self, **kw):
        data = dict(id=len(self.rows) + 1, tenant_id="t1", base_thread_id=THREAD, outcome="sem_resposta",
                    draft_message="Oi, Ana! Conseguiu ver os horários de sexta? Posso reservar um para você.",
                    status="pendente", created_at=LAST_MSG + timedelta(minutes=30))
        data.update(kw)
        entry = RecoveryEntry(**data)
        self.rows[entry.id] = entry
        return entry

    def list_candidates(self, tenant_ids, statuses_by_tenant):
        return [copy.copy(e) for e in self.rows.values()
                if e.tenant_id in tenant_ids and e.status in statuses_by_tenant[e.tenant_id] and e.attempts < 2
                and e.outcome in ("pensando", "sem_resposta") and (e.draft_message or "").strip()]

    def claim_attempt(self, entry_id, expected_attempts, from_statuses, now):
        with self._lock:
            e = self.rows[entry_id]
            if e.attempts != expected_attempts or e.status not in from_statuses:
                return False
            e.attempts += 1
            e.last_attempt_at = now
            e.status = "enviado"
            return True

    def release_attempt(self, entry_id, claimed_attempts, previous_status, previous_last_attempt_at):
        with self._lock:
            e = self.rows[entry_id]
            if e.attempts != claimed_attempts or e.status != "enviado":
                return False
            e.attempts -= 1
            e.status = previous_status
            e.last_attempt_at = previous_last_attempt_at
            return True

    def close(self, entry_id, status, reason):
        with self._lock:
            e = self.rows[entry_id]
            if e.status not in ("pendente", "aprovado", "enviado"):
                return False
            e.status = status
            self.closed[entry_id] = reason
            return True


class FakeSettings:
    def __init__(self, settings):
        self.settings = {"t1": settings}

    def get(self, tenant_id):
        return self.settings.get(tenant_id)

    def list_enabled(self):
        return {k: v for k, v in self.settings.items() if v.enabled}


class FakeContacts:
    def __init__(self, opted_out=False, paused=False):
        self.opted_out = opted_out
        self.paused = paused

    def is_opted_out(self, tenant_id, phone):
        return self.opted_out

    def is_paused(self, tenant_id, phone, now):
        return self.paused or self.opted_out


class FakeCustomers:
    def __init__(self, booked=False, waitlist=False):
        self.booked = booked
        self.waitlist = waitlist

    def has_active_booking(self, tenant_id, phone, now):
        return self.booked

    def in_waitlist(self, tenant_id, phone, now):
        return self.waitlist


class FakeTexts:
    def get(self, key):
        from prompts.system_prompt_loader import _FALLBACK_RECOVERY_TEXTS

        return _FALLBACK_RECOVERY_TEXTS[key]


class World:
    def __init__(self, settings=AUTO, offer=(None, None), whatsapp=None, contacts=None, customers=None):
        self.now = sp(2026, 11, 16, 12)
        self.queue = FakeQueue()
        self.settings = FakeSettings(settings)
        self.last_inbound = LAST_MSG
        self.whatsapp = whatsapp or FakeWhatsApp()
        self.contacts = contacts or FakeContacts()
        self.customers = customers or FakeCustomers()
        self.offer = offer

    def cycle(self):
        return RunRecoveryCycleUseCase(
            queue=self.queue, settings=self.settings,
            presence_settings=MagicMock(get=MagicMock(return_value=PresenceSettings())),
            conversations=MagicMock(last_inbound_at=lambda tenant, thread: self.last_inbound),
            contacts=self.contacts, customers=self.customers,
            offers=MagicMock(current_offer=MagicMock(return_value=self.offer)),
            names=MagicMock(name_for=MagicMock(return_value="Ana Souza")),
            whatsapp=self.whatsapp, texts=FakeTexts(), now=lambda: self.now,
        ).execute()

    def at(self, hours_after_last_msg, minutes=0):
        self.now = LAST_MSG + timedelta(hours=hours_after_last_msg, minutes=minutes)
        return self.cycle()


# ----------------------------------------------------------------- domínio
def test_dinheiro_nunca_passa_e_desconto_so_com_o_texto_da_oferta_vigente():
    hoje = date(2026, 11, 16)
    oferta = ("10% de desconto na primeira sessão", date(2026, 11, 30))
    assert draft_is_safe("Oi! Conseguiu ver os horários de sexta?", None, None, hoje)
    for texto in ("O corte sai por R$ 50", "fica 80 reais", "custa 49,90", "o valor é bem acessível",
                  "Temos planos mensais"):
        assert mentions_money(texto), texto
        assert not draft_is_safe(texto, *oferta, hoje), texto  # dinheiro reprova MESMO com oferta vigente
    assert not draft_is_safe("Tenho 20% de desconto para você!", None, None, hoje)
    assert not draft_is_safe("Tenho 20% de desconto para você!", *oferta, hoje)  # desconto inventado
    assert draft_is_safe("Lembrando: 10% de desconto na primeira sessão até dia 30!", *oferta, hoje)
    assert not draft_is_safe("Lembrando: 10% de desconto na primeira sessão!", oferta[0], date(2026, 11, 1), hoje)
    assert not draft_is_safe("   ", None, None, hoje)
    assert draft_is_safe("Posso reservar sexta às 15:30?", None, None, hoje)  # horário não é preço


def test_configuracao_valida_faixas():
    s = RecoverySettings().with_changes({"enabled": True, "mode": "automatico", "first_attempt_hours": 12})
    assert s.mode == "automatico" and s.first_attempt_hours == 12
    for bad in ({"mode": "xpto"}, {"first_attempt_hours": 0}, {"second_attempt_hours": 24}):
        try:
            RecoverySettings().with_changes(bad)
            raise AssertionError(bad)
        except SettingOutOfRangeError:
            pass


def test_so_conversas_de_whatsapp():
    assert phone_of(THREAD) == PHONE
    assert phone_of("t1:3f2a9c1e-uuid-do-widget") is None


# ----------------------------------------------------------------- tempo
def test_automatico_tentativa_1_em_24h_e_2_em_72h_uma_vez_cada():
    w = World()
    w.queue.add()
    assert w.at(23, 59).first_sent == 0
    assert w.at(24).first_sent == 1
    assert w.whatsapp.sent[0][1].startswith("Oi, Ana! Conseguiu ver")  # o rascunho
    assert w.at(25).first_sent == 0
    assert w.at(71, 59).second_sent == 0
    assert w.at(72).second_sent == 1
    assert w.whatsapp.sent[1][1] == "Oi, Ana! Ainda posso te ajudar a marcar um horário? É só responder esta mensagem."
    assert w.at(200).as_dict() == w.cycle().as_dict() and len(w.whatsapp.sent) == 2
    assert w.queue.rows[1].attempts == 2


def test_robos_em_paralelo_mandam_cada_tentativa_uma_vez():
    w = World(whatsapp=FakeWhatsApp(delay=0.01))
    for _ in range(5):
        w.queue.add()
    w.now = LAST_MSG + timedelta(hours=24)
    threads = [threading.Thread(target=w.cycle) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(w.whatsapp.sent) == 5


def test_modo_aprovacao_nada_sai_ate_aprovar():
    w = World(settings=APPROVAL)
    w.queue.add()
    assert w.at(30).first_sent == 0 and w.whatsapp.sent == []
    w.queue.rows[1].status = "aprovado"  # PATCH status=aprovado
    assert w.at(31).first_sent == 1
    assert w.at(79).second_sent == 1  # a aprovação libera as duas (a 2 fica 48 h depois da 1)


def test_aprovacao_tardia_espaca_a_tentativa_2_e_expirada_nao_sai():
    w = World(settings=APPROVAL)
    w.queue.add(status="aprovado")
    assert w.at(54).first_sent == 1  # aprovado tarde: a 1 sai às 54 h
    assert w.at(72).second_sent == 0  # nunca menos de 48 h depois da 1
    assert w.at(101, 59).second_sent == 0
    assert w.at(102).second_sent == 1

    w = World(settings=APPROVAL)
    w.queue.add(status="aprovado")
    w.at(72)
    assert w.whatsapp.sent == [] and w.queue.rows[1].status == "encerrado"


def test_madrugada_nao_envia():
    w = World()
    w.queue.add()
    w.now = sp(2026, 11, 17, 22)
    assert w.cycle().first_sent == 0 and w.whatsapp.sent == []


# ----------------------------------------------------------------- paradas
def test_cliente_respondeu_entre_as_tentativas_a_2_nao_sai():
    w = World()
    w.queue.add()
    w.at(24)
    w.last_inbound = LAST_MSG + timedelta(hours=30)
    w.at(72)
    assert len(w.whatsapp.sent) == 1
    assert w.queue.rows[1].status == "encerrado" and w.queue.closed[1] == "cliente respondeu"


def test_agendou_entrou_na_fila_optout_pausada_ou_desligado_nada_sai():
    cases = [
        (dict(customers=FakeCustomers(booked=True)), "encerrado", "cliente agendou"),
        (dict(customers=FakeCustomers(waitlist=True)), "encerrado", "cliente entrou na fila de espera"),
        (dict(contacts=FakeContacts(opted_out=True)), "opt_out", "opt-out"),
        (dict(contacts=FakeContacts(paused=True)), "encerrado", "conversa pausada"),
    ]
    for kwargs, status, reason in cases:
        w = World(**kwargs)
        w.queue.add()
        w.at(24)
        assert w.whatsapp.sent == [], reason
        assert w.queue.rows[1].status == status and w.queue.closed[1] == reason

    w = World(settings=RecoverySettings(enabled=False, mode=MODE_AUTOMATIC))
    w.queue.add()
    w.at(24)
    assert w.whatsapp.sent == [] and w.queue.rows[1].status == "pendente"


def test_site_descartado_e_outcome_fechado_nao_recebem():
    w = World()
    w.queue.add(base_thread_id="t1:uuid-do-widget")
    w.queue.add(status="descartado")
    w.queue.add(outcome="fechado")
    w.queue.add(draft_message=None)
    w.at(24)
    assert w.whatsapp.sent == []


# ----------------------------------------------------------------- texto e canal
def test_rascunho_com_preco_vira_texto_padrao():
    w = World(offer=("10% de desconto na primeira sessão", date(2026, 11, 30)))
    w.queue.add(draft_message="Oi, Ana! O corte está R$ 50 com 10% de desconto na primeira sessão.")
    w.at(24)
    texto = w.whatsapp.sent[0][1]
    assert "R$" not in texto and texto.startswith("Oi, Ana! Vi que você conversou com a gente")


def test_falha_transitoria_tenta_de_novo_e_sem_canal_encerra():
    w = World(whatsapp=FakeWhatsApp(SendResult(False, "evolution fora", transient=True)))
    w.queue.add()
    stats = w.at(24)
    assert stats.retry_later == 1 and w.queue.rows[1].attempts == 0 and w.queue.rows[1].status == "pendente"
    w.whatsapp.result = SendResult(True)
    assert w.at(24, 10).first_sent == 1

    w = World(whatsapp=FakeWhatsApp(SendResult(False, "meta fora da janela de 24h e sem template configurado")))
    w.queue.add()
    stats = w.at(24)
    assert stats.not_sent == 1 and w.queue.rows[1].status == "encerrado"
    assert w.at(72).second_sent == 0


def test_mensagem_de_recuperacao_entra_no_contexto_e_marca_roteamento():
    from modules.conversation_history.domain.conversation_message import VALID_SOURCES
    from modules.presence_confirmation.application.graph_context import (
        PRESENCE_ROUTING_MARK,
        pending_to_graph_messages,
    )

    assert "recovery" in VALID_SOURCES
    msgs = pending_to_graph_messages([MagicMock(role="ai", source="recovery", content="Oi, Ana!")])
    assert [m.content for m in msgs] == ["Oi, Ana!", PRESENCE_ROUTING_MARK]


def test_textos_no_fallback_sao_os_da_migration():
    import importlib.util
    from pathlib import Path

    from prompts.system_prompt_loader import _FALLBACK_RECOVERY_TEXTS

    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0020_lead_recovery.py"
    spec = importlib.util.spec_from_file_location("m0020", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert {k: v[1] for k, v in mod.RECOVERY_TEXTS.items()} == _FALLBACK_RECOVERY_TEXTS
    assert len(mod.revision) <= 32
