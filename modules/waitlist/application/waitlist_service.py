"""Fila de espera e encaixe automático (D2) — Application layer.

- `WaitlistUseCase`: o que o agente faz na conversa (entrar/sair da fila, pedir para
  adiantar, aceitar a vaga) e o aceite pelo link do e-mail.
- `RunWaitlistCycleUseCase`: o que o robô faz a cada ciclo (vence a fila, libera
  `nao_confirmou` se o tenant ligou, abre ofertas das vagas liberadas e roda as rodadas).

Concorrência: o "primeiro sim leva" é o `OfferRepository.fill` (UPDATE condicional
aberta → preenchida). Rodadas começam por `start_round` (CAS no número da rodada).
"""
import logging
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Callable

from modules.presence_confirmation.application.ports import (
    BookingRepository,
    CalendarCanceller,
    EmailSender,
    NotificationRecipients,
    OptOutChecker,
    PresenceSettingsRepository,
    TenantDirectory,
    TextProvider,
    WhatsAppPresenceSender,
)
from modules.presence_confirmation.application.texts import booking_values, render
from modules.presence_confirmation.domain.booking import (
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
    normalize_whatsapp_phone,
)
from modules.presence_confirmation.domain.link_token import (
    ACTION_ACCEPT_SLOT,
    ExpiredLinkToken,
    InvalidLinkToken,
    build_token,
    parse_token,
)
from modules.presence_confirmation.domain.schedule import is_quiet
from modules.waitlist.application.ports import (
    BookingCreator,
    CalendarChecker,
    OfferRepository,
    WaitlistRepository,
    WaitlistSettingsRepository,
)
from modules.waitlist.domain.models import (
    CAND_ACEITOU,
    CAND_EXPIROU,
    CAND_OFERTADO,
    CAND_PERDEU,
    ENTRY_ATIVO,
    ENTRY_ENCAIXADO,
    ENTRY_SAIU,
    KIND_ADIANTAR,
    KIND_FILA,
    MIN_LEAD,
    OFFER_ABERTA,
    PERIODS,
    STEP_CLOSE_NO_TIME,
    STEP_WAIT,
    OfferCandidate,
    SlotOffer,
    WaitlistEntry,
    WaitlistSettings,
    client_key,
    event_summary,
    next_offer_step,
    service_matches,
)

logger = logging.getLogger(__name__)

# Só pergunta "quer adiantar?" para agendamentos a mais de 2 dias (spec D2).
EARLIER_MIN_DISTANCE = timedelta(days=2)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _same_client(email, phones, cand_email, cand_phone) -> bool:
    from modules.presence_confirmation.domain.booking import same_phone

    if email and cand_email and email.strip().lower() == cand_email.strip().lower():
        return True
    return any(same_phone(cand_phone, p) for p in phones or ())


@dataclass(frozen=True)
class AcceptResult:
    result: str  # accepted | filled | too_late | not_found | error | preview | already | invalid
    booking: BookingRecord | None = None
    offer: SlotOffer | None = None


