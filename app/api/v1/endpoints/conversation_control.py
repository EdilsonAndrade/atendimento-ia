"""Controle de conversa por tenant (EDI-134): pausa humana, anti-loop, opt-out
e histórico de mensagens externas.

- Admin (`/tenants/{tenant_id}/...`): protegido por `X-Admin-Key`, chamado pelo
  servidor Next depois de validar a sessão admin.
- Portal do cliente (`/client/conversation-settings`): `tenant_id` vem do token;
  o cliente só altera os tempos da pausa humana.
"""
from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.admin_api_key import verificar_admin_api_key
from app.core.client_auth import get_current_client
from app.schemas.conversation_control import (
    ClientConversationSettingsResponse,
    ConversationSettingsResponse,
    ConversationSettingsUpdate,
    PausedContactResponse,
)
from modules.client_portal.application.auth import ClientPrincipal
from modules.conversation_control.application.conversation_settings import (
    ConversationSettingsUseCase,
    FieldNotEditableError,
)
from modules.conversation_control.application.ports import TenantNotFoundError
from modules.conversation_control.domain.settings import CLIENT_EDITABLE_FIELDS, SettingOutOfRangeError
from modules.conversation_control.infrastructure.postgres_conversation_settings_repository import (
    PostgresConversationSettingsRepository,
)
from modules.conversation_control.infrastructure.postgres_paused_contact_repository import (
    PostgresPausedContactRepository,
)

admin_router = APIRouter(
    prefix="/tenants/{tenant_id}",
    tags=["Controle de conversa (admin)"],
    dependencies=[Depends(verificar_admin_api_key)],
)
client_router = APIRouter(prefix="/client/conversation-settings", tags=["Portal do Cliente - Atendimento humano"])


def get_use_case() -> ConversationSettingsUseCase:
    return ConversationSettingsUseCase(PostgresConversationSettingsRepository(), PostgresPausedContactRepository())


def _tenant_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")


def _out_of_range(exc: SettingOutOfRangeError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


def _client_response(settings) -> ClientConversationSettingsResponse:
    return ClientConversationSettingsResponse(**settings.as_dict(), editable_fields=list(CLIENT_EDITABLE_FIELDS))


@admin_router.get("/conversation-settings", response_model=ConversationSettingsResponse)
def get_settings(tenant_id: str, use_case: ConversationSettingsUseCase = Depends(get_use_case)):
    try:
        return ConversationSettingsResponse(**use_case.get(tenant_id).as_dict())
    except TenantNotFoundError:
        raise _tenant_not_found()


@admin_router.patch("/conversation-settings", response_model=ConversationSettingsResponse)
def update_settings(
    tenant_id: str,
    payload: ConversationSettingsUpdate,
    use_case: ConversationSettingsUseCase = Depends(get_use_case),
):
    try:
        updated = use_case.update(tenant_id, payload.model_dump(exclude_unset=True))
    except TenantNotFoundError:
        raise _tenant_not_found()
    except SettingOutOfRangeError as exc:
        raise _out_of_range(exc)
    return ConversationSettingsResponse(**updated.as_dict())


@admin_router.get("/paused-contacts", response_model=list[PausedContactResponse])
def list_paused_contacts(tenant_id: str, use_case: ConversationSettingsUseCase = Depends(get_use_case)):
    try:
        contacts = use_case.list_paused_contacts(tenant_id)
    except TenantNotFoundError:
        raise _tenant_not_found()
    return [
        PausedContactResponse(
            phone=contact.phone,
            reason=contact.reason,
            paused_until=contact.paused_until,
            created_at=contact.created_at,
        )
        for contact in contacts
    ]


@admin_router.delete("/paused-contacts/{phone}", status_code=status.HTTP_204_NO_CONTENT)
def reactivate_contact(tenant_id: str, phone: str, use_case: ConversationSettingsUseCase = Depends(get_use_case)):
    try:
        removed = use_case.reactivate_contact(tenant_id, phone)
    except TenantNotFoundError:
        raise _tenant_not_found()
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contato não está pausado.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@client_router.get("", response_model=ClientConversationSettingsResponse)
def get_client_settings(
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: ConversationSettingsUseCase = Depends(get_use_case),
):
    try:
        return _client_response(use_case.get(principal.tenant_id))
    except TenantNotFoundError:
        raise _tenant_not_found()


@client_router.patch("", response_model=ClientConversationSettingsResponse)
def update_client_settings(
    payload: ConversationSettingsUpdate,
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: ConversationSettingsUseCase = Depends(get_use_case),
):
    try:
        updated = use_case.update_by_client(principal.tenant_id, payload.model_dump(exclude_unset=True))
    except FieldNotEditableError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except TenantNotFoundError:
        raise _tenant_not_found()
    except SettingOutOfRangeError as exc:
        raise _out_of_range(exc)
    return _client_response(updated)
