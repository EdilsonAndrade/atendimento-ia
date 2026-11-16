"""Recuperação de quem não agendou (D3) — admin (`X-Admin-Key`).

A liberação de cada mensagem no modo aprovação continua sendo o PATCH que já existe
em `/tenants/{tenant_id}/follow-up-queue/{entry_id}` com `status=aprovado`.
"""
import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.admin_api_key import verificar_admin_api_key
from modules.lead_recovery.composition import run_recovery_cycle_once
from modules.lead_recovery.domain.recovery import RecoverySettings, SettingOutOfRangeError
from modules.lead_recovery.infrastructure.postgres_repositories import PostgresRecoverySettingsRepository
from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
    PostgresPresenceSettingsRepository,
)

admin_router = APIRouter(tags=["Recuperação de leads (admin)"], dependencies=[Depends(verificar_admin_api_key)])


class RecoverySettingsBody(BaseModel):
    enabled: bool
    mode: str
    first_attempt_hours: int
    second_attempt_hours: int
    meta_template_name: Optional[str] = None
    meta_template_language: str


class RecoverySettingsUpdate(BaseModel):
    """Atualização parcial: só os campos enviados mudam."""

    enabled: Optional[bool] = None
    mode: Optional[Literal["aprovacao", "automatico"]] = None
    first_attempt_hours: Optional[int] = Field(default=None, ge=1, le=168)
    second_attempt_hours: Optional[int] = Field(default=None, ge=2, le=336)
    meta_template_name: Optional[str] = None
    meta_template_language: Optional[str] = None


def get_recovery_settings_repository() -> PostgresRecoverySettingsRepository:
    return PostgresRecoverySettingsRepository()


def _ensure_tenant(tenant_id: str) -> None:
    if not PostgresPresenceSettingsRepository().tenant_exists(tenant_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")


@admin_router.get("/tenants/{tenant_id}/recovery-settings", response_model=RecoverySettingsBody)
def get_recovery_settings(tenant_id: str,
                          repo: PostgresRecoverySettingsRepository = Depends(get_recovery_settings_repository)):
    _ensure_tenant(tenant_id)
    return RecoverySettingsBody(**(repo.get(tenant_id) or RecoverySettings()).as_dict())


@admin_router.put("/tenants/{tenant_id}/recovery-settings", response_model=RecoverySettingsBody)
def update_recovery_settings(tenant_id: str, payload: RecoverySettingsUpdate,
                             repo: PostgresRecoverySettingsRepository = Depends(get_recovery_settings_repository)):
    _ensure_tenant(tenant_id)
    current = repo.get(tenant_id) or RecoverySettings()
    try:
        updated = current.with_changes(payload.model_dump(exclude_unset=True))
    except (SettingOutOfRangeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    repo.save(tenant_id, updated)
    return RecoverySettingsBody(**updated.as_dict())


@admin_router.post("/recovery/run-cycle", summary="Roda um ciclo da recuperação de leads agora (teste)")
async def run_recovery_cycle():
    return await asyncio.to_thread(run_recovery_cycle_once)
