"""Adapter Evolution API de `WhatsAppGateway` (EDI-131) — Infrastructure layer.

Mesmas variáveis de ambiente e mesmo corpo de criação usados pelo endpoint
admin (`app/api/v1/endpoints/evolution_whatsapp_instances.py`).
"""
import os

import httpx

from modules.client_portal.application.ports import WhatsAppGatewayError, WhatsAppInstanceStatus

EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL", "http://evolution-api:8080").rstrip("/")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")
EVOLUTION_WEBHOOK_URL = os.getenv(
    "EVOLUTION_WEBHOOK_URL", "http://chatatendimento-api:8000/api/v1/webhook/whatsapp/evolution"
).rstrip("/")

_KNOWN_STATES = {"open", "connecting", "close"}


def _phone_from_jid(jid: str | None) -> str | None:
    if not jid:
        return None
    return jid.split("@")[0].split(":")[0] or None


class EvolutionWhatsAppGateway:
    def __init__(self, timeout: float = 10.0):
        self._timeout = timeout

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            with httpx.Client(timeout=self._timeout) as client:
                return client.request(
                    method, f"{EVOLUTION_API_URL}{path}", headers={"apikey": EVOLUTION_API_KEY}, **kwargs
                )
        except httpx.RequestError as exc:
            raise WhatsAppGatewayError(f"Evolution API indisponível: {exc}") from exc

    def fetch_status(self, instance_name: str) -> WhatsAppInstanceStatus:
        response = self._request("GET", "/instance/fetchInstances", params={"instanceName": instance_name})
        if response.status_code == 404:
            return WhatsAppInstanceStatus(state="not_created")
        if response.status_code != 200:
            raise WhatsAppGatewayError(f"fetchInstances retornou {response.status_code}: {response.text}")

        data = response.json()
        instances = data if isinstance(data, list) else [data]
        instance = next((item for item in instances if item.get("name") == instance_name), None)
        if instance is None:
            return WhatsAppInstanceStatus(state="not_created")

        state = instance.get("connectionStatus")
        state = state if state in _KNOWN_STATES else "close"
        if state != "open":
            return WhatsAppInstanceStatus(state=state)
        return WhatsAppInstanceStatus(
            state=state,
            phone_number=_phone_from_jid(instance.get("ownerJid")),
            profile_name=instance.get("profileName"),
        )

    def create_instance(self, instance_name: str) -> str | None:
        response = self._request(
            "POST",
            "/instance/create",
            json={
                "instanceName": instance_name,
                "qrcode": True,
                "integration": "WHATSAPP-BAILEYS",
                "webhook": {
                    "url": EVOLUTION_WEBHOOK_URL,
                    "byEvents": False,
                    "base64": False,
                    "events": ["MESSAGES_UPSERT"],
                },
            },
        )
        if response.status_code not in (200, 201):
            raise WhatsAppGatewayError(f"instance/create retornou {response.status_code}: {response.text}")
        data = response.json()
        return (data.get("qrcode") or {}).get("base64") or data.get("base64")

    def connect(self, instance_name: str) -> str | None:
        response = self._request("GET", f"/instance/connect/{instance_name}")
        if response.status_code != 200:
            raise WhatsAppGatewayError(f"instance/connect retornou {response.status_code}: {response.text}")
        return response.json().get("base64")

    def logout(self, instance_name: str) -> None:
        response = self._request("DELETE", f"/instance/logout/{instance_name}")
        # 400/404: instância já desconectada — o resultado desejado já vale.
        if response.status_code not in (200, 201, 400, 404):
            raise WhatsAppGatewayError(f"instance/logout retornou {response.status_code}: {response.text}")
