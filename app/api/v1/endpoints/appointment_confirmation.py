"""Confirmação automática de agendamento (EDI-141).

- Portal do cliente (`/client/appointment-confirmation*`): o tenant vem do token.
- Admin (`X-Admin-Key`, `/tenants/{tenant_id}/appointment-confirmation*`): o mesmo por tenant.

`PUT .../settings` aceita corpo parcial (só os campos enviados mudam) e devolve 422
com `detail` em pt-BR quando um valor é inválido ou o template não está aprovado.
"""
from datetime import date, datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.core.admin_api_key import verificar_admin_api_key
from app.core.client_auth import get_current_client
from modules.client_portal.application.auth import ClientPrincipal
from modules.presence_confirmation.application.confirmation_settings import (
    AppointmentConfirmationService,
    InvalidSettingsError,
)
from modules.presence_confirmation.domain.booking import PresenceSettings

client_router = APIRouter(tags=["Portal do Cliente - Confirmação de agendamento"])
admin_router = APIRouter(
    tags=["Confirmação de agendamento (admin)"], dependencies=[Depends(verificar_admin_api_key)]
)

TemplateVariable = Literal[
    "nome", "nome_completo", "servico", "empresa", "profissional", "data", "hora", "data_hora", "instrucoes",
]
ApiStatus = Literal[
    "scheduled", "sent", "confirmed", "cancel_requested", "cancelled", "reschedule_requested",
    "rescheduled", "no_response",
]


class ReminderBody(BaseModel):
    offset_minutes: int = Field(..., description="Antecedência em minutos (30 a 10080).")
    template_name: Optional[str] = Field(None, description="Template aprovado; vazio = texto livre / e-mail.")
    template_variables: list[TemplateVariable] = Field(
        default_factory=list, description="Valor de cada {{n}} do template, na ordem. Vazio = padrão."
    )


class QuietHoursBody(BaseModel):
    start: str = Field(..., examples=["21:00"])
    end: str = Field(..., examples=["08:00"])


class SettingsResponse(BaseModel):
    enabled: bool
    reminders: list[ReminderBody]
    no_response_followup_minutes: Optional[int]
    no_response_deadline_minutes: int
    no_response_action: Literal["notify", "release_slot"]
    quiet_hours: QuietHoursBody
    pre_appointment_instructions: Optional[str]
    timezone: str
    site_chat_url: Optional[str] = Field(None, description="Chat do site para o link \"remarcar\" do e-mail.")
    release_template_name: Optional[str] = Field(
        None, description="Template aprovado do aviso de vaga liberada (`release_slot`), usado fora da janela de 24h."
    )
    release_template_variables: list[TemplateVariable] = Field(
        default_factory=list, description="Valor de cada {{n}} do template do aviso, na ordem."
    )


class SettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    reminders: Optional[list[ReminderBody]] = None
    no_response_followup_minutes: Optional[int] = None
    no_response_deadline_minutes: Optional[int] = None
    no_response_action: Optional[Literal["notify", "release_slot"]] = None
    quiet_hours: Optional[QuietHoursBody] = None
    pre_appointment_instructions: Optional[str] = None
    timezone: Optional[str] = None
    site_chat_url: Optional[str] = None
    release_template_name: Optional[str] = Field(None, description="Template aprovado; null = sem template.")
    release_template_variables: Optional[list[TemplateVariable]] = Field(None, description="Vazio = padrão.")


class ConfirmationItemBody(BaseModel):
    appointment_id: int
    source: Literal["agendamentos", "google_calendar"]
    patient_name: Optional[str]
    patient_phone: Optional[str]
    starts_at: datetime
    professional: Optional[str]
    status: ApiStatus
    last_message_at: Optional[datetime]


def get_service() -> AppointmentConfirmationService:
    from modules.presence_confirmation.infrastructure.adapters import WhatsAppTemplateCatalog
    from modules.presence_confirmation.infrastructure.postgres_booking_repository import PostgresBookingRepository
    from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
        PostgresPresenceSettingsRepository,
    )

    return AppointmentConfirmationService(
        PostgresPresenceSettingsRepository(), PostgresBookingRepository(), WhatsAppTemplateCatalog()
    )


def get_tenant_checker():
    from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
        PostgresPresenceSettingsRepository,
    )

    return PostgresPresenceSettingsRepository().tenant_exists


