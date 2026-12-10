"""D2 — fila de espera e encaixe automático."""
import copy
import threading
import time
from datetime import date, timedelta
from unittest.mock import MagicMock

from test_presence_confirmation import (
    SECRET,
    FakeBookingRepository,
    FakeEmail,
    FakeOptOut,
    FakeWhatsApp,
    booking,
    sp,
)

from modules.presence_confirmation.application.booking_lifecycle import BookingLifecycleUseCase
from modules.presence_confirmation.application.ports import SendResult
from modules.presence_confirmation.domain.booking import PresenceSettings
from modules.presence_confirmation.domain.link_token import ACTION_ACCEPT_SLOT, build_token
from modules.waitlist.application.waitlist_service import Messaging, RunWaitlistCycleUseCase, WaitlistUseCase
from modules.waitlist.domain.models import (
    CAND_ACEITOU,
    CAND_EXPIROU,
    CAND_OFERTADO,
    CAND_PERDEU,
    ENTRY_ATIVO,
    ENTRY_ENCAIXADO,
    ENTRY_VENCIDO,
    OFFER_ABERTA,
    OFFER_ENCERRADA,
    OFFER_PREENCHIDA,
    SlotOffer,
    WaitlistEntry,
    WaitlistSettings,
    service_matches,
    strip_client_name,
)

ON = WaitlistSettings(enabled=True)


# ----------------------------------------------------------------- fakes
class FakeWaitlistRepo:
    def __init__(self):
        self.rows: dict[int, WaitlistEntry] = {}
        self._next = 1

    def add(self, entry):
        entry = copy.copy(entry)
        entry.id = self._next
        entry.created_at = entry.created_at or sp(2026, 11, 16, 9) + timedelta(minutes=self._next)
        self._next += 1
        self.rows[entry.id] = entry
        return copy.copy(entry)

    def list_active(self, tenant_id, now):
        return [copy.copy(e) for e in sorted(self.rows.values(), key=lambda e: (e.created_at, e.id))
                if e.tenant_id == tenant_id and e.status == ENTRY_ATIVO and e.expires_at > now]

    def list_for_client(self, tenant_id):
        return [copy.copy(e) for e in self.rows.values() if e.tenant_id == tenant_id and e.status == ENTRY_ATIVO]

    def get(self, entry_id):
        return copy.copy(self.rows.get(entry_id))

    def set_status(self, entry_id, from_status, to_status):
        e = self.rows[entry_id]
        if e.status != from_status:
            return False
        e.status = to_status
        return True

    def expire(self, now):
        n = 0
        for e in self.rows.values():
            if e.status == ENTRY_ATIVO and e.expires_at <= now:
                e.status = ENTRY_VENCIDO
                n += 1
        return n


