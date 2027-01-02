"""D1 — Confirmação de presença: agenda do robô, idempotência, canais, links,
remarcação e ganchos nas tools do Google Calendar."""
import copy
import importlib.util
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from modules.presence_confirmation.application.booking_lifecycle import BookingLifecycleUseCase
from modules.presence_confirmation.application.ports import SendResult
from modules.presence_confirmation.application.run_presence_cycle import RunPresenceCycleUseCase
from modules.presence_confirmation.domain.booking import (
    META_MODE_TEMPLATE,
    META_MODE_TEXT,
    REQUEST_CHANNEL_EMAIL,
    REQUEST_CHANNEL_NONE,
    REQUEST_CHANNEL_WHATSAPP,
    STATUS_AGENDADO,
    STATUS_CANCELADO,
    STATUS_CONFIRMADO,
    STATUS_NAO_CONFIRMOU,
    STATUS_REMARCADO,
    BookingRecord,
    PresenceSettings,
    choose_meta_mode,
    normalize_whatsapp_phone,
    same_phone,
)
from modules.presence_confirmation.domain.link_token import (
    ExpiredLinkToken,
    InvalidLinkToken,
    build_token,
    parse_token,
)
from modules.presence_confirmation.domain.schedule import (
    ACTION_EXPIRE,
    ACTION_FOLLOWUP,
    ACTION_REMINDER,
    next_action,
    reminder_due,
)

# Nomes da D1 mantidos nos testes: 1º pedido = lembrete 0; 2º pedido = segundo aviso.
ACTION_FIRST_REQUEST = ACTION_REMINDER
ACTION_SECOND_REQUEST = ACTION_FOLLOWUP


def first_request_due(b, settings):
    return reminder_due(b, settings, 0)

SP = ZoneInfo("America/Sao_Paulo")
SECRET = "segredo-de-teste-com-mais-de-32-caracteres!!"
ON = PresenceSettings(enabled=True)


def sp(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=SP)


def booking(**overrides) -> BookingRecord:
    data = dict(
        tenant_id="t1",
        google_event_id="evt-1",
        start_at=sp(2026, 11, 20, 15),
        end_at=sp(2026, 11, 20, 16),
        channel="whatsapp",
        summary="Corte",
        cliente_nome="Ana Souza",
        cliente_telefone="5519999990001",
        cliente_email="ana@example.com",
        base_thread_id="t1:5519999990001",
        active_thread_id="t1:5519999990001#abc",
        created_at=sp(2026, 11, 16, 10),
    )
    data.update(overrides)
    return BookingRecord(**data)


# ----------------------------------------------------------------- fakes
class FakeBookingRepository:
    """Mesma semântica de compare-and-set do adapter Postgres, com trava real."""

    def __init__(self, now=lambda: sp(2026, 11, 16, 12)):
        self.rows: dict[int, BookingRecord] = {}
        self._next = 1
        self._lock = threading.Lock()
        self._now = now

    def add(self, record: BookingRecord) -> BookingRecord:
        record.id = self._next
        self._next += 1
        self.rows[record.id] = record
        return record

    def save(self, record):
        with self._lock:
            if any(r.tenant_id == record.tenant_id and r.google_event_id == record.google_event_id for r in self.rows.values()):
                return None
            stored = copy.copy(record)
            stored.created_at = stored.created_at or self._now()
            return copy.copy(self.add(stored))

    def get(self, booking_id):
        row = self.rows.get(booking_id)
        return copy.copy(row) if row else None

    def get_by_event(self, tenant_id, event_id):
        for r in self.rows.values():
            if r.tenant_id == tenant_id and r.google_event_id == event_id:
                return copy.copy(r)
        return None

    def list_open(self, tenant_ids, now):
        return [copy.copy(r) for r in self.rows.values()
                if r.status in (STATUS_AGENDADO, "cancelamento_solicitado", "remarcacao_solicitada")
                and r.start_at > now and r.tenant_id in tenant_ids]

    def list_recent(self, tenant_id, since):
        return [copy.copy(r) for r in self.rows.values() if r.tenant_id == tenant_id and (
            r.start_at >= since or (r.created_at and r.created_at >= since)
            or (r.status_changed_at and r.status_changed_at >= since))]

    def claim_request(self, booking_id, expected_sent, now, reminder_index=None, followup=False):
        with self._lock:
            r = self.rows[booking_id]
            if r.status != STATUS_AGENDADO or r.confirmation_requests_sent != expected_sent:
                return False
            r.confirmation_requests_sent += 1
            r.last_request_at = now
            if reminder_index is not None:
                r.reminders_sent = reminder_index + 1
            r.followup_sent = r.followup_sent or followup
            return True

    def record_request(self, booking_id, channel, link_nonce=None, exhausted=False):
        with self._lock:
            r = self.rows[booking_id]
            r.last_request_channel = channel
            r.link_nonce = link_nonce or r.link_nonce

    def release_claim(self, booking_id, claimed_sent, previous_last_request_at,
                      previous_reminders_sent=None, previous_followup_sent=None):
        with self._lock:
            r = self.rows[booking_id]
            if r.status != STATUS_AGENDADO or r.confirmation_requests_sent != claimed_sent:
                return False
            r.confirmation_requests_sent -= 1
            r.last_request_at = previous_last_request_at
            if previous_reminders_sent is not None:
                r.reminders_sent = previous_reminders_sent
            if previous_followup_sent is not None:
                r.followup_sent = previous_followup_sent
            return True

    def list_between(self, tenant_id, start, end, statuses=None):
        return sorted((copy.copy(r) for r in self.rows.values() if r.tenant_id == tenant_id
                       and start <= r.start_at < end and (not statuses or r.status in statuses)),
                      key=lambda r: r.start_at)

    def list_by_source(self, tenant_id, source, start, end):
        return [copy.copy(r) for r in self.rows.values() if r.tenant_id == tenant_id and r.source == source
                and start <= r.start_at < end]

    def update_schedule(self, booking_id, start_at, end_at, summary, cliente_nome, cliente_telefone,
                        cliente_email, professional):
        r = self.rows[booking_id]
        if r.start_at != start_at and r.status == STATUS_AGENDADO:
            r.confirmation_requests_sent, r.reminders_sent, r.followup_sent = 0, 0, False
            r.last_request_at = r.last_request_channel = None
        r.start_at, r.end_at, r.summary = start_at, end_at, summary
        r.cliente_nome, r.cliente_telefone = cliente_nome, cliente_telefone
        r.cliente_email = cliente_email or r.cliente_email
        r.professional = professional or r.professional

    def last_released(self, tenant_id, phone, since):
        rows = [r for r in self.rows.values() if r.tenant_id == tenant_id and r.released_for_no_response
                and r.status_changed_at >= since and same_phone(r.cliente_telefone, phone)]
        return max(rows, key=lambda r: r.status_changed_at, default=None)

    def list_freed(self, tenant_ids, since, min_start):
        return [copy.copy(r) for r in self.rows.values() if r.tenant_id in tenant_ids
                and r.status in ("cancelado", "remarcado") and r.status_changed_at and r.status_changed_at >= since
                and r.start_at > min_start]

    def list_wants_earlier(self, tenant_id, after_start):
        return sorted((copy.copy(r) for r in self.rows.values() if r.tenant_id == tenant_id and r.wants_earlier
                       and r.status in ("agendado", "confirmado") and r.start_at > after_start), key=lambda r: r.id)

    def set_wants_earlier(self, booking_id):
        self.rows[booking_id].wants_earlier = True

    def list_no_shows(self, tenant_ids, min_start):
        return [copy.copy(r) for r in self.rows.values() if r.tenant_id in tenant_ids
                and r.status == "nao_confirmou" and r.start_at > min_start]

    def change_status(self, booking_id, from_statuses, to_status, now, clear_link_nonce=False,
                      expected_link_nonce=None, rescheduled_to_event_id=None, thread_id=None):
        with self._lock:
            r = self.rows[booking_id]
            if r.status not in from_statuses:
                return False
            if expected_link_nonce is not None and r.link_nonce != expected_link_nonce:
                return False
            r.status = to_status
            r.status_changed_at = now
            r.status_thread_id = thread_id
            if clear_link_nonce:
                r.link_nonce = None
            if rescheduled_to_event_id:
                r.rescheduled_to_event_id = rescheduled_to_event_id
            return True

    def set_rescheduled_from(self, booking_id, event_id):
        if self.rows[booking_id].rescheduled_from_event_id is None:
            self.rows[booking_id].rescheduled_from_event_id = event_id