@dataclass
class Messaging:
    """Dependências de envio compartilhadas pelos dois casos de uso."""

    whatsapp: WhatsAppPresenceSender
    email: EmailSender
    opt_out: OptOutChecker
    recipients: NotificationRecipients
    texts: TextProvider
    tenants: TenantDirectory
    presence_settings: PresenceSettingsRepository
    link_secret: str | None
    public_base_url: str

    def settings_for(self, tenant_id: str) -> PresenceSettings:
        try:
            return self.presence_settings.get(tenant_id) or PresenceSettings()
        except Exception:
            return PresenceSettings()

    def values(self, tenant_id: str, start: datetime, end: datetime, summary: str | None, nome: str | None,
               telefone: str | None = None, email: str | None = None) -> dict:
        fake = BookingRecord(tenant_id=tenant_id, google_event_id="", start_at=start, end_at=end, channel="site",
                             summary=summary, cliente_nome=nome, cliente_telefone=telefone, cliente_email=email)
        return booking_values(fake, self.settings_for(tenant_id), self.tenants.business_name(tenant_id))

    def to_client(self, tenant_id: str, phone: str | None, email: str | None, whatsapp_key: str,
                  values: dict, email_subject_key: str | None = None, email_body_key: str | None = None,
                  meta_template: str | None = None, meta_language: str | None = None) -> tuple[str, bool]:
        """Manda ao cliente: WhatsApp se houver telefone; senão (ou se falhar) e-mail.
        Devolve (canal, transitório)."""
        settings = self.settings_for(tenant_id)
        phone = normalize_whatsapp_phone(phone)
        transient = False
        if phone and self.opt_out.is_opted_out(tenant_id, phone):
            return REQUEST_CHANNEL_NONE, False
        if phone:
            wa_settings = PresenceSettings(**{
                **settings.as_dict(), "meta_template_name": meta_template,
                "meta_template_language": meta_language or settings.meta_template_language,
            })
            result = self.whatsapp.send(
                SimpleNamespace(tenant_id=tenant_id), phone, render(self.texts.get(whatsapp_key), **values),
                [values["nome"], values["data"], values["hora"]], wa_settings,
            )
            if result.sent:
                return REQUEST_CHANNEL_WHATSAPP, False
            transient = result.transient
        if email and email_subject_key and email_body_key:
            ok = self.email.send(
                [email], render(self.texts.get(email_subject_key), **values),
                render(self.texts.get(email_body_key), **values),
            )
            if ok:
                return REQUEST_CHANNEL_EMAIL, False
            transient = True
        return REQUEST_CHANNEL_NONE, transient

    def to_reception(self, tenant_id: str, subject_key: str, body_key: str, values: dict) -> None:
        try:
            to = self.recipients.for_tenant(tenant_id)
            if to:
                self.email.send(to, render(self.texts.get(subject_key), **values),
                                render(self.texts.get(body_key), **values))
        except Exception as exc:
            logger.error(f"[D2] Falha ao avisar a recepção (tenant {tenant_id}): {exc}")

    def accept_link(self, candidate_id: int, nonce: str, expires_at: datetime) -> str:
        token = build_token(self.link_secret, candidate_id, ACTION_ACCEPT_SLOT, expires_at, nonce)
        return f"{self.public_base_url.rstrip('/')}/api/v1/vaga/{token}"


