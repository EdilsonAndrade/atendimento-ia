"""Ciclo do lembrete de retorno (D4) — Application layer.

Para cada serviço com intervalo de retorno de cada tenant ligado, busca os atendimentos
(`agendado`/`confirmado`) que já passaram e cujo retorno cai hoje (às 10 h, com folga de
`GRACE_DAYS`). Não manda se o cliente já tem outro horário marcado, já voltou para o mesmo
serviço, está na fila de espera ou pediu opt-out. Um lembrete por atendimento de origem
(claim por INSERT ... ON CONFLICT), uma tentativa só.
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from modules.presence_confirmation.domain.booking import (
    REQUEST_CHANNEL_NONE,
    STATUS_AGENDADO,
    STATUS_CONFIRMADO,
    STATUS_NAO_CONFIRMOU,
    BookingRecord,
    normalize_whatsapp_phone,
)
from modules.presence_confirmation.domain.schedule import is_quiet
from modules.return_reminder.application.ports import (
    ReturnReminderRepository,
    ReturnSettingsRepository,
    WaitlistLookup,
)
from modules.return_reminder.domain.models import (
    GRACE_DAYS,
    REMINDER_NOT_SENT,
    REMINDER_SENT,
    REMINDER_SKIPPED,
    ReturnService,
    ReturnSettings,
    due_date,
    is_due,
    match_service,
)
from modules.waitlist.application.waitlist_service import Messaging

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class ReturnCycleStats:
    sent: int = 0
    skipped: int = 0
    not_sent: int = 0
    retry_later: int = 0
    details: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "details"}


class RunReturnCycleUseCase:
    def __init__(
        self,
        settings: ReturnSettingsRepository,
        reminders: ReturnReminderRepository,
        waitlist: WaitlistLookup,
        messaging: Messaging,
        now: Callable[[], datetime] = _utcnow,
    ):
        self._settings = settings
        self._reminders = reminders
        self._waitlist = waitlist
        self._msg = messaging
        self._now = now

    def execute(self) -> ReturnCycleStats:
        stats = ReturnCycleStats()
        for tenant_id, settings in self._settings.list_enabled().items():
            try:
                self._tenant(tenant_id, settings, stats)
            except Exception as exc:
                logger.error(f"[D4] Falha no lembrete de retorno (tenant {tenant_id}): {exc}")
        return stats

    def _tenant(self, tenant_id: str, settings: ReturnSettings, stats: ReturnCycleStats) -> None:
        if not settings.services:
            return
        presence = self._msg.settings_for(tenant_id)
        now = self._now()
        if is_quiet(now, presence):
            return
        tz = presence.timezone
        seen: set[int] = set()
        for service in settings.services:
            # Atendimentos cujo retorno cai entre hoje-GRACE e hoje (uma folga de 1 dia nas
            # pontas por causa do fuso; `is_due` decide no detalhe).
            start_from = now - timedelta(days=service.interval_days + GRACE_DAYS + 1)
            start_to = now - timedelta(days=service.interval_days) + timedelta(days=1)
            for booking in self._reminders.list_past_bookings(tenant_id, start_from, start_to):
                if booking.id in seen or booking.start_at >= now:
                    continue
                matched = match_service(booking.summary, booking.cliente_nome, settings.services)
                if matched is None or matched.servico != service.servico:
                    continue
                if not is_due(booking.start_at, matched.interval_days, tz, now):
                    continue
                seen.add(booking.id)
                self._remind(tenant_id, booking, matched, settings, tz, now, stats)

    def _remind(self, tenant_id: str, booking: BookingRecord, service: ReturnService, settings: ReturnSettings,
                tz: str, now: datetime, stats: ReturnCycleStats) -> None:
        skip = self._skip_reason(tenant_id, booking, service, settings, now)
        reminder_id = self._reminders.claim(tenant_id, booking.id, service.servico,
                                            due_date(booking.start_at, service.interval_days, tz))
        if reminder_id is None:
            return  # outro processo (ou um ciclo anterior) já cuidou deste atendimento
        if skip:
            self._reminders.finish(reminder_id, REMINDER_SKIPPED, reason=skip)
            stats.skipped += 1
            stats.details.append(f"agendamento {booking.id}: lembrete não enviado ({skip})")
            return

        values = self._msg.values(tenant_id, booking.start_at, booking.end_at, service.servico,
                                  booking.cliente_nome, booking.cliente_telefone, booking.cliente_email)
        values["link_agendar"] = self._msg.settings_for(tenant_id).site_chat_url or "responda este e-mail"
        channel, transient = self._msg.to_client(
            tenant_id, booking.cliente_telefone, booking.cliente_email, "return_reminder_whatsapp", values,
            "return_reminder_email_subject", "return_reminder_email_body",
            meta_template=settings.meta_template_name, meta_language=settings.meta_template_language,
        )
        if channel != REQUEST_CHANNEL_NONE:
            self._reminders.finish(reminder_id, REMINDER_SENT, channel=channel)
            stats.sent += 1
            return
        if transient:
            self._reminders.release(reminder_id)
            stats.retry_later += 1
            stats.details.append(f"agendamento {booking.id}: falha transitória, tenta no próximo ciclo")
            return
        self._reminders.finish(reminder_id, REMINDER_NOT_SENT, reason="sem canal (opt-out, sem WhatsApp/e-mail ou "
                               "Meta fora da janela sem template)")
        stats.not_sent += 1

    def _skip_reason(self, tenant_id: str, booking: BookingRecord, service: ReturnService,
                     settings: ReturnSettings, now: datetime) -> str | None:
        later = self._reminders.client_bookings_after(tenant_id, booking.cliente_telefone, booking.cliente_email,
                                                      booking.start_at)
        if any(b.start_at > now and b.status in (STATUS_AGENDADO, STATUS_CONFIRMADO, STATUS_NAO_CONFIRMOU)
               for b in later):
            return "cliente já tem horário marcado"
        for b in later:
            if b.start_at <= now and b.status in (STATUS_AGENDADO, STATUS_CONFIRMADO):
                again = match_service(b.summary, b.cliente_nome, settings.services)
                if again is not None and again.servico == service.servico:
                    return "cliente já voltou para o mesmo serviço"
        if self._waitlist.in_waitlist(tenant_id, booking.cliente_telefone, booking.cliente_email, now):
            return "cliente está na fila de espera"
        phone = normalize_whatsapp_phone(booking.cliente_telefone)
        if phone and self._msg.opt_out.is_opted_out(tenant_id, phone):
            return "opt-out"
        return None
