"""Lembrete de retorno (D4) — admin (`X-Admin-Key`): liga/desliga e serviços com intervalo."""
import asyncio
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.admin_api_key import verificar_admin_api_key
from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
    PostgresPresenceSettingsRepository,
)
from modules.return_reminder.composition import run_return_cycle_once
from modules.return_reminder.domain.models import ReturnSettings, SettingOutOfRangeError
from modules.return_reminder.infrastructure.postgres_repositories import PostgresReturnSettingsRepository

admin_router = APIRouter(tags=["Lembrete de retorno (admin)"], dependencies=[Depends(verificar_admin_api_key)])


class ReturnServiceBody(BaseModel):
    servico: str = Field(min_length=1, max_length=200)
    interval_days: int = Field(ge=1, le=730)


class ReturnSettingsBody(BaseModel):
    enabled: bool
    meta_template_name: Optional[str] = None
    meta_template_language: str
    services: list[ReturnServiceBody]


class ReturnSettingsUpdate(BaseModel):
    """Atualização parcial; `services`, quando enviado, substitui a lista inteira."""

    enabled: Optional[bool] = None
    meta_template_name: Optional[str] = None
    meta_template_language: Optional[str] = None
    services: Optional[list[ReturnServiceBody]] = None


def get_return_settings_repository() -> PostgresReturnSettingsRepository:
    return PostgresReturnSettingsRepository()


def _ensure_tenant(tenant_id: str) -> None:
    if not PostgresPresenceSettingsRepository().tenant_exists(tenant_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")


@admin_router.get("/tenants/{tenant_id}/return-settings", response_model=ReturnSettingsBody)
def get_return_settings(tenant_id: str,
                        repo: PostgresReturnSettingsRepository = Depends(get_return_settings_repository)):
    _ensure_tenant(tenant_id)
    return ReturnSettingsBody(**(repo.get(tenant_id) or ReturnSettings()).as_dict())


@admin_router.put("/tenants/{tenant_id}/return-settings", response_model=ReturnSettingsBody)
def update_return_settings(tenant_id: str, payload: ReturnSettingsUpdate,
                           repo: PostgresReturnSettingsRepository = Depends(get_return_settings_repository)):
    _ensure_tenant(tenant_id)
    current = repo.get(tenant_id) or ReturnSettings()
    try:
        updated = current.with_changes(payload.model_dump(exclude_unset=True))
    except (SettingOutOfRangeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    repo.save(tenant_id, updated)
    return ReturnSettingsBody(**updated.as_dict())


@admin_router.post("/return/run-cycle", summary="Roda um ciclo do lembrete de retorno agora (teste)")
async def run_return_cycle():
    return await asyncio.to_thread(run_return_cycle_once)