class FakeSettings:
    def __init__(self, settings=ON):
        self.settings = {"t1": settings}

    def get(self, tenant_id):
        return self.settings.get(tenant_id)

    def list_enabled(self):
        return {k: v for k, v in self.settings.items() if v.enabled}


class FakeWhatsApp:
    def __init__(self, result=SendResult(True), delay=0.0):
        self.result = result
        self.sent = []
        self.delay = delay

    def send(self, booking, phone, text, params, settings, button_payloads=None, template_text=None,
             button_texts=None):
        if self.delay:
            import time

            time.sleep(self.delay)
        self.sent.append((phone, text, params))
        self.calls = getattr(self, "calls", []) + [dict(settings=settings, payloads=button_payloads,
                                                        template_text=template_text)]
        return self.result

    def reply(self, tenant_id, phone, text, buttons=None):
        self.replies = getattr(self, "replies", []) + [(phone, text, buttons)]
        return self.result.sent


class FakeEmail:
    def __init__(self, ok=True):
        self.ok = ok
        self.sent = []

    def send(self, to, subject, body):
        self.sent.append((to, subject, body))
        return self.ok


class FakeOptOut:
    def __init__(self, phones=()):
        self.phones = set(phones)

    def is_opted_out(self, tenant_id, phone):
        return phone in self.phones


class FakeTexts:
    def get(self, key):
        from prompts.system_prompt_loader import (
            _FALLBACK_APPT_CONFIRMATION_TEXTS,
            _FALLBACK_PAST_BOOKING_TEXTS,
            _FALLBACK_PRESENCE_TEXTS,
            _FALLBACK_RELEASE_NOTICE_TEXTS,
        )

        return {
            **_FALLBACK_PRESENCE_TEXTS, **_FALLBACK_APPT_CONFIRMATION_TEXTS, **_FALLBACK_PAST_BOOKING_TEXTS,
            **_FALLBACK_RELEASE_NOTICE_TEXTS,
        }[key]


def make_cycle(repo, now, whatsapp=None, email=None, opt_out=None, settings=None, secret=SECRET, **extra):
    return RunPresenceCycleUseCase(
        bookings=repo,
        settings=settings or FakeSettings(),
        whatsapp=whatsapp or FakeWhatsApp(),
        email=email or FakeEmail(),
        opt_out=opt_out or FakeOptOut(),
        recipients=MagicMock(for_tenant=MagicMock(return_value=["recepcao@example.com"])),
        texts=FakeTexts(),
        tenants=MagicMock(business_name=MagicMock(return_value="Barbearia QA")),
        link_secret=secret,
        public_base_url="https://api.exemplo.com",
        now=lambda: now,
        **extra,
    )