class FakeOfferRepo:
    """Mesmo compare-and-set do adapter Postgres, com trava real."""

    def __init__(self):
        self.offers = {}
        self.cands = {}
        self._next = 1
        self._lock = threading.Lock()

    def _id(self):
        self._next += 1
        return self._next - 1

    def create_for_booking(self, b):
        with self._lock:
            if any(o.source_booking_id == b.id for o in self.offers.values()):
                return None
            o = SlotOffer(tenant_id=b.tenant_id, source_booking_id=b.id, slot_start=b.start_at, slot_end=b.end_at,
                          servico=strip_client_name(b.summary, b.cliente_nome), id=self._id())
            self.offers[o.id] = o
            return copy.copy(o)

    def get(self, offer_id):
        return copy.copy(self.offers.get(offer_id))

    def list_open(self, tenant_ids):
        return [copy.copy(o) for o in self.offers.values() if o.status == OFFER_ABERTA and o.tenant_id in tenant_ids]

    def start_round(self, offer_id, expected_round, now):
        with self._lock:
            o = self.offers[offer_id]
            if o.status != OFFER_ABERTA or o.round != expected_round:
                return False
            o.round += 1
            o.round_started_at = now
            return True

    def close(self, offer_id, reason):
        with self._lock:
            o = self.offers[offer_id]
            if o.status != OFFER_ABERTA:
                return False
            o.status, o.closed_reason = OFFER_ENCERRADA, reason
            return True

    def fill(self, offer_id, candidate_id):
        with self._lock:
            o = self.offers[offer_id]
            if o.status != OFFER_ABERTA:
                return False
            o.status, o.filled_by_candidate_id = OFFER_PREENCHIDA, candidate_id
            return True

    def reopen(self, offer_id, candidate_id):
        with self._lock:
            o = self.offers[offer_id]
            if o.status != OFFER_PREENCHIDA or o.filled_by_candidate_id != candidate_id:
                return False
            o.status, o.filled_by_candidate_id = OFFER_ABERTA, None
            return True

    def set_filled_booking(self, offer_id, booking_id):
        self.offers[offer_id].filled_booking_id = booking_id

    def add_candidate(self, c):
        with self._lock:
            if any(x.offer_id == c.offer_id and x.client_key == c.client_key for x in self.cands.values()):
                return None
            c = copy.copy(c)
            c.id = self._id()
            self.cands[c.id] = c
            return copy.copy(c)

    def list_candidates(self, offer_id):
        return [copy.copy(c) for c in self.cands.values() if c.offer_id == offer_id]

    def get_candidate(self, candidate_id):
        return copy.copy(self.cands.get(candidate_id))

    def set_candidate(self, candidate_id, status=None, channel=None, link_nonce=None, sent_at=None):
        c = self.cands[candidate_id]
        c.status = status or c.status
        c.channel = channel or c.channel
        c.link_nonce = link_nonce or c.link_nonce
        c.sent_at = sent_at or c.sent_at

    def expire_round(self, offer_id):
        for c in self.cands.values():
            if c.offer_id == offer_id and c.status == CAND_OFERTADO:
                c.status = CAND_EXPIROU

    def list_offered_to_client(self, tenant_id):
        pairs = [(copy.copy(c), copy.copy(self.offers[c.offer_id])) for c in self.cands.values()
                 if self.offers[c.offer_id].tenant_id == tenant_id and c.status in (CAND_OFERTADO, CAND_EXPIROU, CAND_PERDEU)]
        return sorted(pairs, key=lambda p: -p[0].id)


class FakeWaitlistSettings:
    def __init__(self, settings=ON):
        self.settings = {"t1": settings}

    def get(self, tenant_id):
        return self.settings.get(tenant_id)

    def list_enabled(self):
        return {k: v for k, v in self.settings.items() if v.enabled}


class FakeCreator:
    def __init__(self, bookings, delay=0.0, fail=False):
        self.bookings = bookings
        self.lifecycle = BookingLifecycleUseCase(bookings)
        self.created = []
        self.delay = delay
        self.fail = fail

    def create(self, tenant_id, start, end, summary, nome, email, telefone, base_thread_id):
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            return None
        self.created.append((start, end, summary, nome))
        rec = booking(google_event_id=f"novo-{len(self.created)}", start_at=start, end_at=end, summary=summary,
                      cliente_nome=nome, cliente_email=email, cliente_telefone=telefone, base_thread_id=base_thread_id,
                      active_thread_id=None, created_at=None)
        return self.lifecycle.on_created(rec)


class FakeCanceller:
    def __init__(self, ok=True):
        self.ok = ok
        self.cancelled = []

    def cancel(self, b):
        self.cancelled.append(b.google_event_id)
        return self.ok


class FakeChecker:
    def __init__(self, free=True):
        self.free = free

    def is_free(self, tenant_id, start, end):
        return self.free


class FakeTexts:
    def get(self, key):
        from prompts.system_prompt_loader import _FALLBACK_PRESENCE_TEXTS, _FALLBACK_WAITLIST_TEXTS

        return {**_FALLBACK_PRESENCE_TEXTS, **_FALLBACK_WAITLIST_TEXTS}[key]


