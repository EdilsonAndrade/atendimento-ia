"""Confirmação de presença (D1).

- Público: `GET /presenca/{token}` — links do e-mail (confirmar / remarcar / cancelar).
  O token é assinado (HMAC) e de uso único; devolve uma página simples, ou redireciona
  para o chat do site no "remarcar".
- Admin (`X-Admin-Key`): um ciclo do robô sob demanda. A configuração por tenant fica
  em `appointment_confirmation.py` (EDI-141).
"""
import asyncio
import html
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from app.core.admin_api_key import verificar_admin_api_key
from modules.presence_confirmation.application.texts import service_label
from modules.presence_confirmation.composition import build_lifecycle_use_case, link_secret, run_cycle_once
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
    "preview_confirm": ("Confirmar presença", "Confirme sua presença no horário abaixo."),
    "preview_cancel": ("Cancelar agendamento", "Tem certeza de que quer cancelar o horário abaixo?"),
}
_BUTTONS = {"preview_confirm": "Confirmar presença", "preview_cancel": "Cancelar agendamento"}
_DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")


def _when(booking, timezone_name: str = "America/Sao_Paulo") -> str:
    if booking is None:
        return ""
    local = booking.start_at.astimezone(ZoneInfo(timezone_name))
    servico = service_label(booking, "Agendamento")
    return f"{servico}: {_DIAS[local.weekday()]}, {local:%d/%m/%Y} às {local:%H:%M}"


def _tenant_timezone(booking) -> str:
    try:
        settings = PostgresPresenceSettingsRepository().get(booking.tenant_id)
        return settings.timezone if settings else "America/Sao_Paulo"
    except Exception:
        return "America/Sao_Paulo"


def _page(result: str, status_code: int = 200, booking=None, token: str | None = None) -> HTMLResponse:
    title, text = _PAGES.get(result, _PAGES["invalid"])
    detail = (
        f"<p><strong>{html.escape(_when(booking, _tenant_timezone(booking)))}</strong></p>"
        if booking is not None else ""
    )
    form = ""
    if result in _BUTTONS and token:
        # POST para a mesma rota: só o clique da pessoa muda o agendamento (filtros de
        # e-mail que abrem o link fazem só GET).
        form = (
            f"<form method='post' action='{html.escape(token)}'>"
            f"<button type='submit'>{html.escape(_BUTTONS[result])}</button></form>"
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


async def _handle(token: str, apply: bool):
    secret = link_secret()
    if not secret:
        return _page("invalid", status.HTTP_503_SERVICE_UNAVAILABLE)
    use_case = build_lifecycle_use_case(with_canceller=apply)
    outcome = await asyncio.to_thread(use_case.apply_link, secret, token, apply)
    if outcome.result == "reschedule" and outcome.redirect_url:
        return RedirectResponse(outcome.redirect_url, status_code=status.HTTP_303_SEE_OTHER)
    status_code = status.HTTP_400_BAD_REQUEST if outcome.result == "invalid" else status.HTTP_200_OK
    return _page(outcome.result, status_code, outcome.booking, token)


@public_router.get("/presenca/{token}", response_class=HTMLResponse, summary="Link do e-mail: mostra o horário e o botão")
async def presence_link(token: str):
    """Só leitura: não confirma nem cancela (filtros de e-mail abrem links sozinhos)."""
    return await _handle(token, apply=False)


@public_router.post("/presenca/{token}", response_class=HTMLResponse, summary="Botão da página: confirma ou cancela")
async def presence_link_apply(token: str):
    return await _handle(token, apply=True)


# Configuração por tenant: `/tenants/{id}/appointment-confirmation/settings`
# (app/api/v1/endpoints/appointment_confirmation.py, EDI-141).


@admin_router.post("/presence/run-cycle", summary="Roda um ciclo do robô de confirmação agora (teste)")
async def run_presence_cycle():
    return await asyncio.to_thread(run_cycle_once)