# ------------------------------------------------------- domínio: quando agir
def test_primeiro_pedido_sai_24h_antes():
    b = booking()
    assert first_request_due(b, ON) == sp(2026, 11, 19, 15)
    assert next_action(b, ON, sp(2026, 11, 19, 14, 59)) is None
    assert next_action(b, ON, sp(2026, 11, 19, 15)) == ACTION_FIRST_REQUEST


def test_pedido_que_cairia_na_madrugada_fica_para_as_8h():
    b = booking(start_at=sp(2026, 11, 20, 7), end_at=sp(2026, 11, 20, 8))
    assert first_request_due(b, ON) == sp(2026, 11, 19, 8)
    b2 = booking(start_at=sp(2026, 11, 20, 22), end_at=sp(2026, 11, 20, 23))
    # 22h da véspera → silêncio → 8h do dia do atendimento
    assert first_request_due(b2, ON) == sp(2026, 11, 20, 8)
    assert next_action(b2, ON, sp(2026, 11, 19, 23)) is None
    assert next_action(b2, ON, sp(2026, 11, 20, 8, 5)) == ACTION_FIRST_REQUEST


def test_nunca_envia_no_silencio():
    b = booking(confirmation_requests_sent=1, reminders_sent=1, last_request_at=sp(2026, 11, 19, 17),
                last_request_channel=REQUEST_CHANNEL_WHATSAPP, start_at=sp(2026, 11, 20, 15))
    # 2ª tentativa venceria às 21h → silêncio → 8h
    assert next_action(b, ON, sp(2026, 11, 19, 21, 30)) is None
    assert next_action(b, ON, sp(2026, 11, 20, 8)) == ACTION_SECOND_REQUEST


def test_agendamento_em_cima_da_hora_nao_recebe_pedido():
    b = booking(created_at=sp(2026, 11, 19, 20))  # menos de 24h antes das 15h do dia 20
    assert next_action(b, ON, sp(2026, 11, 20, 9)) is None


def test_segunda_tentativa_4h_depois_e_expira_3h_antes():
    b = booking(confirmation_requests_sent=1, reminders_sent=1, last_request_at=sp(2026, 11, 19, 15),
                last_request_channel=REQUEST_CHANNEL_WHATSAPP)
    assert next_action(b, ON, sp(2026, 11, 19, 18, 59)) is None
    assert next_action(b, ON, sp(2026, 11, 19, 19)) == ACTION_SECOND_REQUEST
    b.confirmation_requests_sent, b.followup_sent = 2, True
    assert next_action(b, ON, sp(2026, 11, 20, 11, 59)) is None
    assert next_action(b, ON, sp(2026, 11, 20, 12)) == ACTION_EXPIRE


def test_sem_pedido_enviado_nao_marca_nao_confirmou():
    assert next_action(booking(), ON, sp(2026, 11, 20, 13)) is None
    sem_canal = booking(confirmation_requests_sent=2, last_request_at=sp(2026, 11, 19, 15),
                        last_request_channel=REQUEST_CHANNEL_NONE)
    assert next_action(sem_canal, ON, sp(2026, 11, 20, 13)) is None


def test_tenant_desligado_nao_faz_nada():
    assert next_action(booking(), PresenceSettings(enabled=False), sp(2026, 11, 19, 15)) is None


def test_normaliza_telefone_para_whatsapp():
    assert normalize_whatsapp_phone("(19) 99999-0001") == "5519999990001"
    assert normalize_whatsapp_phone("+55 19 99999-0001") == "5519999990001"
    assert normalize_whatsapp_phone("1234") is None


def test_janela_de_24h_da_meta_conta_da_ultima_mensagem_recebida():
    now = datetime(2026, 11, 19, 15, tzinfo=timezone.utc)
    assert choose_meta_mode(now - timedelta(hours=23), now, None) == META_MODE_TEXT
    assert choose_meta_mode(now - timedelta(hours=25), now, "confirmacao") == META_MODE_TEMPLATE
    assert choose_meta_mode(None, now, "confirmacao") == META_MODE_TEMPLATE
    assert choose_meta_mode(now - timedelta(hours=25), now, None) is None


# ---------------------------------------------------------- ciclo do robô
def test_ciclo_envia_uma_vez_mesmo_rodando_duas_vezes():
    repo = FakeBookingRepository()
    repo.add(booking())
    wa = FakeWhatsApp()
    now = sp(2026, 11, 19, 15, 5)
    make_cycle(repo, now, whatsapp=wa).execute()
    make_cycle(repo, now, whatsapp=wa).execute()
    assert len(wa.sent) == 1
    phone, text, params = wa.sent[0]
    assert phone == "5519999990001"
    assert "Ana" in text and "15:00" in text and "R$" not in text
    assert params == []  # sem template no lembrete: texto livre
    assert repo.rows[1].last_request_channel == REQUEST_CHANNEL_WHATSAPP


def test_dois_processos_concorrentes_enviam_uma_vez_so():
    repo = FakeBookingRepository()
    for i in range(20):
        repo.add(booking(google_event_id=f"evt-{i}"))
    wa = FakeWhatsApp(delay=0.001)
    now = sp(2026, 11, 19, 15, 5)
    barrier = threading.Barrier(4)

    def run():
        barrier.wait()
        make_cycle(repo, now, whatsapp=wa).execute()

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(wa.sent) == 20
    assert all(r.confirmation_requests_sent == 1 for r in repo.rows.values())


