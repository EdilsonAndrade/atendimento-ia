"""Cliques nos botões do pedido de confirmação (EDI-141) — Application layer.

Registrado no `button_reply_router` (EDI-140). Payload `presence:<id>:<ação>`:
- confirm      → `confirmado` + resposta curta;
- cancel       → `cancelamento_solicitado` + pergunta com "Sim, cancelar" / "Não, manter";
- cancel_yes   → cancela no Google (+ .ics), `cancelado`; a fila de espera (D2) pega a vaga;
- cancel_no    → `confirmado`;
- reschedule   → `remarcacao_solicitada` e devolve False: a IA conduz a remarcação;
- other        → False (a IA responde ao texto do botão).
Clique de outro telefone, de outro tenant ou fora de status válido não muda nada.
"""
import logging
from datetime import datetime, timezone
from typing import Callable

from modules.presence_confirmation.application.ports import (
    BookingRepository,
    CalendarCanceller,
    PresenceSettingsRepository,
    TenantDirectory,
    TextProvider,
    WhatsAppPresenceSender,
)
from modules.presence_confirmation.application.texts import booking_values, render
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
    normalize_whatsapp_phone,
    same_phone,
)
from modules.presence_confirmation.domain.buttons import (
    BUTTON_CANCEL,
    BUTTON_CANCEL_NO,
    BUTTON_CANCEL_YES,
    BUTTON_CONFIRM,
    BUTTON_RESCHEDULE,
    build_payload,
    parse_payload,
)

logger = logging.getLogger(__name__)

THREAD_BUTTON = "presence_button"
_OPEN = (STATUS_AGENDADO, STATUS_NAO_CONFIRMOU)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PresenceButtonHandler:
    def __init__(
        self,
        bookings: BookingRepository,
        settings: PresenceSettingsRepository,
        sender: WhatsAppPresenceSender,
        texts: TextProvider,
        tenants: TenantDirectory,
        canceller: CalendarCanceller | None,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._bookings = bookings
        self._settings = settings
        self._sender = sender
        self._texts = texts
        self._tenants = tenants
        self._canceller = canceller
        self._now = now

    def handle(self, tenant_id: str, reply) -> bool:
        parsed = parse_payload(reply.payload)
        if parsed is None:
            return False
        booking = self._bookings.get(parsed.booking_id)
        if booking is None or booking.tenant_id != tenant_id or not same_phone(booking.cliente_telefone, reply.sender_phone):
            logger.warning(f"[EDI-141] Clique ignorado: agendamento {parsed.booking_id} não é do contato/tenant")
            self._reply(tenant_id, reply.sender_phone, "presence_button_already", None)
            return True

        now = self._now()
        if booking.released_for_no_response:
            self._reply(tenant_id, reply.sender_phone, "presence_button_released", booking)
            return True
        if booking.start_at <= now:
            # Cancelado/remarcado: o horário antigo não vale mais, "já passou" confundiria.
            changed = booking.status in (STATUS_CANCELADO, STATUS_REMARCADO)
            self._reply(tenant_id, reply.sender_phone,
                        "presence_button_already" if changed else "presence_button_past", booking)
            return True

        action = parsed.action
        if action == BUTTON_CONFIRM:
            return self._move(booking, reply.sender_phone, (*_OPEN, STATUS_REMARCACAO_SOLICITADA),
                              STATUS_CONFIRMADO, "presence_button_confirmed", now, accept_same=True)
        if action == BUTTON_CANCEL:
            return self._ask_cancel(booking, reply.sender_phone, now)
        if action == BUTTON_CANCEL_NO:
            return self._move(booking, reply.sender_phone, (STATUS_CANCELAMENTO_SOLICITADO,),
                              STATUS_CONFIRMADO, "presence_button_kept", now, accept_same=True)
        if action == BUTTON_CANCEL_YES:
            return self._cancel(booking, reply.sender_phone, now)
        if action == BUTTON_RESCHEDULE:
            self._bookings.change_status(
                booking.id, (*_OPEN, STATUS_CONFIRMADO, STATUS_CANCELAMENTO_SOLICITADO),
                STATUS_REMARCACAO_SOLICITADA, now, thread_id=THREAD_BUTTON,
            )
            return False  # a IA conduz a remarcação na conversa
        return False

    # ----------------------------------------------------------------- ações
    def _move(self, booking: BookingRecord, phone: str, from_statuses: tuple[str, ...], to_status: str,
              text_key: str, now: datetime, accept_same: bool = False) -> bool:
        ok = self._bookings.change_status(
            booking.id, from_statuses, to_status, now, clear_link_nonce=True, thread_id=THREAD_BUTTON
        )
        if ok or (accept_same and booking.status == to_status):
            self._reply(booking.tenant_id, phone, text_key, booking)
        else:
            self._reply(booking.tenant_id, phone, "presence_button_already", booking)
        return True

    def _ask_cancel(self, booking: BookingRecord, phone: str, now: datetime) -> bool:
        ok = self._bookings.change_status(
            booking.id, (*_OPEN, STATUS_CONFIRMADO, STATUS_REMARCACAO_SOLICITADA),
            STATUS_CANCELAMENTO_SOLICITADO, now, thread_id=THREAD_BUTTON,
        )
        if not ok and booking.status != STATUS_CANCELAMENTO_SOLICITADO:
            self._reply(booking.tenant_id, phone, "presence_button_already", booking)
            return True
        buttons = [
            (build_payload(booking.id, BUTTON_CANCEL_YES), self._texts.get("presence_cancel_yes_button")),
            (build_payload(booking.id, BUTTON_CANCEL_NO), self._texts.get("presence_cancel_no_button")),
        ]
        self._reply(booking.tenant_id, phone, "presence_cancel_question", booking, buttons)
        return True

    def _cancel(self, booking: BookingRecord, phone: str, now: datetime) -> bool:
        if booking.status != STATUS_CANCELAMENTO_SOLICITADO:
            self._reply(booking.tenant_id, phone, "presence_button_already", booking)
            return True
        if self._canceller is None or not self._canceller.cancel(booking):
            self._reply(booking.tenant_id, phone, "presence_cancel_failed", booking)
            return True
        self._bookings.change_status(
            booking.id, (STATUS_CANCELAMENTO_SOLICITADO,), STATUS_CANCELADO, now,
            clear_link_nonce=True, thread_id=THREAD_BUTTON,
        )
        self._reply(booking.tenant_id, phone, "presence_button_cancelled", booking)
        return True

    # ------------------------------------------------------------- resposta
    def _reply(self, tenant_id: str, phone: str, text_key: str, booking: BookingRecord | None,
               buttons: list[tuple[str, str]] | None = None) -> None:
        try:
            values: dict = {}
            if booking is not None:
                settings = self._settings.get(tenant_id) or PresenceSettings()
                values = booking_values(booking, settings, self._tenants.business_name(tenant_id))
            text = render(self._texts.get(text_key), **values)
            to = normalize_whatsapp_phone(phone) or phone
            if not self._sender.reply(tenant_id, to, text, buttons):
                logger.warning(f"[EDI-141] Resposta ao clique não enviada (tenant {tenant_id}, {text_key})")
        except Exception as exc:
            logger.error(f"[EDI-141] Falha ao responder o clique (tenant {tenant_id}, {text_key}): {exc}")
