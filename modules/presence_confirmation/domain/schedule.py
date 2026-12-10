"""Quando pedir confirmação, quando tentar de novo e quando desistir (D1) — Domain layer.

Regras (spec D1):
- 1º pedido em `start - lead_hours`; nunca entre `quiet_start_hour` e `quiet_end_hour`
  no fuso do tenant (fica para o fim do silêncio).
- Agendamento criado com menos antecedência que `lead_hours` não recebe pedido.
- 2º pedido `retry_hours` depois do 1º, também fora do silêncio.
- Até `deadline_hours` antes do horário sem resposta → `nao_confirmou`.
- Nenhum pedido sai depois do prazo.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from modules.presence_confirmation.domain.booking import (
    MAX_REQUESTS,
    REQUEST_CHANNEL_NONE,
    STATUS_AGENDADO,
    BookingRecord,
    PresenceSettings,
)

ACTION_FIRST_REQUEST = "first_request"
ACTION_SECOND_REQUEST = "second_request"
ACTION_EXPIRE = "expire"


def is_quiet(moment: datetime, settings: PresenceSettings) -> bool:
    local = moment.astimezone(ZoneInfo(settings.timezone))
    start, end = settings.quiet_start_hour, settings.quiet_end_hour
    if start == end:
        return False
    if start > end:  # atravessa a meia-noite (ex.: 21h → 8h)
        return local.hour >= start or local.hour < end
    return start <= local.hour < end


def outside_quiet(moment: datetime, settings: PresenceSettings) -> datetime:
    """Primeiro instante >= `moment` fora do silêncio (fim do silêncio no fuso do tenant)."""
    if not is_quiet(moment, settings):
        return moment
    tz = ZoneInfo(settings.timezone)
    local = moment.astimezone(tz)
    end_today = local.replace(hour=settings.quiet_end_hour, minute=0, second=0, microsecond=0)
    if end_today <= local:
        end_today = end_today + timedelta(days=1)
    return end_today.astimezone(moment.tzinfo)


def deadline(booking: BookingRecord, settings: PresenceSettings) -> datetime:
    return booking.start_at - timedelta(hours=settings.deadline_hours)


def first_request_due(booking: BookingRecord, settings: PresenceSettings) -> datetime:
    return outside_quiet(booking.start_at - timedelta(hours=settings.lead_hours), settings)


def is_eligible(booking: BookingRecord, settings: PresenceSettings) -> bool:
    """Criado com pelo menos `lead_hours` de antecedência."""
    if booking.created_at is None:
        return True
    return booking.created_at <= booking.start_at - timedelta(hours=settings.lead_hours)


def next_action(booking: BookingRecord, settings: PresenceSettings, now: datetime) -> str | None:
    if not settings.enabled or booking.status != STATUS_AGENDADO:
        return None
    if booking.start_at <= now:
        return None

    limit = deadline(booking, settings)
    sent = booking.confirmation_requests_sent

    if now >= limit:
        # Só marca "não confirmou" quem de fato recebeu o pedido.
        if sent >= 1 and booking.last_request_channel != REQUEST_CHANNEL_NONE:
            return ACTION_EXPIRE
        return None

    if is_quiet(now, settings):
        return None

    if sent == 0:
        if not is_eligible(booking, settings):
            return None
        if now >= first_request_due(booking, settings):
            return ACTION_FIRST_REQUEST
        return None

    if sent < MAX_REQUESTS and booking.last_request_at is not None:
        if booking.last_request_channel == REQUEST_CHANNEL_NONE:
            return None
        due = outside_quiet(booking.last_request_at + timedelta(hours=settings.retry_hours), settings)
        if now >= due:
            return ACTION_SECOND_REQUEST
    return None