class World:
    """Cenário: segunda 16/11 12h. Ana cancelou o corte de sexta 20/11 às 15h."""

    def __init__(self, settings=ON, now=None, free=True, whatsapp=None, opt_out=(), creator_delay=0.0):
        self.now = now or sp(2026, 11, 16, 12)
        self.bookings = FakeBookingRepository(now=lambda: self.now)
        self.waitlist = FakeWaitlistRepo()
        self.offers = FakeOfferRepo()
        self.settings = FakeWaitlistSettings(settings)
        self.whatsapp = whatsapp or FakeWhatsApp()
        self.email = FakeEmail()
        self.canceller = FakeCanceller()
        self.checker = FakeChecker(free)
        self.creator = FakeCreator(self.bookings, delay=creator_delay)
        self.recipients = MagicMock(for_tenant=MagicMock(return_value=["recepcao@example.com"]))
        self.msg = Messaging(
            whatsapp=self.whatsapp, email=self.email, opt_out=FakeOptOut(opt_out), recipients=self.recipients,
            texts=FakeTexts(), tenants=MagicMock(business_name=MagicMock(return_value="Barbearia QA")),
            presence_settings=MagicMock(get=MagicMock(return_value=PresenceSettings())),
            link_secret=SECRET, public_base_url="https://api.exemplo.com",
        )
        self.source = self.bookings.add(booking(
            summary="Corte - Ana Souza", status="cancelado", status_changed_at=self.now - timedelta(minutes=10),
        ))

    def use_case(self):
        return WaitlistUseCase(self.waitlist, self.offers, self.bookings, self.settings, self.creator,
                               self.canceller, self.checker, self.msg, now=lambda: self.now)

    def cycle(self):
        return RunWaitlistCycleUseCase(self.waitlist, self.offers, self.bookings, self.settings, self.canceller,
                                       self.checker, self.msg, now=lambda: self.now).execute()

    def join(self, nome, phone, servico="corte", start=date(2026, 11, 18), end=date(2026, 11, 22), period=None,
             email=None):
        return self.use_case().join("t1", nome, phone, email, servico, start, end, period, f"t1:{phone}")

    def offer(self):
        return next(iter(self.offers.offers.values()))

    def cands(self):
        return sorted(self.offers.cands.values(), key=lambda c: c.id)


def _phones_sent(world):
    return [p for p, _, _ in world.whatsapp.sent]


def _four_in_line(w):
    for i, nome in enumerate(("Bia", "Caio", "Duda", "Edu"), start=2):
        w.join(nome, f"551999999000{i}")


# ----------------------------------------------------------------- domínio
def test_servico_compativel_ignora_nome_do_cliente():
    assert service_matches("corte", "Corte")
    assert service_matches(None, "Barba")
    assert not service_matches("corte", "Barba")
    assert service_matches("Corte - Fabi", "Corte", ignore=["Fabi"])
    assert not service_matches("Fabi", "Ana", ignore=["Fabi", "Ana"])
    assert strip_client_name("Corte - Ana Souza", "Ana Souza") == "Corte"


def test_entrada_respeita_janela_periodo_e_validade():
    now = sp(2026, 11, 16, 12)
    e = WaitlistEntry(tenant_id="t1", window_start=date(2026, 11, 18), window_end=date(2026, 11, 22),
                      expires_at=now + timedelta(days=14), servico="corte", period="tarde")
    assert e.accepts(sp(2026, 11, 20, 15), "Corte", "America/Sao_Paulo", now)
    assert not e.accepts(sp(2026, 11, 20, 9), "Corte", "America/Sao_Paulo", now)  # manhã
    assert not e.accepts(sp(2026, 11, 25, 15), "Corte", "America/Sao_Paulo", now)  # fora da janela
    e.expires_at = now
    assert not e.accepts(sp(2026, 11, 20, 15), "Corte", "America/Sao_Paulo", now)


# ----------------------------------------------------------------- rodadas
def test_vaga_aberta_vai_para_os_3_primeiros_da_fila():
    w = World()
    _four_in_line(w)
    stats = w.cycle()
    assert stats.offers_opened == 1 and stats.offers_sent == 3
    assert _phones_sent(w) == ["5519999990002", "5519999990003", "5519999990004"]
    texto = w.whatsapp.sent[0][1]
    assert "60 minutos" in texto and "15:00" in texto and "Ana" not in texto
    assert w.offer().servico == "Corte"


