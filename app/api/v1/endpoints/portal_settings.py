"""Configurações do portal do cliente por tenant, editadas pelo admin.

Protegido por `X-Admin-Key`, chamado pelo servidor Next depois de validar a
sessão admin. Hoje só a liberação da conexão por QR Code (Evolution).
"""
from fastapi import APIRouter, Depends, HTTPException, status

from app.core.admin_api_key import verificar_admin_api_key
from app.schemas.client_portal import PortalSettings
from modules.client_portal.infrastructure.postgres_portal_settings_repository import (
    PostgresPortalSettingsRepository,
)

router = APIRouter(
    prefix="/tenants/{tenant_id}/portal-settings",
    tags=["Portal do Cliente - Admin"],
    dependencies=[Depends(verificar_admin_api_key)],
)


def get_repository() -> PostgresPortalSettingsRepository:
    return PostgresPortalSettingsRepository()


def _tenant_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")


@router.get("", response_model=PortalSettings, summary="Configurações do portal do cliente do tenant")
def get_portal_settings(tenant_id: str, repository: PostgresPortalSettingsRepository = Depends(get_repository)):
    enabled = repository.get_whatsapp_qr_enabled(tenant_id)
    if enabled is None:
        raise _tenant_not_found()
    return PortalSettings(whatsapp_qr_enabled=enabled)


@router.put("", response_model=PortalSettings, summary="Atualiza as configurações do portal do cliente do tenant")
def update_portal_settings(
    tenant_id: str, payload: PortalSettings, repository: PostgresPortalSettingsRepository = Depends(get_repository)
):
    enabled = repository.set_whatsapp_qr_enabled(tenant_id, payload.whatsapp_qr_enabled)
    if enabled is None:
        raise _tenant_not_found()
    return PortalSettings(whatsapp_qr_enabled=enabled)