def test_segunda_tentativa_usa_texto_de_reforco():
    repo = FakeBookingRepository()
    repo.add(booking(confirmation_requests_sent=1, reminders_sent=1, last_request_at=sp(2026, 11, 19, 15),
                     last_request_channel=REQUEST_CHANNEL_WHATSAPP))
    wa = FakeWhatsApp()
    make_cycle(repo, sp(2026, 11, 19, 19, 1), whatsapp=wa).execute()
    assert "Ainda não recebemos" in wa.sent[0][1]
    assert repo.rows[1].confirmation_requests_sent == 2


def test_expira_e_avisa_a_recepcao_uma_vez():
    repo = FakeBookingRepository()
    repo.add(booking(confirmation_requests_sent=2, last_request_at=sp(2026, 11, 19, 19),
                     last_request_channel=REQUEST_CHANNEL_WHATSAPP))
    email = FakeEmail()
    now = sp(2026, 11, 20, 12, 1)
    make_cycle(repo, now, email=email).execute()
    make_cycle(repo, now, email=email).execute()
    assert repo.rows[1].status == STATUS_NAO_CONFIRMOU
    assert len(email.sent) == 1
    to, subject, body = email.sent[0]
    assert to == ["recepcao@example.com"]
    assert "Ana Souza" in subject and "5519999990001" in body


def test_whatsapp_falhou_cai_no_email_com_links():
    repo = FakeBookingRepository()
    repo.add(booking())
    email = FakeEmail()
    make_cycle(repo, sp(2026, 11, 19, 15, 5), whatsapp=FakeWhatsApp(SendResult(False, "evolution 500")),
               email=email).execute()
    assert len(email.sent) == 1
    to, subject, body = email.sent[0]
    assert to == ["ana@example.com"]
    assert body.count("https://api.exemplo.com/api/v1/presenca/") == 3
    assert repo.rows[1].last_request_channel == REQUEST_CHANNEL_EMAIL
    assert repo.rows[1].link_nonce


def test_site_sem_telefone_vai_por_email():
    repo = FakeBookingRepository()
    repo.add(booking(cliente_telefone=None, channel="site"))
    wa, email = FakeWhatsApp(), FakeEmail()
    make_cycle(repo, sp(2026, 11, 19, 15, 5), whatsapp=wa, email=email).execute()
    assert wa.sent == [] and len(email.sent) == 1


def test_sem_canal_nenhum_nao_tenta_de_novo():
    repo = FakeBookingRepository()
    repo.add(booking(cliente_email=None))
    wa = FakeWhatsApp(SendResult(False, "meta fora da janela de 24h e sem template configurado"))
    make_cycle(repo, sp(2026, 11, 19, 15, 5), whatsapp=wa).execute()
    make_cycle(repo, sp(2026, 11, 19, 20, 0), whatsapp=wa).execute()
    make_cycle(repo, sp(2026, 11, 20, 12, 30), whatsapp=wa).execute()
    r = repo.rows[1]
    assert len(wa.sent) == 1
    assert r.last_request_channel == REQUEST_CHANNEL_NONE
    assert r.status == STATUS_AGENDADO  # nunca recebeu o pedido → não vira "não confirmou"


def test_opt_out_nao_recebe_nada():
    repo = FakeBookingRepository()
    repo.add(booking())
    wa, email = FakeWhatsApp(), FakeEmail()
    make_cycle(repo, sp(2026, 11, 19, 15, 5), whatsapp=wa, email=email,
               opt_out=FakeOptOut({"5519999990001"})).execute()
    assert wa.sent == [] and email.sent == []
    assert repo.rows[1].last_request_channel == REQUEST_CHANNEL_NONE


def test_tenant_desligado_ciclo_nao_envia():
    repo = FakeBookingRepository()
    repo.add(booking())
    wa = FakeWhatsApp()
    make_cycle(repo, sp(2026, 11, 19, 15, 5), whatsapp=wa,
               settings=FakeSettings(PresenceSettings(enabled=False))).execute()
    assert wa.sent == []


# ------------------------------------------------------------ links do e-mail
def test_token_valido_alterado_e_expirado():
    exp = datetime(2026, 11, 20, 18, tzinfo=timezone.utc)
    token = build_token(SECRET, 7, "confirmar", exp, "n1")
    claims = parse_token(SECRET, token, datetime(2026, 11, 19, tzinfo=timezone.utc))
    assert (claims.booking_id, claims.action, claims.nonce) == (7, "confirmar", "n1")
    payload, sig = token.split(".")
    with pytest.raises(InvalidLinkToken):
        parse_token(SECRET, payload[:-2] + "AA." + sig, datetime(2026, 11, 19, tzinfo=timezone.utc))
    with pytest.raises(InvalidLinkToken):
        parse_token("outro-segredo", token, datetime(2026, 11, 19, tzinfo=timezone.utc))
    with pytest.raises(ExpiredLinkToken):
        parse_token(SECRET, token, exp)


def _link_setup(now):
    repo = FakeBookingRepository(now=lambda: now)
    b = repo.add(booking(link_nonce="nonce-1", confirmation_requests_sent=1,
                         last_request_channel=REQUEST_CHANNEL_EMAIL, last_request_at=sp(2026, 11, 19, 15)))
    return repo, b


def test_link_confirmar_funciona_uma_vez():
    now = sp(2026, 11, 19, 16)
    repo, b = _link_setup(now)
    uc = BookingLifecycleUseCase(repo, FakeSettings(), now=lambda: now)
    token = build_token(SECRET, b.id, "confirmar", b.start_at, "nonce-1")
    assert uc.apply_link(SECRET, token).result == "confirmed"
    assert repo.rows[b.id].status == STATUS_CONFIRMADO
    assert uc.apply_link(SECRET, token).result == "already"


