"""Fila de espera e encaixe automático (D2).

- Público: `GET /vaga/{token}` mostra a vaga oferecida por e-mail e o botão;
  `POST /vaga/{token}` aceita (o primeiro que aceitar leva).
- Admin (`X-Admin-Key`): configuração por tenant e um ciclo da fila sob demanda.
"""
import asyncio
import html
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.core.admin_api_key import verificar_admin_api_key
from modules.presence_confirmation.composition import link_secret
from modules.presence_confirmation.infrastructure.postgres_presence_settings_repository import (
    PostgresPresenceSettingsRepository,
)
from modules.waitlist.composition import build_waitlist_use_case, run_waitlist_cycle_once
from modules.waitlist.domain.models import SettingOutOfRangeError, WaitlistSettings
from modules.waitlist.infrastructure.postgres_repositories import PostgresWaitlistSettingsRepository

public_router = APIRouter(tags=["Fila de espera"])
admin_router = APIRouter(tags=["Fila de espera (admin)"], dependencies=[Depends(verificar_admin_api_key)])

_PAGES = {
    "preview": ("Vaga disponível", "Abriu uma vaga no horário abaixo. Quer ficar com ela?"),
    "accepted": ("Vaga confirmada", "Pronto! O horário é seu. Você vai receber o convite na sua agenda."),
    "already": ("Vaga já confirmada", "Você já confirmou esta vaga."),
    "filled": ("Vaga preenchida", "Que pena: a vaga já foi preenchida. Assim que abrir outra, avisamos."),
    "too_late": ("Oferta encerrada", "Esta oferta não está mais disponível: o horário está muito próximo."),
    "error": ("Não foi possível confirmar", "Não conseguimos confirmar agora. Tente de novo em instantes."),
    "invalid": ("Link inválido", "Não foi possível validar este link."),
    "not_found": ("Link inválido", "Não foi possível validar este link."),
}
_DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")


def _timezone(tenant_id: str) -> str:
    try:
        settings = PostgresPresenceSettingsRepository().get(tenant_id)
        return settings.timezone if settings else "America/Sao_Paulo"
    except Exception:
        return "America/Sao_Paulo"


def _when(offer) -> str:
    local = offer.slot_start.astimezone(ZoneInfo(_timezone(offer.tenant_id)))
    return f"{offer.servico or 'Atendimento'}: {_DIAS[local.weekday()]}, {local:%d/%m/%Y} às {local:%H:%M}"


def _page(result: str, offer=None, token: str | None = None, status_code: int = 200) -> HTMLResponse:
    title, text = _PAGES.get(result, _PAGES["invalid"])
    detail = f"<p><strong>{html.escape(_when(offer))}</strong></p>" if offer is not None else ""
    form = (
        f"<form method='post' action='{html.escape(token)}'><button type='submit'>Quero esta vaga</button></form>"
        if result == "preview" and token else ""
    )
    body = (
        "<!doctype html><html lang='pt-BR'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<meta name='robots' content='noindex'>"
        f"<title>{html.escape(title)}</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:480px;margin:15vh auto;padding:0 16px;"
        "color:#1f2937;text-align:center}h1{font-size:1.4rem}button{font-size:1rem;padding:12px 20px;"
        "border:0;border-radius:8px;background:#1f2937;color:#fff;cursor:pointer}</style></head>"
        f"<body><h1>{html.escape(title)}</h1><p>{html.escape(text)}</p>{detail}{form}</body></html>"
    )
    return HTMLResponse(body, status_code=status_code)


async def _handle(token: str, apply: bool) -> HTMLResponse:
    secret = link_secret()
    if not secret:
        return _page("invalid", status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    outcome = await asyncio.to_thread(build_waitlist_use_case().accept_link, secret, token, apply)
    code = status.HTTP_400_BAD_REQUEST if outcome.result in ("invalid", "not_found") else status.HTTP_200_OK
    return _page(outcome.result, outcome.offer, token, code)


@public_router.get("/vaga/{token}", response_class=HTMLResponse, summary="Link do e-mail: mostra a vaga e o botão")
async def slot_link(token: str):
    """Só leitura: não aceita a vaga (filtros de e-mail abrem links sozinhos)."""
    return await _handle(token, apply=False)


@public_router.post("/vaga/{token}", response_class=HTMLResponse, summary="Botão da página: aceita a vaga")
async def slot_link_accept(token: str):
    return await _handle(token, apply=True)


class WaitlistSettingsBody(BaseModel):
    enabled: bool
    round_size: int
    offer_minutes: int
    waitlist_days: int
    release_no_shows: bool


class WaitlistSettingsUpdate(BaseModel):
    """Atualização parcial: só os campos enviados mudam."""

    enabled: Optional[bool] = None
    round_size: Optional[int] = Field(default=None, ge=1, le=10)
    offer_minutes: Optional[int] = Field(default=None, ge=5, le=720)
    waitlist_days: Optional[int] = Field(default=None, ge=1, le=90)
    release_no_shows: Optional[bool] = None


def get_waitlist_settings_repository() -> PostgresWaitlistSettingsRepository:
    return PostgresWaitlistSettingsRepository()


def _ensure_tenant(tenant_id: str) -> None:
    if not PostgresPresenceSettingsRepository().tenant_exists(tenant_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")


@admin_router.get("/tenants/{tenant_id}/waitlist-settings", response_model=WaitlistSettingsBody)
def get_waitlist_settings(tenant_id: str,
                          repo: PostgresWaitlistSettingsRepository = Depends(get_waitlist_settings_repository)):
    _ensure_tenant(tenant_id)
    return WaitlistSettingsBody(**(repo.get(tenant_id) or WaitlistSettings()).as_dict())


@admin_router.put("/tenants/{tenant_id}/waitlist-settings", response_model=WaitlistSettingsBody)
def update_waitlist_settings(tenant_id: str, payload: WaitlistSettingsUpdate,
                             repo: PostgresWaitlistSettingsRepository = Depends(get_waitlist_settings_repository)):
    _ensure_tenant(tenant_id)
    current = repo.get(tenant_id) or WaitlistSettings()
    try:
        updated = current.with_changes(payload.model_dump(exclude_unset=True))
    except (SettingOutOfRangeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    repo.save(tenant_id, updated)
    return WaitlistSettingsBody(**updated.as_dict())


@admin_router.post("/waitlist/run-cycle", summary="Roda um ciclo da fila de espera agora (teste)")
async def run_waitlist_cycle():
    return await asyncio.to_thread(run_waitlist_cycle_once)