class WaitlistUseCase:
    def __init__(
        self,
        waitlist: WaitlistRepository,
        offers: OfferRepository,
        bookings: BookingRepository,
        settings: WaitlistSettingsRepository,
        creator: BookingCreator,
        canceller: CalendarCanceller,
        checker: CalendarChecker,
        messaging: Messaging,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._waitlist = waitlist
        self._offers = offers
        self._bookings = bookings
        self._settings = settings
        self._creator = creator
        self._canceller = canceller
        self._checker = checker
        self._msg = messaging
        self._now = now

    # ------------------------------------------------------------ conversa
    def join(self, tenant_id: str, nome: str | None, telefone: str | None, email: str | None,
             servico: str | None, window_start: date, window_end: date, period: str | None,
             base_thread_id: str | None) -> WaitlistEntry:
        settings = self._settings.get(tenant_id) or WaitlistSettings()
        if window_end < window_start:
            window_start, window_end = window_end, window_start
        period = period if period in PERIODS else None
        now = self._now()
        return self._waitlist.add(WaitlistEntry(
            tenant_id=tenant_id, window_start=window_start, window_end=window_end, period=period,
            expires_at=now + timedelta(days=settings.waitlist_days), cliente_nome=nome,
            cliente_telefone=normalize_whatsapp_phone(telefone) or telefone, cliente_email=email,
            servico=servico, base_thread_id=base_thread_id,
        ))

    def leave(self, tenant_id: str, email: str | None, phones) -> int:
        left = 0
        for entry in self._waitlist.list_for_client(tenant_id):
            if _same_client(email, phones, entry.cliente_email, entry.cliente_telefone):
                left += int(self._waitlist.set_status(entry.id, ENTRY_ATIVO, ENTRY_SAIU))
        return left

    def want_earlier(self, tenant_id: str, email: str | None, phones) -> BookingRecord | None:
        """Marca o próximo agendamento do cliente (a mais de 2 dias) para ser avisado se abrir vaga antes."""
        now = self._now()
        upcoming = sorted(
            (b for b in self._bookings.list_recent(tenant_id, now)
             if b.start_at - now > EARLIER_MIN_DISTANCE
             and b.status in (STATUS_AGENDADO, STATUS_CONFIRMADO) and b.belongs_to(email, phones)),
            key=lambda b: b.created_at or b.start_at, reverse=True,
        )
        if not upcoming:
            return None
        self._bookings.set_wants_earlier(upcoming[0].id)
        return upcoming[0]

    def accept_for_client(self, tenant_id: str, email: str | None, phones) -> AcceptResult:
        """Resposta "sim" à oferta no WhatsApp: aceita a oferta aberta mais recente do cliente."""
        offered = [
            (c, o) for c, o in self._offers.list_offered_to_client(tenant_id)
            if _same_client(email, phones, c.cliente_email, c.cliente_telefone)
        ]
        if not offered:
            return AcceptResult("not_found")
        open_ones = [(c, o) for c, o in offered if o.status == OFFER_ABERTA]
        if not open_ones:
            return AcceptResult("filled", offer=offered[0][1])
        return self.accept(open_ones[0][0].id)

    def accept_link(self, secret: str, token: str, apply: bool) -> AcceptResult:
        """Link do e-mail de oferta. GET (`apply=False`) só mostra a vaga (`preview`); o
        aceite acontece no POST do botão — filtros de e-mail abrem links sozinhos."""
        try:
            claims = parse_token(secret, token, self._now())
        except ExpiredLinkToken:
            return AcceptResult("too_late")
        except InvalidLinkToken:
            return AcceptResult("invalid")
        if claims.action != ACTION_ACCEPT_SLOT:
            return AcceptResult("invalid")
        cand = self._offers.get_candidate(claims.booking_id)
        if cand is None or not cand.link_nonce or cand.link_nonce != claims.nonce:
            return AcceptResult("invalid")
        offer = self._offers.get(cand.offer_id)
        if offer is None:
            return AcceptResult("invalid")
        if not apply:
            if offer.status != OFFER_ABERTA or cand.status not in (CAND_OFERTADO, CAND_EXPIROU):
                return AcceptResult("already" if cand.status == CAND_ACEITOU else "filled", offer=offer)
            if offer.slot_start - self._now() < MIN_LEAD:
                return AcceptResult("too_late", offer=offer)
            return AcceptResult("preview", offer=offer)
        if cand.status == CAND_ACEITOU:
            return AcceptResult("already", offer=offer)
        return self.accept(cand.id)

    # --------------------------------------------------------------- aceite
    def accept(self, candidate_id: int) -> AcceptResult:
        now = self._now()
        cand = self._offers.get_candidate(candidate_id)
        if cand is None:
            return AcceptResult("not_found")
        offer = self._offers.get(cand.offer_id)
        if offer is None:
            return AcceptResult("not_found")
        if offer.status != OFFER_ABERTA or cand.status not in (CAND_OFERTADO, CAND_EXPIROU):
            return AcceptResult("filled", offer=offer)
        if offer.slot_start - now < MIN_LEAD:
            return AcceptResult("too_late", offer=offer)

        old_booking = self._bookings.get(cand.booking_id) if cand.kind == KIND_ADIANTAR and cand.booking_id else None
        duration = (old_booking.end_at - old_booking.start_at) if old_booking else offer.duration
        end = offer.slot_start + duration
        if end > offer.slot_end:  # nunca sobrepõe o próximo horário
            return AcceptResult("filled", offer=offer)

        if not self._offers.fill(offer.id, cand.id):
            return AcceptResult("filled", offer=offer)

        if not self._checker.is_free(offer.tenant_id, offer.slot_start, end):
            self._offers.reopen(offer.id, cand.id)
            self._offers.close(offer.id, "ocupado no Google")
            return AcceptResult("filled", offer=offer)

        summary = old_booking.summary if old_booking and old_booking.summary else event_summary(offer.servico, cand.cliente_nome)
        base_thread = old_booking.base_thread_id if old_booking else None
        if cand.kind == KIND_FILA and cand.waitlist_entry_id:
            entry = self._waitlist.get(cand.waitlist_entry_id)
            base_thread = entry.base_thread_id if entry else None
        created = self._creator.create(
            offer.tenant_id, offer.slot_start, end, summary, cand.cliente_nome, cand.cliente_email,
            cand.cliente_telefone, base_thread,
        )
        if created is None:
            self._offers.reopen(offer.id, cand.id)
            return AcceptResult("error", offer=offer)

        self._offers.set_filled_booking(offer.id, created.id)
        self._offers.set_candidate(cand.id, status=CAND_ACEITOU)

        origem = "fila de espera"
        aviso_antigo = ""
        if old_booking is not None:
            origem = "adiantou um horário já marcado"
            if self._canceller.cancel(old_booking):
                if self._bookings.change_status(
                    old_booking.id, (STATUS_AGENDADO, STATUS_CONFIRMADO, STATUS_NAO_CONFIRMOU), STATUS_REMARCADO,
                    now, clear_link_nonce=True, rescheduled_to_event_id=created.google_event_id,
                    thread_id="waitlist",
                ):
                    self._bookings.set_rescheduled_from(created.id, old_booking.google_event_id)
            else:
                aviso_antigo = " ATENÇÃO: não foi possível cancelar o horário antigo no Google; cancele manualmente."
                logger.error(f"[D2] Falha ao cancelar o horário antigo {old_booking.google_event_id} após adiantar")
        elif cand.waitlist_entry_id:
            self._waitlist.set_status(cand.waitlist_entry_id, ENTRY_ATIVO, ENTRY_ENCAIXADO)

        self._notify_others(offer, cand.id)
        values = self._msg.values(offer.tenant_id, offer.slot_start, end, summary, cand.cliente_nome or "não informado",
                                  cand.cliente_telefone, cand.cliente_email)
        values["nome"] = cand.cliente_nome or "não informado"
        values["origem"] = origem + aviso_antigo
        self._msg.to_reception(offer.tenant_id, "waitlist_filled_reception_subject",
                               "waitlist_filled_reception_body", values)
        return AcceptResult("accepted", created, offer)

    def _notify_others(self, offer: SlotOffer, winner_id: int) -> None:
        for other in self._offers.list_candidates(offer.id):
            if other.id == winner_id or other.status not in (CAND_OFERTADO, CAND_EXPIROU):
                continue
            self._offers.set_candidate(other.id, status=CAND_PERDEU)
            try:
                values = self._msg.values(offer.tenant_id, offer.slot_start, offer.slot_end, offer.servico,
                                          other.cliente_nome)
                self._msg.to_client(offer.tenant_id, other.cliente_telefone, other.cliente_email, "waitlist_filled",
                                    values, "waitlist_filled_email_subject", "waitlist_filled")
            except Exception as exc:
                logger.error(f"[D2] Falha ao avisar vaga preenchida (candidato {other.id}): {exc}")


@dataclass
class WaitlistCycleStats:
    expired_entries: int = 0
    released_no_shows: int = 0
    offers_opened: int = 0
    offers_sent: int = 0
    offers_closed: int = 0
    retry_later: int = 0
    details: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "details"}