def test_link_cancelar_apaga_no_google():
    now = sp(2026, 11, 19, 16)
    repo, b = _link_setup(now)
    canceller = MagicMock(cancel=MagicMock(return_value=True))
    uc = BookingLifecycleUseCase(repo, FakeSettings(), canceller, now=lambda: now)
    outcome = uc.apply_link(SECRET, build_token(SECRET, b.id, "cancelar", b.start_at, "nonce-1"))
    assert outcome.result == "cancelled"
    canceller.cancel.assert_called_once()
    assert repo.rows[b.id].status == STATUS_CANCELADO


def test_link_remarcar_redireciona_sem_consumir():
    now = sp(2026, 11, 19, 16)
    repo, b = _link_setup(now)
    uc = BookingLifecycleUseCase(
        repo, FakeSettings(PresenceSettings(enabled=True, site_chat_url="https://site.com/chat")), now=lambda: now
    )
    token = build_token(SECRET, b.id, "remarcar", b.start_at, "nonce-1")
    out = uc.apply_link(SECRET, token)
    assert out.result == "reschedule" and out.redirect_url == "https://site.com/chat"
    assert repo.rows[b.id].link_nonce == "nonce-1"


def test_link_com_nonce_errado_ou_expirado():
    now = sp(2026, 11, 19, 16)
    repo, b = _link_setup(now)
    uc = BookingLifecycleUseCase(repo, FakeSettings(), now=lambda: now)
    assert uc.apply_link(SECRET, build_token(SECRET, b.id, "confirmar", b.start_at, "outro")).result == "already"
    assert uc.apply_link(SECRET, "lixo").result == "invalid"
    later = BookingLifecycleUseCase(repo, FakeSettings(), now=lambda: sp(2026, 11, 20, 15, 1))
    assert later.apply_link(SECRET, build_token(SECRET, b.id, "confirmar", b.start_at, "nonce-1")).result == "expired"


# --------------------------------------------- registro, cancelamento, remarcação
def test_criar_e_cancelar_atualiza_status():
    now = sp(2026, 11, 16, 12)
    repo = FakeBookingRepository(now=lambda: now)
    uc = BookingLifecycleUseCase(repo, now=lambda: now)
    saved = uc.on_created(booking(created_at=None))
    assert saved.id and repo.rows[saved.id].status == STATUS_AGENDADO
    assert uc.on_created(booking(created_at=None)) is None  # idempotente
    assert uc.on_cancelled("t1", "evt-1") == STATUS_CANCELADO


def test_cancelar_e_criar_outro_vira_remarcado():
    clock = {"now": sp(2026, 11, 19, 15, 10)}
    repo = FakeBookingRepository(now=lambda: clock["now"])
    uc = BookingLifecycleUseCase(repo, now=lambda: clock["now"])
    old = uc.on_created(booking(created_at=None))
    clock["now"] = sp(2026, 11, 19, 15, 20)
    assert uc.on_cancelled("t1", "evt-1", "t1:5519999990001#resposta") == STATUS_CANCELADO
    new = uc.on_created(booking(google_event_id="evt-2", start_at=sp(2026, 11, 21, 10),
                                end_at=sp(2026, 11, 21, 11), created_at=None,
                                active_thread_id="t1:5519999990001#resposta"))
    assert repo.rows[old.id].status == STATUS_REMARCADO
    assert repo.rows[old.id].rescheduled_to_event_id == "evt-2"
    assert repo.rows[new.id].rescheduled_from_event_id == "evt-1"


def test_criar_outro_e_depois_cancelar_o_antigo_vira_remarcado():
    clock = {"now": sp(2026, 11, 16, 10)}
    repo = FakeBookingRepository(now=lambda: clock["now"])
    uc = BookingLifecycleUseCase(repo, now=lambda: clock["now"])
    old = uc.on_created(booking(created_at=None))
    repo.rows[old.id].last_request_at = sp(2026, 11, 19, 15)  # recebeu o pedido de confirmação
    clock["now"] = sp(2026, 11, 19, 15, 10)
    new = uc.on_created(booking(google_event_id="evt-2", start_at=sp(2026, 11, 21, 10),
                                end_at=sp(2026, 11, 21, 11), created_at=None))
    clock["now"] = sp(2026, 11, 19, 15, 12)
    assert uc.on_cancelled("t1", "evt-1") == STATUS_REMARCADO
    assert repo.rows[new.id].rescheduled_from_event_id == "evt-1"
    assert repo.rows[old.id].rescheduled_to_event_id == "evt-2"


def test_cancelamento_de_outro_cliente_nao_vira_remarcado():
    clock = {"now": sp(2026, 11, 19, 15)}
    repo = FakeBookingRepository(now=lambda: clock["now"])
    uc = BookingLifecycleUseCase(repo, now=lambda: clock["now"])
    uc.on_created(booking(created_at=None))
    uc.on_created(booking(google_event_id="evt-2", cliente_telefone="5511988887777", cliente_email="bia@example.com",
                          active_thread_id="t1:5511988887777#x", created_at=None))
    clock["now"] = sp(2026, 11, 19, 15, 5)
    assert uc.on_cancelled("t1", "evt-1") == STATUS_CANCELADO


def test_confirmar_pelo_cliente_da_conversa():
    now = sp(2026, 11, 19, 16)
    repo = FakeBookingRepository(now=lambda: now)
    repo.add(booking(confirmation_requests_sent=1, last_request_at=sp(2026, 11, 19, 15)))
    repo.add(booking(google_event_id="evt-outro", cliente_telefone="5511988887777", cliente_email="bia@example.com"))
    uc = BookingLifecycleUseCase(repo, now=lambda: now)
    assert uc.confirm_for_client("t1", None, ["99990001"]).google_event_id == "evt-1"
    assert repo.rows[1].status == STATUS_CONFIRMADO
    assert repo.rows[2].status == STATUS_AGENDADO
    assert uc.confirm_for_client("t1", "ninguem@example.com", []) is None