def test_ciclo_repetido_nao_reenvia_e_segunda_rodada_sai_apos_60_min():
    w = World()
    _four_in_line(w)
    w.bookings.add(booking(google_event_id="evt-fabi", cliente_nome="Fabi", cliente_telefone="5519999990009",
                           cliente_email=None, summary="Corte - Fabi", start_at=sp(2026, 11, 25, 15),
                           end_at=sp(2026, 11, 25, 15, 30), wants_earlier=True))
    w.cycle()
    w.now += timedelta(minutes=30)
    w.cycle()
    assert len(w.whatsapp.sent) == 3
    w.now += timedelta(minutes=31)
    w.cycle()
    assert _phones_sent(w)[3:] == ["5519999990005", "5519999990009"]  # resto da fila, depois quem quer adiantar
    assert [c.status for c in w.cands()[:3]] == [CAND_EXPIROU] * 3
    assert "antes do seu horário" in w.whatsapp.sent[4][1]


def test_sem_candidatos_encerra_e_avisa_a_recepcao():
    w = World()
    stats = w.cycle()
    assert stats.offers_closed == 1 and w.offer().status == OFFER_ENCERRADA
    assert w.email.sent and w.email.sent[0][0] == ["recepcao@example.com"]
    assert "Vaga não preenchida" in w.email.sent[0][1]


def test_google_ocupado_nao_oferta():
    w = World(free=False)
    _four_in_line(w)
    w.cycle()
    assert w.whatsapp.sent == [] and w.offer().status == OFFER_ENCERRADA
    assert w.email.sent == []  # a vaga não existe mais: nada a avisar


def test_tenant_desligado_optout_e_fila_vencida_nao_recebem():
    w = World(settings=WaitlistSettings(enabled=False))
    _four_in_line(w)
    w.cycle()
    assert w.whatsapp.sent == [] and w.offers.offers == {}

    w = World(opt_out={"5519999990002"})
    _four_in_line(w)
    w.waitlist.rows[2].expires_at = w.now  # Caio venceu
    w.cycle()
    assert _phones_sent(w) == ["5519999990004", "5519999990005"]
    assert w.waitlist.rows[2].status == ENTRY_VENCIDO


def test_menos_de_2h_encerra_sem_ofertar():
    w = World(now=sp(2026, 11, 20, 13, 30))
    _four_in_line(w)
    w.bookings.rows[w.source.id].status_changed_at = w.now
    w.cycle()
    assert w.whatsapp.sent == []


def test_madrugada_nao_envia():
    w = World(now=sp(2026, 11, 16, 23))
    _four_in_line(w)
    w.bookings.rows[w.source.id].status_changed_at = w.now
    w.cycle()
    assert w.whatsapp.sent == [] and w.offer().status == OFFER_ABERTA


def test_duracao_maior_que_a_vaga_nao_e_ofertada():
    w = World()
    w.bookings.add(booking(google_event_id="evt-fabi", cliente_nome="Fabi", cliente_telefone="5519999990009",
                           summary="Corte - Fabi", start_at=sp(2026, 11, 25, 15), end_at=sp(2026, 11, 25, 17),
                           wants_earlier=True))
    w.cycle()
    assert w.whatsapp.sent == [] and w.offer().status == OFFER_ENCERRADA


# ----------------------------------------------------------------- aceite
def test_primeiro_sim_leva_e_os_outros_sao_avisados():
    w = World()
    _four_in_line(w)
    w.cycle()
    bia, caio, duda = w.cands()
    result = w.use_case().accept_for_client("t1", None, ["5519999990003"])
    assert result.result == "accepted"
    assert w.creator.created == [(sp(2026, 11, 20, 15), sp(2026, 11, 20, 16), "Corte - Caio", "Caio")]
    assert w.offer().status == OFFER_PREENCHIDA
    assert w.offers.cands[caio.id].status == CAND_ACEITOU
    assert w.offers.cands[bia.id].status == CAND_PERDEU
    assert w.waitlist.rows[2].status == ENTRY_ENCAIXADO
    avisos = [p for p, t, _ in w.whatsapp.sent if "já foi preenchida" in t]
    assert sorted(avisos) == ["5519999990002", "5519999990004"]
    assert any("Encaixe feito" in s for _, s, _ in w.email.sent)
    late = w.use_case().accept_for_client("t1", None, ["5519999990002"])
    assert late.result == "filled"


