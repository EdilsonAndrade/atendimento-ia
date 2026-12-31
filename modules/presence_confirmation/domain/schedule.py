"""Quando enviar cada lembrete, o segundo aviso e quando desistir (D1 / EDI-141) — Domain layer.

Regras:
- Lembretes em ordem de antecedência (maior primeiro). O lembrete `i` vence em
  `start - offset_i`, empurrado para o fim do horário de silêncio no fuso do tenant.
- Um lembrete só vale para agendamentos criados antes do seu horário de envio
  (agendamento de 30h atrás não recebe o lembrete de 48h).
- Se mais de um lembrete pendente já venceu (robô parado, por exemplo), sai só o mais
  recente; os anteriores são pulados.
- Segundo aviso (`no_response_followup_minutes`): uma vez só, contado do último envio,
  desde que nenhum lembrete pendente vença antes dele.
- A partir do prazo (`no_response_deadline_minutes` antes do horário), quem recebeu
  algum pedido e não respondeu vira `nao_confirmou`. Nenhum envio sai depois do prazo.
- Quem clicou em Cancelar/Remarcar antes do prazo e não terminou a ação também vira
  `nao_confirmou` no prazo (clique depois do prazo não expira).
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from modules.presence_confirmation.domain.booking import (
    REQUEST_CHANNEL_NONE,
    STATUS_AGENDADO,
    STATUSES_AWAITING_ACTION,
    BookingRecord,
    PresenceSettings,
)

ACTION_REMINDER = "reminder"
ACTION_FOLLOWUP = "followup"
ACTION_EXPIRE = "expire"


@dataclass(frozen=True)
class NextAction:
    kind: str
    reminder_index: int | None = None  # índice em `settings.sorted_reminders()`

    def __eq__(self, other):  # permite comparar com a string do tipo (testes, logs)
        if isinstance(other, str):
            return self.kind == other
        return isinstance(other, NextAction) and (self.kind, self.reminder_index) == (other.kind, other.reminder_index)

    def __hash__(self):
        return hash((self.kind, self.reminder_index))


def _minute_of_day(moment: datetime) -> int:
    return moment.hour * 60 + moment.minute


def is_quiet(moment: datetime, settings: PresenceSettings) -> bool:
    local = moment.astimezone(ZoneInfo(settings.timezone))
    start = settings.quiet_start_hour * 60 + settings.quiet_start_minute
    end = settings.quiet_end_hour * 60 + settings.quiet_end_minute
    current = _minute_of_day(local)
    if start == end:
        return False
    if start > end:  # atravessa a meia-noite (ex.: 21h → 8h)
        return current >= start or current < end
    return start <= current < end


def outside_quiet(moment: datetime, settings: PresenceSettings) -> datetime:
    """Primeiro instante >= `moment` fora do silêncio (fim do silêncio no fuso do tenant)."""
    if not is_quiet(moment, settings):
        return moment
    tz = ZoneInfo(settings.timezone)
    local = moment.astimezone(tz)
    end_today = local.replace(
        hour=settings.quiet_end_hour, minute=settings.quiet_end_minute, second=0, microsecond=0
    )
    if end_today <= local:
        end_today = end_today + timedelta(days=1)
    return end_today.astimezone(moment.tzinfo)


def deadline(booking: BookingRecord, settings: PresenceSettings) -> datetime:
    return booking.start_at - timedelta(minutes=settings.no_response_deadline_minutes)


def reminder_due(booking: BookingRecord, settings: PresenceSettings, index: int) -> datetime:
    offset = settings.sorted_reminders()[index].offset_minutes
    return outside_quiet(booking.start_at - timedelta(minutes=offset), settings)


def is_reminder_eligible(booking: BookingRecord, settings: PresenceSettings, index: int) -> bool:
    """Criado com pelo menos a antecedência do lembrete."""
    if booking.created_at is None:
        return True
    offset = settings.sorted_reminders()[index].offset_minutes
    return booking.created_at <= booking.start_at - timedelta(minutes=offset)


def pending_reminders(booking: BookingRecord, settings: PresenceSettings) -> list[int]:
    total = len(settings.reminders)
    return [i for i in range(booking.reminders_sent, total) if is_reminder_eligible(booking, settings, i)]


def next_action(booking: BookingRecord, settings: PresenceSettings, now: datetime) -> NextAction | None:
    if not settings.enabled or booking.start_at <= now:
        return None
    if booking.status in STATUSES_AWAITING_ACTION:
        # Clicou em Cancelar/Remarcar ANTES do prazo e não terminou: no prazo conta como
        # "não confirmou". Clique depois do prazo fica com a pessoa/IA (não expira na hora).
        limit = deadline(booking, settings)
        clicked_before = booking.status_changed_at is None or booking.status_changed_at < limit
        return NextAction(ACTION_EXPIRE) if now >= limit and clicked_before else None
    if booking.status != STATUS_AGENDADO:
        return None

    sent = booking.confirmation_requests_sent
    if now >= deadline(booking, settings):
        # Só marca "não confirmou" quem de fato recebeu algum pedido.
        if sent >= 1 and booking.last_request_channel != REQUEST_CHANNEL_NONE:
            return NextAction(ACTION_EXPIRE)
        return None

    if booking.last_request_channel == REQUEST_CHANNEL_NONE and sent >= 1:
        return None  # sem canal nenhum: não tenta de novo
    if is_quiet(now, settings):
        return None

    pending = pending_reminders(booking, settings)
    due_now = [i for i in pending if now >= reminder_due(booking, settings, i)]
    if due_now:
        return NextAction(ACTION_REMINDER, due_now[-1])

    followup = settings.no_response_followup_minutes
    if followup and not booking.followup_sent and sent >= 1 and booking.last_request_at is not None:
        followup_at = outside_quiet(booking.last_request_at + timedelta(minutes=followup), settings)
        next_reminder_at = reminder_due(booking, settings, pending[0]) if pending else None
        if next_reminder_at is not None and next_reminder_at <= followup_at:
            return None  # o próximo lembrete chega antes: ele faz o papel do segundo aviso
        if now >= followup_at:
            return NextAction(ACTION_FOLLOWUP)
    return None
