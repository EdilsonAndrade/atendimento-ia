"""Registro local dos agendamentos e respostas ao pedido de presença (D1) — Application layer.

- `on_created` / `on_cancelled`: chamados pelas tools do Google Calendar. Nunca lançam:
  uma falha aqui não pode desfazer um agendamento que já foi feito no Google.
- Remarcação: cancelar um agendamento e criar outro para o MESMO cliente (e-mail ou
  telefone) em até `RESCHEDULE_WINDOW`, em qualquer ordem, marca o antigo como
  `remarcado` e liga os dois (`rescheduled_to_event_id` / `rescheduled_from_event_id`),
  mas só quando há sinal de remarcação, não de dois agendamentos independentes:
  * o antigo recebeu pedido de confirmação e o novo veio depois desse pedido; ou
  * o cancelamento e a criação aconteceram na mesma conversa.
- `confirm_for_client`: tool `confirmar_presenca` (resposta pelo WhatsApp).
- `apply_link`: links do e-mail (confirmar / remarcar / cancelar).
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from modules.presence_confirmation.application.ports import (
    BookingRepository,
    CalendarCanceller,
    PresenceSettingsRepository,
)
from modules.presence_confirmation.domain.booking import (
    STATUS_AGENDADO,
    STATUS_CANCELADO,
    STATUS_CANCELAMENTO_SOLICITADO,
    STATUS_CONFIRMADO,
    STATUS_NAO_CONFIRMOU,
    STATUS_REMARCACAO_SOLICITADA,
    STATUS_REMARCADO,
    BookingRecord,
    PresenceSettings,
)
from modules.presence_confirmation.domain.link_token import (
    ACTION_ACCEPT_SLOT,
    ACTION_CANCEL,
    ACTION_CONFIRM,
    ACTION_RESCHEDULE,
    ExpiredLinkToken,
    InvalidLinkToken,
    parse_token,
)

logger = logging.getLogger(__name__)

RESCHEDULE_WINDOW = timedelta(hours=2)
_ACTIVE = (
    STATUS_AGENDADO, STATUS_CONFIRMADO, STATUS_NAO_CONFIRMOU,
    STATUS_CANCELAMENTO_SOLICITADO, STATUS_REMARCACAO_SOLICITADA,  # EDI-141: botões
)
# Aguardando resposta: aceitam a confirmação (tool, link ou botão).
_AWAITING = (STATUS_AGENDADO, STATUS_NAO_CONFIRMOU, STATUS_CANCELAMENTO_SOLICITADO, STATUS_REMARCACAO_SOLICITADA)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class LinkOutcome:
    result: str  # confirmed | cancelled | reschedule | already | expired | invalid | cancel_failed
    booking: BookingRecord | None = None
    redirect_url: str | None = None


class BookingLifecycleUseCase:
    def __init__(
        self,
        bookings: BookingRepository,
        settings: PresenceSettingsRepository | None = None,
        canceller: CalendarCanceller | None = None,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._bookings = bookings
        self._settings = settings
        self._canceller = canceller
        self._now = now

    # ------------------------------------------------------------------ registro
    def on_created(self, record: BookingRecord) -> BookingRecord | None:
        try:
            saved = self._bookings.save(record)
            if saved is None:
                return None
            now = self._now()
            for old in self._same_client(saved, now):
                if (
                    old.status == STATUS_CANCELADO
                    and old.status_changed_at is not None
                    and old.status_changed_at >= now - RESCHEDULE_WINDOW
                    and not old.rescheduled_to_event_id
                    and (
                        old.last_request_at is not None
                        or (saved.active_thread_id and old.status_thread_id == saved.active_thread_id)
                    )
                ):
                    if self._bookings.change_status(
                        old.id, (STATUS_CANCELADO,), STATUS_REMARCADO, now,
                        rescheduled_to_event_id=saved.google_event_id,
                    ):
                        self._bookings.set_rescheduled_from(saved.id, old.google_event_id)
                        saved.rescheduled_from_event_id = old.google_event_id
                    break
            return saved
        except Exception as exc:
            logger.error(f"[D1] Falha ao registrar agendamento {record.google_event_id} (tenant {record.tenant_id}): {exc}")
            return None

    def on_cancelled(self, tenant_id: str, google_event_id: str, thread_id: str | None = None) -> str | None:
        """Devolve o status final (cancelado | remarcado) ou None se não há registro local.
        `thread_id` = conversa em que o cancelamento aconteceu."""
        try:
            booking = self._bookings.get_by_event(tenant_id, google_event_id)
            if booking is None:
                return None
            now = self._now()
            for new in self._same_client(booking, now):
                if (
                    new.status in _ACTIVE
                    and new.created_at is not None
                    and new.created_at >= now - RESCHEDULE_WINDOW
                    and not new.rescheduled_from_event_id
                    and (booking.created_at is None or new.created_at > booking.created_at)
                    and (
                        (booking.last_request_at is not None and new.created_at >= booking.last_request_at)
                        or (thread_id and new.active_thread_id == thread_id)
                    )
                ):
                    if self._bookings.change_status(
                        booking.id, _ACTIVE, STATUS_REMARCADO, now,
                        clear_link_nonce=True, rescheduled_to_event_id=new.google_event_id,
                        thread_id=thread_id,
                    ):
                        self._bookings.set_rescheduled_from(new.id, booking.google_event_id)
                        return STATUS_REMARCADO
            if self._bookings.change_status(
                booking.id, _ACTIVE, STATUS_CANCELADO, now, clear_link_nonce=True, thread_id=thread_id
            ):
                return STATUS_CANCELADO
            return booking.status
        except Exception as exc:
            logger.error(f"[D1] Falha ao atualizar cancelamento {google_event_id} (tenant {tenant_id}): {exc}")
            return None

    def _same_client(self, booking: BookingRecord, now: datetime) -> list[BookingRecord]:
        phones = [booking.cliente_telefone] if booking.cliente_telefone else []
        candidates = self._bookings.list_recent(booking.tenant_id, now - RESCHEDULE_WINDOW)
        same = [
            b for b in candidates
            if b.id != booking.id
            and (
                b.belongs_to(booking.cliente_email, phones)
                or (booking.active_thread_id and b.active_thread_id == booking.active_thread_id)
            )
        ]
        return sorted(same, key=lambda b: b.status_changed_at or b.created_at or now, reverse=True)

    # ------------------------------------------------------------- respostas
    def confirm_for_client(self, tenant_id: str, email: str | None, phones) -> BookingRecord | None:
        """Confirma o próximo agendamento do cliente que está aguardando confirmação
        (o que recebeu pedido primeiro; senão o mais próximo)."""
        now = self._now()
        upcoming = [
            b for b in self._bookings.list_recent(tenant_id, now)
            if b.start_at > now and b.status in _AWAITING
            and b.belongs_to(email, phones)
        ]
        if not upcoming:
            return None
        upcoming.sort(key=lambda b: (b.last_request_at is None, b.start_at))
        target = upcoming[0]
        if self._bookings.change_status(
            target.id, _AWAITING, STATUS_CONFIRMADO, now, clear_link_nonce=True
        ):
            target.status = STATUS_CONFIRMADO
            return target
        return None

    def apply_link(self, secret: str, token: str, apply: bool = True) -> LinkOutcome:
        """`apply=False` (GET do link) só valida e devolve `preview_confirm`/`preview_cancel`:
        filtros de e-mail (Safe Links, antivírus) abrem os links sozinhos, então nada muda
        de estado no GET. A ação acontece no POST do botão da página (`apply=True`)."""
        now = self._now()
        try:
            claims = parse_token(secret, token, now)
        except ExpiredLinkToken:
            return LinkOutcome("expired")
        except InvalidLinkToken:
            return LinkOutcome("invalid")
        if claims.action == ACTION_ACCEPT_SLOT:
            return LinkOutcome("invalid")  # link de vaga (D2) não vale aqui: o id é de candidato

        booking = self._bookings.get(claims.booking_id)
        if booking is None:
            return LinkOutcome("invalid")
        if not booking.link_nonce or booking.link_nonce != claims.nonce:
            # Nonce apagado = link já usado (ou agendamento já mudou de status).
            return LinkOutcome("already", booking)
        if booking.start_at <= now:
            return LinkOutcome("expired", booking)

        if claims.action == ACTION_RESCHEDULE:
            return LinkOutcome("reschedule", booking, redirect_url=self._site_url(booking.tenant_id))

        if not apply:
            if claims.action == ACTION_CANCEL and booking.status not in _ACTIVE:
                return LinkOutcome("already", booking)
            return LinkOutcome(f"preview_{'confirm' if claims.action == ACTION_CONFIRM else 'cancel'}", booking)

        if claims.action == ACTION_CONFIRM:
            ok = self._bookings.change_status(
                booking.id, _AWAITING, STATUS_CONFIRMADO, now,
                clear_link_nonce=True, expected_link_nonce=claims.nonce,
            )
            return LinkOutcome("confirmed" if ok else "already", booking)

        if claims.action == ACTION_CANCEL:
            if booking.status not in _ACTIVE:
                return LinkOutcome("already", booking)
            if self._canceller is None or not self._canceller.cancel(booking):
                current = self._bookings.get(booking.id)
                if current is not None and current.status not in _ACTIVE:
                    return LinkOutcome("already", booking)  # outro clique cancelou antes
                return LinkOutcome("cancel_failed", booking)
            ok = self._bookings.change_status(
                booking.id, _ACTIVE, STATUS_CANCELADO, now,
                clear_link_nonce=True, expected_link_nonce=claims.nonce,
            )
            return LinkOutcome("cancelled" if ok else "already", booking)

        return LinkOutcome("invalid")

    def _site_url(self, tenant_id: str) -> str | None:
        if self._settings is None:
            return None
        settings = self._settings.get(tenant_id) or PresenceSettings()
        return settings.site_chat_url
