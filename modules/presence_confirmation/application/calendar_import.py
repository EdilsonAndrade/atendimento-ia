"""Importa eventos do Google Calendar criados fora da IA (EDI-141) — Application layer.

A cada ciclo, para um tenant com a confirmação ligada:
- lê os eventos de agora até a maior antecedência dos lembretes + 1 dia;
- evento com telefone e sem registro → `booking_records` com `source = google_calendar`;
- evento importado que mudou (horário, título) → atualiza; horário novo zera os lembretes;
- evento importado que não veio na leitura → confere no Google: apagado → `cancelado`
  (a fila de espera pega a vaga); movido → atualiza o horário; erro → não mexe.
Eventos criados pela IA já existem em `booking_records` (mesmo `google_event_id`) e não
são tocados. Se a leitura da agenda falhar, nada é apagado.
"""
import logging
from datetime import datetime, timedelta

from modules.presence_confirmation.application.ports import EVENT_GONE, BookingRepository, CalendarEventSource
from modules.presence_confirmation.domain.booking import (
    CHANNEL_GOOGLE_CALENDAR,
    SOURCE_GOOGLE_CALENDAR,
    STATUS_AGENDADO,
    STATUS_CANCELADO,
    STATUS_CONFIRMADO,
    STATUS_NAO_CONFIRMOU,
    STATUSES_AWAITING_ACTION,
    BookingRecord,
    PresenceSettings,
)
from modules.presence_confirmation.domain.calendar_import import extract_contact

logger = logging.getLogger(__name__)

EXTRA_WINDOW = timedelta(days=1)
_ACTIVE = (STATUS_AGENDADO, STATUS_CONFIRMADO, STATUS_NAO_CONFIRMOU, *STATUSES_AWAITING_ACTION)
THREAD_SYNC = "google_sync"


class ImportCalendarBookingsUseCase:
    def __init__(self, bookings: BookingRepository, events: CalendarEventSource):
        self._bookings = bookings
        self._events = events

    def execute(self, tenant_id: str, settings: PresenceSettings, now: datetime) -> int:
        offsets = [r.offset_minutes for r in settings.reminders] or [24 * 60]
        end = now + timedelta(minutes=max(offsets)) + EXTRA_WINDOW
        events = self._events.list_events(tenant_id, now, end)
        if events is None:
            return 0  # tenant sem agenda

        imported = 0
        seen: set[str] = set()
        for event in events:
            seen.add(event.event_id)
            contact = extract_contact(event)
            existing = self._bookings.get_by_event(tenant_id, event.event_id)
            if existing is not None:
                if existing.source == SOURCE_GOOGLE_CALENDAR and contact is not None and self._changed(existing, event, contact):
                    self._bookings.update_schedule(
                        existing.id, event.start_at, event.end_at, event.summary, contact.name,
                        contact.phone, contact.email, event.professional,
                    )
                continue
            if contact is None:
                continue
            saved = self._bookings.save(BookingRecord(
                tenant_id=tenant_id,
                google_event_id=event.event_id,
                start_at=event.start_at,
                end_at=event.end_at,
                channel=CHANNEL_GOOGLE_CALENDAR,
                summary=event.summary or None,
                cliente_nome=contact.name,
                cliente_telefone=contact.phone,
                cliente_email=contact.email,
                base_thread_id=f"{tenant_id}:{contact.phone}",
                source=SOURCE_GOOGLE_CALENDAR,
                professional=event.professional,
                created_at=event.created_at,
            ))
            if saved is not None:
                imported += 1

        for booking in self._bookings.list_by_source(tenant_id, SOURCE_GOOGLE_CALENDAR, now, end):
            if booking.google_event_id in seen or booking.status not in _ACTIVE:
                continue
            try:
                current = self._events.fetch_event(tenant_id, booking.google_event_id)
            except Exception as exc:  # sem certeza: não cancela
                logger.warning(f"[EDI-141] Não deu para conferir o evento {booking.google_event_id}: {exc}")
                continue
            if current == EVENT_GONE:
                if self._bookings.change_status(booking.id, _ACTIVE, STATUS_CANCELADO, now,
                                                clear_link_nonce=True, thread_id=THREAD_SYNC):
                    logger.info(f"[EDI-141] Evento {booking.google_event_id} apagado na agenda: "
                                f"agendamento {booking.id} cancelado")
                continue
            contact = extract_contact(current) if current is not None else None
            if current is not None and contact is not None and self._changed(booking, current, contact):
                self._bookings.update_schedule(
                    booking.id, current.start_at, current.end_at, current.summary, contact.name,
                    contact.phone, contact.email, current.professional,
                )
        return imported

    @staticmethod
    def _changed(existing: BookingRecord, event, contact) -> bool:
        return (
            existing.start_at != event.start_at
            or existing.end_at != event.end_at
            or (existing.summary or None) != (event.summary or None)
            or existing.cliente_telefone != contact.phone
            or (existing.cliente_nome or None) != contact.name
        )