def test_dois_sim_ao_mesmo_tempo_viram_um_encaixe_so():
    w = World(creator_delay=0.05)
    _four_in_line(w)
    w.cycle()
    ids = [c.id for c in w.cands()]
    results = []
    threads = [threading.Thread(target=lambda i=i: results.append(w.use_case().accept(i).result)) for i in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["accepted", "filled", "filled"]
    assert len(w.creator.created) == 1


def test_falha_ao_criar_reabre_a_vaga():
    w = World()
    _four_in_line(w)
    w.cycle()
    w.creator.fail = True
    assert w.use_case().accept(w.cands()[0].id).result == "error"
    assert w.offer().status == OFFER_ABERTA
    w.creator.fail = False
    assert w.use_case().accept(w.cands()[1].id).result == "accepted"


def test_adiantar_cancela_o_antigo_e_reoferta_o_horario_dele():
    w = World()
    fabi = w.bookings.add(booking(google_event_id="evt-fabi", cliente_nome="Fabi", cliente_telefone="5519999990009",
                                  cliente_email=None, summary="Corte - Fabi", start_at=sp(2026, 11, 25, 15),
                                  end_at=sp(2026, 11, 25, 15, 30), wants_earlier=True))
    w.cycle()
    assert _phones_sent(w) == ["5519999990009"]
    result = w.use_case().accept_for_client("t1", None, ["5519999990009"])
    assert result.result == "accepted"
    # mantém a duração dela (30 min) e o título do evento dela
    assert w.creator.created == [(sp(2026, 11, 20, 15), sp(2026, 11, 20, 15, 30), "Corte - Fabi", "Fabi")]
    assert w.canceller.cancelled == ["evt-fabi"]
    assert w.bookings.rows[fabi.id].status == "remarcado"
    assert w.bookings.rows[fabi.id].rescheduled_to_event_id == "novo-1"
    w.join("Gil", "5519999990010", start=date(2026, 11, 24), end=date(2026, 11, 26))
    w.now += timedelta(minutes=5)
    stats = w.cycle()
    assert stats.offers_opened == 1  # o horário antigo da Fabi virou vaga
    assert _phones_sent(w)[-1] == "5519999990010"


def test_link_do_email_mostra_e_so_o_post_aceita():
    w = World()
    w.join("Hana", None, email="hana@example.com")
    w.cycle()
    assert w.email.sent and "/api/v1/vaga/" in w.email.sent[0][2]
    cand = w.cands()[0]
    token = w.email.sent[0][2].split("/api/v1/vaga/")[1].split()[0]
    uc = w.use_case()
    assert uc.accept_link(SECRET, token, apply=False).result == "preview"
    assert w.offer().status == OFFER_ABERTA
    assert uc.accept_link(SECRET, token, apply=True).result == "accepted"
    assert uc.accept_link(SECRET, token, apply=True).result == "already"
    forged = build_token(SECRET, cand.id, ACTION_ACCEPT_SLOT, sp(2026, 11, 20, 13), "outro-nonce")
    assert uc.accept_link(SECRET, forged, apply=True).result == "invalid"
    # o link de vaga não vale no link de presença (D1)
    assert BookingLifecycleUseCase(w.bookings, now=lambda: w.now).apply_link(SECRET, token, apply=False).result == "invalid"


# ----------------------------------------------------- nao_confirmou → vaga
def _no_show(w, channel):
    return w.bookings.add(booking(google_event_id="evt-ns", cliente_nome="Ivo", cliente_telefone="5519999990011",
                                  cliente_email="ivo@example.com", start_at=sp(2026, 11, 17, 10),
                                  end_at=sp(2026, 11, 17, 11), status="nao_confirmou", last_request_channel=channel))


def test_nao_confirmou_so_e_liberado_com_a_opcao_ligada_e_pedido_entregue():
    w = World()
    ns = _no_show(w, "whatsapp")
    w.cycle()
    assert w.bookings.rows[ns.id].status == "nao_confirmou"

    w = World(settings=WaitlistSettings(enabled=True, release_no_shows=True))
    ns = _no_show(w, "whatsapp")
    stats = w.cycle()
    assert stats.released_no_shows == 1 and w.canceller.cancelled == ["evt-ns"]
    assert w.bookings.rows[ns.id].status == "cancelado"
    msg = next(t for p, t, _ in w.whatsapp.sent if p == "5519999990011")
    assert "não recebemos a confirmação" in msg and "marcar de novo" in msg

    w = World(settings=WaitlistSettings(enabled=True, release_no_shows=True))
    ns = _no_show(w, "email")
    w.cycle()
    assert w.bookings.rows[ns.id].status == "cancelado"
    assert w.email.sent[0][0] == ["ivo@example.com"] and "foi liberado" in w.email.sent[0][1]
    assert "não recebemos a confirmação" in w.email.sent[0][2]

    w = World(settings=WaitlistSettings(enabled=True, release_no_shows=True))
    ns = _no_show(w, "none")
    w.cycle()
    assert w.bookings.rows[ns.id].status == "nao_confirmou" and w.canceller.cancelled == []


# ----------------------------------------------------------------- tools
def test_tools_entrar_sair_e_aceitar_pelo_whatsapp():
    from modules.agendamento.tools.google_calendario.waitlist_tool import build_waitlist_tools

    w = World()
    uc = w.use_case()
    entrar, sair, adiantar, aceitar = build_waitlist_tools("t1", uc, base_thread_id="t1:5519999990002")
    out = entrar.invoke({"servico": "corte", "data_inicio": "2026-11-18", "data_fim": "2026-11-22", "periodo": "tarde"})
    assert "fila de espera" in out and w.waitlist.rows[1].cliente_telefone == "5519999990002"
    w.cycle()
    assert "Vaga confirmada" in aceitar.invoke({})
    assert "não está" in sair.invoke({})
    assert "Combinado" in adiantar.invoke({})  # o encaixe novo (20/11) está a mais de 2 dias
    assert w.bookings.get(w.offer().filled_booking_id).wants_earlier

    site = build_waitlist_tools("t1", uc, customer_profile={"telefone": "5519999990077"}, base_thread_id="t1:uuid-x")
    assert "só vale no WhatsApp" in site[3].invoke({})
    assert "NÃO registrado" in site[2].invoke({})


def test_whatsapp_falhou_cai_no_email():
    w = World(whatsapp=FakeWhatsApp(SendResult(False, "erro", transient=True)))
    w.join("Bia", "5519999990002", email="bia@example.com")
    stats = w.cycle()
    assert stats.offers_sent == 1 and "/api/v1/vaga/" in w.email.sent[0][2]
    assert w.cands()[0].channel == "email"


def test_quem_so_tem_email_recebe_aviso_de_vaga_preenchida_por_email():
    w = World()
    w.join("Bia", "5519999990002")
    w.join("Hana", None, email="hana@example.com")
    w.cycle()
    assert w.use_case().accept_for_client("t1", None, ["5519999990002"]).result == "accepted"
    aviso = [e for e in w.email.sent if e[0] == ["hana@example.com"]][-1]
    assert "já foi preenchida" in aviso[1] and "já foi preenchida" in aviso[2]


def test_textos_da_fila_no_fallback_sao_os_da_migration():
    import importlib.util
    from pathlib import Path

    from prompts.system_prompt_loader import _FALLBACK_WAITLIST_TEXTS

    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0019_waitlist.py"
    spec = importlib.util.spec_from_file_location("m0019", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert {k: v[1] for k, v in mod.WAITLIST_TEXTS.items()} == _FALLBACK_WAITLIST_TEXTS