# --------------------------------------------------------- ganchos nas tools
def _tenant_service():
    ts = MagicMock()
    ts.get_tenant_by_id.return_value = {"google_calendar_id": "cal@x", "name": "Barbearia QA"}
    return ts


def test_agendar_horario_grava_registro_local_com_telefone_do_whatsapp():
    from modules.agendamento.tools.google_calendario.agenda_tool import build_agendar_tool

    cs = MagicMock()
    cs.check_availability.return_value = True
    cs.create_event.return_value = {"event_id": "evt-9", "link": "l"}
    lifecycle = MagicMock()
    tool = build_agendar_tool(
        "t1", _tenant_service(), cs, "t1:5519999990001#abc", invite_service=MagicMock(),
        customer_profile={"nome": "Ana", "email": None, "telefone": "(19) 98888-7777"},
        base_thread_id="t1:5519999990001", booking_lifecycle=lifecycle,
    )
    tool.invoke({"summary": "Corte - Ana", "start_time": "2026-11-20T15:00:00-03:00",
                 "end_time": "2026-11-20T16:00:00-03:00", "cliente_nome": "Ana Souza",
                 "cliente_email": "ana@example.com"})
    record = lifecycle.on_created.call_args.args[0]
    assert record.google_event_id == "evt-9"
    assert record.cliente_telefone == "5519999990001"  # o número do canal vence o digitado
    assert record.channel == "whatsapp"
    assert record.start_at == sp(2026, 11, 20, 15)
    assert record.active_thread_id == "t1:5519999990001#abc"


def test_cancelar_evento_atualiza_registro_local():
    from modules.agendamento.tools.google_calendario.delete_agenda_tool import build_delete_tool

    cs = MagicMock()
    cs.get_event.return_value = {"event_id": "evt-9", "summary": "Corte", "description": "",
                                 "start": "2026-11-20T15:00:00-03:00", "end": "2026-11-20T16:00:00-03:00",
                                 "private": {"cliente_email": "ana@example.com"}}
    cs.delete_event.return_value = {"status": "deleted", "event_id": "evt-9"}
    lifecycle = MagicMock()
    tool = build_delete_tool("t1", _tenant_service(), cs, "th", invite_service=MagicMock(),
                             customer_profile={"email": "ana@example.com"}, booking_lifecycle=lifecycle)
    tool.invoke({"event_id": "evt-9"})
    lifecycle.on_cancelled.assert_called_once_with("t1", "evt-9", "th")


def test_tool_confirmar_presenca():
    from modules.agendamento.tools.google_calendario.presenca_tool import build_presenca_tool

    lifecycle = MagicMock()
    lifecycle.confirm_for_client.return_value = booking(status=STATUS_CONFIRMADO)
    tool = build_presenca_tool("t1", lifecycle, customer_profile={}, base_thread_id="t1:5519999990001")
    out = tool.invoke({})
    assert "Presença confirmada" in out and "20/11/2026 às 15:00" in out
    sem_cliente = build_presenca_tool("t1", lifecycle, customer_profile={}, base_thread_id="t1:uuid-do-widget")
    assert "NÃO registrada" in sem_cliente.invoke({})


# --------------------------------------------- WhatsApp: contexto e canal Meta
class FakeContext:
    def __init__(self, last_inbound=None):
        self.last_inbound = last_inbound
        self.added, self.removed, self.queried = [], [], []

    def last_inbound_at(self, tenant_id, base_thread_id):
        self.queried.append(base_thread_id)
        return self.last_inbound

    def add_pending(self, tenant_id, base_thread_id, text):
        self.added.append((base_thread_id, text))
        return len(self.added)

    def remove(self, message_id):
        self.removed.append(message_id)


def _sender(context, official=None, instance=None):
    from modules.presence_confirmation.infrastructure.whatsapp_presence_sender import WhatsAppPresenceSenderAdapter

    channels = MagicMock()
    channels.official.return_value = official
    channels.evolution_instance.return_value = instance
    return WhatsAppPresenceSenderAdapter(context, channels, now=lambda: datetime(2026, 11, 19, 18, tzinfo=timezone.utc))


def test_meta_dentro_da_janela_manda_texto_e_grava_contexto():
    gateway = MagicMock()
    ctx = FakeContext(last_inbound=datetime(2026, 11, 19, 1, tzinfo=timezone.utc))
    result = _sender(ctx, official=(gateway, "pn-1", "tok")).send(booking(), "5519999990001", "Olá", ["Ana"], ON)
    assert result.sent
    assert ctx.queried == ["t1:5519999990001"]
    gateway.send_text.assert_called_once_with("pn-1", "tok", "5519999990001", "Olá")
    assert ctx.added == [("t1:5519999990001", "Olá")]


def test_meta_dentro_da_janela_manda_os_botoes_do_template():
    gateway = MagicMock()
    ctx = FakeContext(last_inbound=datetime(2026, 11, 19, 1, tzinfo=timezone.utc))
    sender = _sender(ctx, official=(gateway, "pn-1", "tok"))
    args = dict(button_payloads=["presence:1:confirm", "presence:1:cancel"], button_texts=["Confirmar", "Cancelar"])
    assert sender.send(booking(), "5519999990001", "Olá", ["Ana"], ON, **args).sent
    gateway.send_buttons.assert_called_once_with(
        "pn-1", "tok", "5519999990001", "Olá",
        [("presence:1:confirm", "Confirmar"), ("presence:1:cancel", "Cancelar")])
    gateway.send_text.assert_not_called()

    # Acima do limite da mensagem com botões (1024), o lembrete sai como texto.
    assert sender.send(booking(), "5519999990001", "x" * 1025, ["Ana"], ON, **args).sent
    gateway.send_text.assert_called_once()
    gateway.send_buttons.assert_called_once()


