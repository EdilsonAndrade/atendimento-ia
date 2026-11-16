"""Confirmação de presença (D1).

- Público: `GET /presenca/{token}` — links do e-mail (confirmar / remarcar / cancelar).
  O token é assinado (HMAC) e de uso único; devolve uma página simples, ou redireciona
  para o chat do site no "remarcar".
- Admin (`X-Admin-Key`): configuração por tenant e um ciclo do robô sob demanda.
"""
import asyncio
import html
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.core.admin_api_key import verificar_admin_api_key
from modules.presence_confirmation.composition import build_lifecycle_use_case, link_secret, run_cycle_once
from modules.presence_confirmation.domain.booking import PresenceSettings, SettingOutOfRangeError
from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
    PostgresPresenceSettingsRepository,
)

public_router = APIRouter(tags=["Confirmação de presença"])
admin_router = APIRouter(
    tags=["Confirmação de presença (admin)"],
    dependencies=[Depends(verificar_admin_api_key)],
)

_PAGES = {
    "confirmed": ("Presença confirmada", "Obrigado! Sua presença está confirmada. Até lá!"),
    "cancelled": ("Agendamento cancelado", "Seu agendamento foi cancelado. Se quiser, é só marcar outro horário."),
    "already": ("Link já utilizado", "Este link já foi usado ou o agendamento já foi atualizado."),
    "expired": ("Link expirado", "Este link expirou: o horário do agendamento já passou."),
    "invalid": ("Link inválido", "Não foi possível validar este link."),
    "cancel_failed": (
        "Não foi possível cancelar",
        "Não conseguimos cancelar agora. Tente novamente em instantes ou fale com a recepção.",
    ),
    "reschedule": (
        "Remarcar horário",
        "Para escolher um novo horário, fale com a gente pelo chat do site ou pelo WhatsApp.",
    ),
}


def _page(result: str, status_code: int = 200) -> HTMLResponse:
    title, text = _PAGES.get(result, _PAGES["invalid"])
    body = (
        "<!doctype html><html lang='pt-BR'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{html.escape(title)}</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:480px;margin:15vh auto;padding:0 16px;"
        "color:#1f2937;text-align:center}h1{font-size:1.4rem}</style></head>"
        f"<body><h1>{html.escape(title)}</h1><p>{html.escape(text)}</p></body></html>"
    )
    return HTMLResponse(body, status_code=status_code)


@public_router.get("/presenca/{token}", response_class=HTMLResponse, summary="Link do e-mail de confirmação de presença")
async def presence_link(token: str):
    secret = link_secret()
    if not secret:
        return _page("invalid", status.HTTP_503_SERVICE_UNAVAILABLE)
    use_case = build_lifecycle_use_case(with_canceller=True)
    outcome = await asyncio.to_thread(use_case.apply_link, secret, token)
    if outcome.result == "reschedule" and outcome.redirect_url:
        return RedirectResponse(outcome.redirect_url, status_code=status.HTTP_302_FOUND)
    status_code = status.HTTP_400_BAD_REQUEST if outcome.result == "invalid" else status.HTTP_200_OK
    return _page(outcome.result, status_code)


class PresenceSettingsResponse(BaseModel):
    enabled: bool
    lead_hours: int
    retry_hours: int
    deadline_hours: int
    timezone: str
    quiet_start_hour: int
    quiet_end_hour: int
    meta_template_name: Optional[str] = None
    meta_template_language: str
    site_chat_url: Optional[str] = None


class PresenceSettingsUpdate(BaseModel):
    """Atualização parcial: só os campos enviados mudam."""

    enabled: Optional[bool] = None
    lead_hours: Optional[int] = Field(default=None, ge=1, le=168)
    retry_hours: Optional[int] = Field(default=None, ge=1, le=48)
    deadline_hours: Optional[int] = Field(default=None, ge=0, le=48)
    timezone: Optional[str] = None
    quiet_start_hour: Optional[int] = Field(default=None, ge=0, le=23)
    quiet_end_hour: Optional[int] = Field(default=None, ge=0, le=23)
    meta_template_name: Optional[str] = None
    meta_template_language: Optional[str] = None
    site_chat_url: Optional[str] = None


def get_settings_repository() -> PostgresPresenceSettingsRepository:
    return PostgresPresenceSettingsRepository()


@admin_router.get("/tenants/{tenant_id}/presence-settings", response_model=PresenceSettingsResponse)
def get_presence_settings(tenant_id: str, repo: PostgresPresenceSettingsRepository = Depends(get_settings_repository)):
    if not repo.tenant_exists(tenant_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")
    return PresenceSettingsResponse(**(repo.get(tenant_id) or PresenceSettings()).as_dict())


@admin_router.put("/tenants/{tenant_id}/presence-settings", response_model=PresenceSettingsResponse)
def update_presence_settings(
    tenant_id: str,
    payload: PresenceSettingsUpdate,
    repo: PostgresPresenceSettingsRepository = Depends(get_settings_repository),
):
    if not repo.tenant_exists(tenant_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")
    current = repo.get(tenant_id) or PresenceSettings()
    try:
        updated = current.with_changes(payload.model_dump(exclude_unset=True))
    except (SettingOutOfRangeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    repo.save(tenant_id, updated)
    return PresenceSettingsResponse(**updated.as_dict())


@admin_router.post("/presence/run-cycle", summary="Roda um ciclo do robô de confirmação agora (teste)")
async def run_presence_cycle():
    return await asyncio.to_thread(run_cycle_once)
