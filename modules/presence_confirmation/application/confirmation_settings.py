"""Configuração e lista da confirmação de agendamento (EDI-141) — Application layer.

Usado pelas rotas do portal e do admin; o tenant vem do token (portal) ou da URL (admin).
"""
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from modules.presence_confirmation.application.ports import (
    BookingRepository,
    PresenceSettingsRepository,
    TemplateCatalog,
)
from modules.presence_confirmation.domain.booking import (
    API_STATUSES,
    STATUS_AGENDADO,
    STATUS_CANCELADO,
    STATUS_CANCELAMENTO_SOLICITADO,
    STATUS_CONFIRMADO,
    STATUS_NAO_CONFIRMOU,
    STATUS_REMARCACAO_SOLICITADA,
    STATUS_REMARCADO,
    BookingRecord,
    PresenceSettings,
    Reminder,
    api_status,
    default_template_variables,
)

DEFAULT_DAYS = 14
MAX_DAYS = 92

_INTERNAL_FOR_API = {
    "scheduled": [STATUS_AGENDADO],
    "sent": [STATUS_AGENDADO],
    "confirmed": [STATUS_CONFIRMADO],
    "cancel_requested": [STATUS_CANCELAMENTO_SOLICITADO],
    "cancelled": [STATUS_CANCELADO],
    "reschedule_requested": [STATUS_REMARCACAO_SOLICITADA],
    "rescheduled": [STATUS_REMARCADO],
    "no_response": [STATUS_NAO_CONFIRMOU],
}


class InvalidSettingsError(ValueError):
    """Mensagem em pt-BR, pronta para a tela (422)."""


@dataclass(frozen=True)
class ConfirmationItem:
    appointment_id: int
    source: str
    patient_name: str | None
    patient_phone: str | None
    starts_at: datetime
    professional: str | None
    status: str
    last_message_at: datetime | None


class AppointmentConfirmationService:
    def __init__(self, settings: PresenceSettingsRepository, bookings: BookingRepository,
                 templates: TemplateCatalog):
        self._settings = settings
        self._bookings = bookings
        self._templates = templates

    def get_settings(self, tenant_id: str) -> PresenceSettings:
        return self._settings.get(tenant_id) or PresenceSettings()

    def update_settings(self, tenant_id: str, changes: dict) -> PresenceSettings:
        current = self.get_settings(tenant_id)
        try:
            updated = current.with_changes(changes)
        except ValueError as exc:
            raise InvalidSettingsError(str(exc)) from exc
        if "reminders" in changes:
            updated = replace(updated, reminders=tuple(self._resolve(tenant_id, r) for r in updated.reminders))
        if "release_template_name" in changes or "release_template_variables" in changes:
            updated = self._resolve_release_template(tenant_id, updated, changes)
        self._settings.save(tenant_id, updated)
        return updated

    def _resolve_release_template(self, tenant_id: str, settings: PresenceSettings, changes: dict) -> PresenceSettings:
        """Mesmas regras do template de lembrete. Trocou o template sem mandar as variáveis: usa o padrão."""
        notice = self._resolve(tenant_id, Reminder(
            offset_minutes=0,
            template_name=settings.release_template_name or None,
            template_variables=tuple(changes.get("release_template_variables") or ()),
        ))
        return replace(
            settings,
            release_template_name=notice.template_name,
            release_template_language=notice.template_language,
            release_template_variables=notice.template_variables,
        )

    def _resolve(self, tenant_id: str, reminder: Reminder) -> Reminder:
        """Template aprovado do tenant; idioma e variáveis conferidos com o template salvo."""
        if not reminder.template_name:
            return replace(reminder, template_language=None, template_variables=())
        info = self._templates.get_approved(tenant_id, reminder.template_name, reminder.template_language)
        if info is None:
            raise InvalidSettingsError(
                f"O template {reminder.template_name!r} não existe ou ainda não foi aprovado pela Meta."
            )
        variables = reminder.template_variables or default_template_variables(info.variable_count)
        if len(variables) != info.variable_count:
            raise InvalidSettingsError(
                f"O template {info.name!r} tem {info.variable_count} variável(is); "
                f"foram informados {len(variables)} valores."
            )
        return replace(reminder, template_language=info.language, template_variables=tuple(variables))

    def list_confirmations(self, tenant_id: str, start: date | None = None, end: date | None = None,
                           status: str | None = None) -> list[ConfirmationItem]:
        settings = self.get_settings(tenant_id)
        tz = ZoneInfo(settings.timezone)
        today = datetime.now(tz).date()
        start = start or today
        end = end or (start + timedelta(days=DEFAULT_DAYS))
        if end < start:
            raise InvalidSettingsError("A data final deve ser igual ou posterior à inicial.")
        if (end - start).days > MAX_DAYS:
            raise InvalidSettingsError(f"O período pode ter no máximo {MAX_DAYS} dias.")
        if status is not None and status not in API_STATUSES:
            raise InvalidSettingsError(f"status deve ser um de: {', '.join(API_STATUSES)}.")

        start_at = datetime.combine(start, time.min, tz)
        end_at = datetime.combine(end + timedelta(days=1), time.min, tz)
        records = self._bookings.list_between(
            tenant_id, start_at, end_at, _INTERNAL_FOR_API[status] if status else None
        )
        items = [self._item(r, tz) for r in records]
        if status:
            items = [i for i in items if i.status == status]
        return items

    @staticmethod
    def _item(record: BookingRecord, tz: ZoneInfo) -> ConfirmationItem:
        return ConfirmationItem(
            appointment_id=record.id,
            source=record.source,
            patient_name=record.cliente_nome,
            patient_phone=record.cliente_telefone,
            starts_at=record.start_at.astimezone(tz),
            professional=record.professional,
            status=api_status(record),
            last_message_at=record.last_request_at,
        )
