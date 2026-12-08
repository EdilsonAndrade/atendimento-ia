"""Adapter da API v3 do Asaas (EDI-139) — Infrastructure layer.

O cartão é digitado no checkout hospedado do Asaas: nenhum dado de cartão passa
por aqui. Sem plano pré-cadastrado — o valor vai em cada checkout.
Erros do Asaas vêm como `{"errors": [{"code", "description"}]}`.
"""
import logging
import os
from datetime import datetime, timezone

import httpx

from modules.billing.application.ports import BillingGatewayError, CheckoutSession
from modules.billing.domain.subscription import Subscription

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api-sandbox.asaas.com/v3"
CHECKOUT_MINUTES_TO_EXPIRE = 1440
ITEM_NAME_MAX_LENGTH = 30  # limite do Asaas para `items[].name` no checkout
ITEM_DESCRIPTION = "InterasisAI Connect"


def _item(name: str, cents: int) -> dict:
    """Item do checkout: o nome vai cortado no limite do Asaas; a marca vai na descrição."""
    if len(name) > ITEM_NAME_MAX_LENGTH:
        name = name[: ITEM_NAME_MAX_LENGTH - 1].rstrip() + "…"
    return {"name": name, "description": ITEM_DESCRIPTION, "quantity": 1, "value": cents / 100}


def _error_message(response: httpx.Response) -> str:
    try:
        errors = response.json().get("errors") or []
    except ValueError:
        return f"HTTP {response.status_code}"
    return "; ".join(error.get("description", "") for error in errors) or f"HTTP {response.status_code}"


class AsaasGateway:
    def __init__(self, timeout: float = 15.0):
        self._api_key = os.getenv("ASAAS_API_KEY", "")
        self._base_url = os.getenv("ASAAS_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
        portal_url = os.getenv("CLIENT_PORTAL_URL", "https://interasisai.com.br").rstrip("/")
        self._return_url = f"{portal_url}/pt-BR/portal?aba=assinatura"
        self._timeout = timeout

    def _request(self, method: str, path: str, body: dict) -> dict:
        if not self._api_key:
            raise BillingGatewayError("ASAAS_API_KEY não configurada.")
        try:
            response = httpx.request(
                method,
                f"{self._base_url}{path}",
                json=body,
                headers={"access_token": self._api_key, "User-Agent": "InterasisAI"},
                timeout=self._timeout,
            )
        except httpx.HTTPError as exc:
            raise BillingGatewayError(f"Asaas indisponível: {exc}") from exc
        if response.status_code >= 400:
            message = _error_message(response)
            logger.error("[EDI-139] Asaas recusou %s %s: %s", method, path, message)
            raise BillingGatewayError(message)
        return response.json()

    def save_customer(self, subscription: Subscription) -> str:
        """Cria o cliente ou atualiza o existente: o checkout exige telefone e endereço completos."""
        body = {
            "name": subscription.billing_name,
            "cpfCnpj": subscription.billing_cpf_cnpj,
            "email": subscription.billing_email,
            "mobilePhone": subscription.billing_phone,
            "postalCode": subscription.billing_postal_code,
            "address": subscription.billing_address,
            "addressNumber": subscription.billing_address_number,
            "complement": subscription.billing_complement,
            "province": subscription.billing_province,
            "externalReference": subscription.tenant_id,
        }
        path = f"/customers/{subscription.asaas_customer_id}" if subscription.asaas_customer_id else "/customers"
        return self._request("POST", path, body)["id"]

    def _checkout(self, subscription: Subscription, customer_id: str, charge_type: str, item: dict) -> CheckoutSession:
        body = {
            "billingTypes": ["CREDIT_CARD"],
            "chargeTypes": [charge_type],
            "minutesToExpire": CHECKOUT_MINUTES_TO_EXPIRE,
            "callback": {
                "successUrl": f"{self._return_url}&checkout=sucesso",
                "cancelUrl": f"{self._return_url}&checkout=cancelado",
                "expiredUrl": f"{self._return_url}&checkout=expirado",
            },
            "items": [item],
            "customer": customer_id,
            "externalReference": subscription.tenant_id,
        }
        if charge_type == "RECURRENT":
            body["subscription"] = {
                "cycle": "MONTHLY",
                "nextDueDate": datetime.now(timezone.utc).date().isoformat(),
            }
        checkout = self._request("POST", "/checkouts", body)
        return CheckoutSession(id=checkout["id"], url=checkout["link"])

    def create_subscription_checkout(
        self, subscription: Subscription, customer_id: str, description: str
    ) -> CheckoutSession:
        item = _item(description, subscription.monthly_price_cents)
        return self._checkout(subscription, customer_id, "RECURRENT", item)

    def create_setup_fee_checkout(
        self, subscription: Subscription, customer_id: str, description: str
    ) -> CheckoutSession:
        item = _item(description, subscription.setup_fee_cents)
        return self._checkout(subscription, customer_id, "DETACHED", item)

    def inactivate_subscription(self, asaas_subscription_id: str) -> None:
        self._request("PUT", f"/subscriptions/{asaas_subscription_id}", {"status": "INACTIVE"})