def test_meta_fora_da_janela_usa_template_ou_nao_envia():
    gateway = MagicMock()
    ctx = FakeContext(last_inbound=datetime(2026, 11, 18, 17, tzinfo=timezone.utc))  # 25 h antes
    tpl = PresenceSettings(enabled=True, meta_template_name="confirmacao_presenca")
    assert _sender(ctx, official=(gateway, "pn-1", "tok")).send(
        booking(), "5519999990001", "Olá", ["Ana", "quinta", "15:00"], tpl).sent
    gateway.send_template.assert_called_once_with(
        "pn-1", "tok", "5519999990001", "confirmacao_presenca", "pt_BR",
        [{"type": "body", "parameters": [
            {"type": "text", "text": "Ana"},
            {"type": "text", "text": "quinta"},
            {"type": "text", "text": "15:00"},
        ]}])
    gateway.reset_mock()
    result = _sender(FakeContext(None), official=(gateway, "pn-1", "tok")).send(
        booking(), "5519999990001", "Olá", [], ON)
    assert not result.sent and "24h" in result.reason
    gateway.send_text.assert_not_called()


def test_falha_no_envio_remove_o_contexto_gravado():
    gateway = MagicMock()
    gateway.send_text.side_effect = RuntimeError("Graph API 500")
    ctx = FakeContext(last_inbound=datetime(2026, 11, 19, 10, tzinfo=timezone.utc))
    result = _sender(ctx, official=(gateway, "pn-1", "tok")).send(booking(), "5519999990001", "Olá", [], ON)
    assert not result.sent
    assert ctx.removed == [1]


def test_tenant_sem_whatsapp_nao_envia():
    result = _sender(FakeContext()).send(booking(), "5519999990001", "Olá", [], ON)
    assert not result.sent and "sem WhatsApp" in result.reason


# ------------------------------------- conversa: eco e roteamento da resposta
def test_eco_do_pedido_de_presenca_nao_vira_humano_assumindo():
    from modules.conversation_control.application.conversation_guard import Conversation, ConversationGuardUseCase

    log = MagicMock()
    log.exists_with_content_since.side_effect = lambda t, b, source, text, since: source == "presence"
    guard = ConversationGuardUseCase(MagicMock(), MagicMock(), log, MagicMock())
    conv = Conversation("t1", "5519999990001", "t1:5519999990001", "t1:5519999990001#a")
    assert guard.on_business_message(conv, "Olá, Ana!", device_source="web") == "ai"


def test_mensagem_de_presenca_e_valida_no_historico():
    from modules.conversation_history.domain.conversation_message import ConversationMessage

    msg = ConversationMessage("t1", "b", "a", "ai", "Olá", source="presence")
    assert msg.source == "presence"


