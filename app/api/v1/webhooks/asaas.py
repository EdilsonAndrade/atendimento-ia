"""Webhook do Asaas: pagamentos e assinaturas dos planos (EDI-139).

Autenticidade pelo header `asaas-access-token` (o `authToken` cadastrado no
webhook do Asaas = `ASAAS_WEBHOOK_TOKEN`). Responde 200 para eventos válidos,
inclusive os que não tratamos, para o Asaas não pausar a fila. Erro ao aplicar
→ 500, e o Asaas reenvia.
"""
import asyncio
import logging
import os
import secrets

from fastapi import APIRouter, Header, HTTPException, Request, status

from modules.billing.application.asaas_webhook import HandleAsaasEventUseCase
from modules.billing.infrastructure.email_billing_notifier import EmailBillingNotifier
from modules.billing.infrastructure.postgres_billing_repositories import (
    PostgresBillingEventStore,
    PostgresSubscriptionRepository,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Webhooks Asaas"])


def get_use_case() -> HandleAsaasEventUseCase:
    return HandleAsaasEventUseCase(PostgresSubscriptionRepository(), PostgresBillingEventStore(), EmailBillingNotifier())


@router.post("/webhook/asaas", summary="Recebe eventos de pagamento e assinatura do Asaas")
async def asaas_webhook(request: Request, asaas_access_token: str | None = Header(default=None)):
    expected = os.getenv("ASAAS_WEBHOOK_TOKEN", "")
    if not expected:
        logger.error("[EDI-139] ASAAS_WEBHOOK_TOKEN não configurado — webhook recusado.")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Webhook não configurado.")
    if not asaas_access_token or not secrets.compare_digest(asaas_access_token, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token inválido.")

    try:
        payload = await request.json()
    except ValueError:
        return {"status": "invalid_json"}

    await asyncio.to_thread(get_use_case().execute, payload)
    return {"status": "ok"}