def _response(settings: PresenceSettings) -> SettingsResponse:
    return SettingsResponse(
        enabled=settings.enabled,
        reminders=[
            ReminderBody(
                offset_minutes=r.offset_minutes, template_name=r.template_name,
                template_variables=list(r.template_variables),
            )
            for r in settings.sorted_reminders()
        ],
        no_response_followup_minutes=settings.no_response_followup_minutes,
        no_response_deadline_minutes=settings.no_response_deadline_minutes,
        no_response_action=settings.no_response_action,
        quiet_hours=QuietHoursBody(start=settings.quiet_start, end=settings.quiet_end),
        pre_appointment_instructions=settings.pre_appointment_instructions,
        timezone=settings.timezone,
        site_chat_url=settings.site_chat_url,
        release_template_name=settings.release_template_name,
        release_template_variables=list(settings.release_template_variables),
    )


def _update(service: AppointmentConfirmationService, tenant_id: str, payload: SettingsUpdate) -> SettingsResponse:
    changes = payload.model_dump(exclude_unset=True)
    try:
        return _response(service.update_settings(tenant_id, changes))
    except InvalidSettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _list(service, tenant_id, start, end, status_filter) -> list[ConfirmationItemBody]:
    try:
        items = service.list_confirmations(tenant_id, start, end, status_filter)
    except InvalidSettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return [ConfirmationItemBody(**item.__dict__) for item in items]


_FROM = Query(None, alias="from", description="Primeiro dia (AAAA-MM-DD), no fuso do tenant. Padrão: hoje.")
_TO = Query(None, alias="to", description="Último dia (AAAA-MM-DD), incluído. Padrão: from + 14 dias.")
_STATUS = Query(None, alias="status", description="Filtra por status.")


# ------------------------------------------------------------------ portal do cliente
@client_router.get("/client/appointment-confirmation/settings", response_model=SettingsResponse)
def get_client_settings(principal: ClientPrincipal = Depends(get_current_client),
                        service: AppointmentConfirmationService = Depends(get_service)):
    return _response(service.get_settings(principal.tenant_id))


@client_router.put("/client/appointment-confirmation/settings", response_model=SettingsResponse)
def update_client_settings(payload: SettingsUpdate,
                           principal: ClientPrincipal = Depends(get_current_client),
                           service: AppointmentConfirmationService = Depends(get_service)):
    return _update(service, principal.tenant_id, payload)


@client_router.get("/client/appointment-confirmations", response_model=list[ConfirmationItemBody])
def list_client_confirmations(start: Optional[date] = _FROM, end: Optional[date] = _TO,
                              status_filter: Optional[ApiStatus] = _STATUS,
                              principal: ClientPrincipal = Depends(get_current_client),
                              service: AppointmentConfirmationService = Depends(get_service)):
    return _list(service, principal.tenant_id, start, end, status_filter)


# ------------------------------------------------------------------ admin
def _ensure_tenant(tenant_id: str, exists) -> None:
    if not exists(tenant_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")


@admin_router.get("/tenants/{tenant_id}/appointment-confirmation/settings", response_model=SettingsResponse)
def get_admin_settings(tenant_id: str, service: AppointmentConfirmationService = Depends(get_service),
                       exists=Depends(get_tenant_checker)):
    _ensure_tenant(tenant_id, exists)
    return _response(service.get_settings(tenant_id))


@admin_router.put("/tenants/{tenant_id}/appointment-confirmation/settings", response_model=SettingsResponse)
def update_admin_settings(tenant_id: str, payload: SettingsUpdate,
                          service: AppointmentConfirmationService = Depends(get_service),
                          exists=Depends(get_tenant_checker)):
    _ensure_tenant(tenant_id, exists)
    return _update(service, tenant_id, payload)


@admin_router.get("/tenants/{tenant_id}/appointment-confirmations", response_model=list[ConfirmationItemBody])
def list_admin_confirmations(tenant_id: str, start: Optional[date] = _FROM, end: Optional[date] = _TO,
                             status_filter: Optional[ApiStatus] = _STATUS,
                             service: AppointmentConfirmationService = Depends(get_service),
                             exists=Depends(get_tenant_checker)):
    _ensure_tenant(tenant_id, exists)
    return _list(service, tenant_id, start, end, status_filter)