class RunWaitlistCycleUseCase:
    def __init__(
        self,
        waitlist: WaitlistRepository,
        offers: OfferRepository,
        bookings: BookingRepository,
        settings: WaitlistSettingsRepository,
        canceller: CalendarCanceller,
        checker: CalendarChecker,
        messaging: Messaging,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._waitlist = waitlist
        self._offers = offers
        self._bookings = bookings
        self._settings = settings
        self._canceller = canceller
        self._checker = checker
        self._msg = messaging
        self._now = now

    def execute(self) -> WaitlistCycleStats:
        stats = WaitlistCycleStats()
        now = self._now()
        stats.expired_entries = self._waitlist.expire(now)
        enabled = self._settings.list_enabled()
        if not enabled:
            return stats
        tenants = list(enabled)

        for tenant_id, settings in enabled.items():
            if settings.release_no_shows:
                self._release_no_shows(tenant_id, now, stats)

        for booking in self._bookings.list_freed(tenants, now - timedelta(days=1), now + MIN_LEAD):
            if self._offers.create_for_booking(booking) is not None:
                stats.offers_opened += 1

        for offer in self._offers.list_open(tenants):
            try:
                self._process(offer, enabled[offer.tenant_id], now, stats)
            except Exception as exc:
                logger.error(f"[D2] Falha na oferta {offer.id}: {exc}")
        return stats

    # ------------------------------------------------ nao_confirmou → vaga
    def _release_no_shows(self, tenant_id: str, now: datetime, stats: WaitlistCycleStats) -> None:
        for booking in self._bookings.list_no_shows([tenant_id], now + MIN_LEAD):
            if booking.last_request_channel in (None, REQUEST_CHANNEL_NONE):
                continue  # só libera quem de fato recebeu o pedido de confirmação
            if not self._canceller.cancel(booking):
                continue
            if not self._bookings.change_status(booking.id, (STATUS_NAO_CONFIRMOU,), STATUS_CANCELADO, now,
                                                clear_link_nonce=True, thread_id="no_show_release"):
                continue
            stats.released_no_shows += 1
            values = self._msg.values(tenant_id, booking.start_at, booking.end_at, booking.summary,
                                      booking.cliente_nome, booking.cliente_telefone, booking.cliente_email)
            phone = booking.cliente_telefone if booking.last_request_channel == REQUEST_CHANNEL_WHATSAPP else None
            # Mesmo canal por onde o pedido de confirmação chegou; e-mail se o WhatsApp falhar.
            self._msg.to_client(tenant_id, phone, booking.cliente_email, "waitlist_no_show_released", values,
                                "waitlist_no_show_released_email_subject", "waitlist_no_show_released")

    # --------------------------------------------------------------- ofertas
    def _process(self, offer: SlotOffer, settings: WaitlistSettings, now: datetime, stats: WaitlistCycleStats) -> None:
        step = next_offer_step(offer, settings, now)
        if step == STEP_CLOSE_NO_TIME:
            self._close(offer, "menos de 2 h para o horário, sem aceite", stats, notify=True)
            return
        if step == STEP_WAIT:
            return
        if is_quiet(now, self._msg.settings_for(offer.tenant_id)):
            return
        if not self._checker.is_free(offer.tenant_id, offer.slot_start, offer.slot_end):
            self._close(offer, "horário ocupado no Google antes da oferta", stats, notify=False)
            return

        candidates = self._candidates(offer, settings, now)
        if not candidates:
            self._close(offer, "sem candidatos compatíveis", stats, notify=True)
            return
        if not self._offers.start_round(offer.id, offer.round, now):
            return  # outro processo começou esta rodada
        self._offers.expire_round(offer.id)
        round_no = offer.round + 1
        for cand in candidates:
            cand.round = round_no
            saved = self._offers.add_candidate(cand)
            if saved is None:
                continue
            self._send_offer(offer, saved, settings, stats)

    def _candidates(self, offer: SlotOffer, settings: WaitlistSettings, now: datetime) -> list[OfferCandidate]:
        tz = self._msg.settings_for(offer.tenant_id).timezone
        already = {c.client_key for c in self._offers.list_candidates(offer.id)}
        source = self._bookings.get(offer.source_booking_id)
        if source is not None:
            already.add(client_key(source.cliente_telefone, source.cliente_email))
        chosen: list[OfferCandidate] = []

        def _usable(key, phone):
            p = normalize_whatsapp_phone(phone)
            return key not in already and not (p and self._msg.opt_out.is_opted_out(offer.tenant_id, p))

        for entry in self._waitlist.list_active(offer.tenant_id, now):
            key = client_key(entry.cliente_telefone, entry.cliente_email)
            if entry.accepts(offer.slot_start, offer.servico, tz, now) and _usable(key, entry.cliente_telefone):
                already.add(key)
                chosen.append(OfferCandidate(
                    offer_id=offer.id, kind=KIND_FILA, client_key=key, round=0, waitlist_entry_id=entry.id,
                    cliente_nome=entry.cliente_nome, cliente_telefone=entry.cliente_telefone,
                    cliente_email=entry.cliente_email,
                ))
        for booking in self._bookings.list_wants_earlier(offer.tenant_id, offer.slot_start):
            key = client_key(booking.cliente_telefone, booking.cliente_email)
            ignore = (booking.cliente_nome or "").split() + ((source.cliente_nome or "").split() if source else [])
            if (
                booking.end_at - booking.start_at <= offer.duration
                and service_matches(booking.summary, offer.servico, ignore=ignore)
                and _usable(key, booking.cliente_telefone)
            ):
                already.add(key)
                chosen.append(OfferCandidate(
                    offer_id=offer.id, kind=KIND_ADIANTAR, client_key=key, round=0, booking_id=booking.id,
                    cliente_nome=booking.cliente_nome, cliente_telefone=booking.cliente_telefone,
                    cliente_email=booking.cliente_email,
                ))
        return chosen[: settings.round_size]

    def _send_offer(self, offer: SlotOffer, cand: OfferCandidate, settings: WaitlistSettings,
                    stats: WaitlistCycleStats) -> None:
        values = self._msg.values(offer.tenant_id, offer.slot_start, offer.slot_end, offer.servico, cand.cliente_nome)
        values["minutos"] = settings.offer_minutes
        nonce = None
        if cand.cliente_email and self._msg.link_secret:
            nonce = secrets.token_urlsafe(16)
            values["link_aceitar"] = self._msg.accept_link(cand.id, nonce, offer.slot_start - MIN_LEAD)
        key = "waitlist_offer_earlier_whatsapp" if cand.kind == KIND_ADIANTAR else "waitlist_offer_whatsapp"
        channel, transient = self._msg.to_client(
            offer.tenant_id, cand.cliente_telefone, cand.cliente_email if nonce else None, key, values,
            "waitlist_offer_email_subject", "waitlist_offer_email_body",
        )
        self._offers.set_candidate(cand.id, channel=channel, link_nonce=nonce if channel == REQUEST_CHANNEL_EMAIL else None,
                                   sent_at=self._now())
        if channel != REQUEST_CHANNEL_NONE:
            stats.offers_sent += 1
        else:
            stats.details.append(f"oferta {offer.id}: candidato {cand.id} sem canal{' (transitório)' if transient else ''}")

    def _close(self, offer: SlotOffer, reason: str, stats: WaitlistCycleStats, notify: bool) -> None:
        if not self._offers.close(offer.id, reason):
            return
        stats.offers_closed += 1
        for cand in self._offers.list_candidates(offer.id):
            if cand.status == CAND_OFERTADO:
                self._offers.set_candidate(cand.id, status=CAND_EXPIROU)
        if notify:
            values = self._msg.values(offer.tenant_id, offer.slot_start, offer.slot_end, offer.servico, None)
            values["motivo"] = reason
            self._msg.to_reception(offer.tenant_id, "waitlist_unfilled_reception_subject",
                                   "waitlist_unfilled_reception_body", values)