# --------------------------------------------------- migration x fallback local
def test_textos_da_migration_iguais_ao_fallback():
    from prompts.system_prompt_loader import _FALLBACK_PRESENCE_TEXTS

    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0018_presence_confirm.py"
    spec = importlib.util.spec_from_file_location("m0018", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert len(module.revision) <= 32
    assert {k: v[1] for k, v in module.PRESENCE_TEXTS.items()} == _FALLBACK_PRESENCE_TEXTS
    for texto in _FALLBACK_PRESENCE_TEXTS.values():
        assert "R$" not in texto and "preço" not in texto.lower()


def test_config_por_tenant_valida_faixas():
    from modules.presence_confirmation.domain.booking import SettingOutOfRangeError

    assert PresenceSettings().enabled is False
    s = PresenceSettings().with_changes({"enabled": True, "reminders": [{"offset_minutes": 48 * 60}]})
    assert s.enabled and s.reminders[0].offset_minutes == 48 * 60
    with pytest.raises(SettingOutOfRangeError):
        PresenceSettings().with_changes({"no_response_followup_minutes": 0})
    with pytest.raises(ValueError):
        PresenceSettings().with_changes({"timezone": "Marte/Base"})


def test_resposta_ao_pedido_herda_intencao_operacional():
    from langchain_core.messages import AIMessage, HumanMessage

    from modules.conversation_history.domain.conversation_message import ConversationMessage
    from modules.presence_confirmation.application.graph_context import (
        PRESENCE_ROUTING_MARK,
        pending_to_graph_messages,
    )

    msgs = pending_to_graph_messages([
        ConversationMessage("t1", "b", "a", "ai", "Confirma amanhã às 15h?", source="presence"),
        ConversationMessage("t1", "b", "a", "ai", "mensagem do atendente", source="human"),
        ConversationMessage("t1", "b", "a", "human", "sim"),
    ])
    assert [type(m) for m in msgs] == [AIMessage, AIMessage, AIMessage, HumanMessage]
    assert msgs[1].content == PRESENCE_ROUTING_MARK == "Routing decision: OPERATIONAL"
    assert msgs[2].content == "mensagem do atendente"



# ------------------------------------------------- ajustes da revisão da D1
def test_dois_servicos_legitimos_cancelar_um_nao_vira_remarcado():
    """Cliente marcou dois serviços em conversas diferentes e cancela o mais antigo:
    sem pedido de confirmação antes e sem ser na mesma conversa → cancelado."""
    clock = {"now": sp(2026, 11, 19, 10)}
    repo = FakeBookingRepository(now=lambda: clock["now"])
    uc = BookingLifecycleUseCase(repo, now=lambda: clock["now"])
    old = uc.on_created(booking(created_at=None, active_thread_id="t1:5519999990001#a"))
    clock["now"] = sp(2026, 11, 19, 10, 30)
    uc.on_created(booking(google_event_id="evt-2", summary="Barba", created_at=None, active_thread_id="t1:5519999990001#b"))
    clock["now"] = sp(2026, 11, 19, 11)
    assert uc.on_cancelled("t1", "evt-1", "t1:5519999990001#c") == STATUS_CANCELADO
    assert repo.rows[old.id].rescheduled_to_event_id is None
    # e criar um terceiro depois, em outra conversa, também não liga ao cancelado
    clock["now"] = sp(2026, 11, 19, 11, 30)
    third = uc.on_created(booking(google_event_id="evt-3", created_at=None, active_thread_id="t1:5519999990001#d"))
    assert repo.rows[old.id].status == STATUS_CANCELADO
    assert repo.rows[third.id].rescheduled_from_event_id is None


def test_criar_e_cancelar_na_mesma_conversa_vira_remarcado():
    clock = {"now": sp(2026, 11, 16, 10)}
    repo = FakeBookingRepository(now=lambda: clock["now"])
    uc = BookingLifecycleUseCase(repo, now=lambda: clock["now"])
    old = uc.on_created(booking(created_at=None, active_thread_id="t1:5519999990001#a"))
    clock["now"] = sp(2026, 11, 18, 9)
    new = uc.on_created(booking(google_event_id="evt-2", created_at=None, active_thread_id="t1:5519999990001#b"))
    clock["now"] = sp(2026, 11, 18, 9, 5)
    assert uc.on_cancelled("t1", "evt-1", "t1:5519999990001#b") == STATUS_REMARCADO
    assert repo.rows[new.id].rescheduled_from_event_id == "evt-1"


def test_get_do_link_nao_muda_nada_e_post_aplica_uma_vez():
    now = sp(2026, 11, 19, 16)
    repo, b = _link_setup(now)
    canceller = MagicMock(cancel=MagicMock(return_value=True))
    uc = BookingLifecycleUseCase(repo, FakeSettings(), canceller, now=lambda: now)
    confirm = build_token(SECRET, b.id, "confirmar", b.start_at, "nonce-1")
    cancel = build_token(SECRET, b.id, "cancelar", b.start_at, "nonce-1")
    for _ in range(3):  # filtro de e-mail abrindo os links várias vezes
        assert uc.apply_link(SECRET, confirm, apply=False).result == "preview_confirm"
        assert uc.apply_link(SECRET, cancel, apply=False).result == "preview_cancel"
    canceller.cancel.assert_not_called()
    assert repo.rows[b.id].status == STATUS_AGENDADO and repo.rows[b.id].link_nonce == "nonce-1"
    assert uc.apply_link(SECRET, confirm, apply=True).result == "confirmed"
    assert uc.apply_link(SECRET, confirm, apply=True).result == "already"
    assert uc.apply_link(SECRET, cancel, apply=False).result == "already"


def test_falha_transitoria_de_smtp_tenta_de_novo_no_proximo_ciclo():
    repo = FakeBookingRepository()
    repo.add(booking(cliente_telefone=None, channel="site"))
    email = FakeEmail(ok=False)
    now = sp(2026, 11, 19, 15, 5)
    stats = make_cycle(repo, now, email=email).execute()
    r = repo.rows[1]
    assert stats.retry_later == 1 and stats.no_channel == 0
    assert r.confirmation_requests_sent == 0 and r.last_request_channel is None
    email.ok = True
    make_cycle(repo, sp(2026, 11, 19, 15, 15), email=email).execute()
    assert len(email.sent) == 2
    assert repo.rows[1].last_request_channel == REQUEST_CHANNEL_EMAIL
    assert repo.rows[1].confirmation_requests_sent == 1


def test_falha_transitoria_na_segunda_tentativa_preserva_o_horario_do_primeiro_pedido():
    repo = FakeBookingRepository()
    first = sp(2026, 11, 19, 15)
    repo.add(booking(cliente_email=None, confirmation_requests_sent=1, reminders_sent=1, last_request_at=first,
                     last_request_channel=REQUEST_CHANNEL_WHATSAPP))
    wa = FakeWhatsApp(SendResult(False, "evolution: 502", transient=True))
    make_cycle(repo, sp(2026, 11, 19, 19, 5), whatsapp=wa).execute()
    r = repo.rows[1]
    assert r.confirmation_requests_sent == 1 and r.last_request_at == first
    assert r.last_request_channel == REQUEST_CHANNEL_WHATSAPP


def test_sem_canal_estrutural_ainda_esgota():
    repo = FakeBookingRepository()
    repo.add(booking(cliente_email=None))
    wa = FakeWhatsApp(SendResult(False, "tenant sem WhatsApp conectado"))
    stats = make_cycle(repo, sp(2026, 11, 19, 15, 5), whatsapp=wa).execute()
    assert stats.no_channel == 1 and repo.rows[1].last_request_channel == REQUEST_CHANNEL_NONE


def test_falha_de_envio_no_whatsapp_e_transitoria():
    gateway = MagicMock()
    gateway.send_text.side_effect = RuntimeError("Graph API 500")
    ctx = FakeContext(last_inbound=datetime(2026, 11, 19, 10, tzinfo=timezone.utc))
    result = _sender(ctx, official=(gateway, "pn-1", "tok")).send(booking(), "5519999990001", "Olá", [], ON)
    assert result.transient
    assert not _sender(FakeContext()).send(booking(), "5519999990001", "Olá", [], ON).transient
