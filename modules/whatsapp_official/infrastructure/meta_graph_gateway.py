"""Adapter Graph API de `MetaGraphGateway` (EDI-133) — Infrastructure layer.

Chamadas diretas à WhatsApp Cloud API, sem Evolution.
Erros da Graph API vêm como `{"error": {"message", "code", "error_user_msg"?}}`.
"""
import httpx

from modules.whatsapp_official.application.ports import (
    MetaInvalidCodeError,
    MetaRequestError,
    MetaUnavailableError,
    PhoneNumberInfo,
)
from modules.whatsapp_official.infrastructure.meta_app_config import MetaAppConfig

GRAPH_BASE_URL = "https://graph.facebook.com"


def _error_message(response: httpx.Response) -> str:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return f"HTTP {response.status_code}"
    return error.get("error_user_msg") or error.get("message") or f"HTTP {response.status_code}"


class MetaGraphApiGateway:
    def __init__(self, config: MetaAppConfig, timeout: float = 15.0):
        self._config = config
        self._timeout = timeout

    def _request(self, method: str, path: str, access_token: str | None = None, **kwargs) -> dict:
        headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}
        url = f"{GRAPH_BASE_URL}/{self._config.graph_api_version}/{path.lstrip('/')}"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.request(method, url, headers=headers, **kwargs)
        except httpx.RequestError as exc:
            raise MetaUnavailableError(f"Graph API indisponível: {exc}") from exc

        if response.status_code >= 500:
            raise MetaUnavailableError(f"Graph API {response.status_code}: {_error_message(response)}")
        if response.status_code >= 400:
            raise MetaRequestError(_error_message(response))
        try:
            return response.json()
        except ValueError:
            return {}

    def exchange_code(self, code: str) -> str:
        try:
            data = self._request(
                "GET",
                "oauth/access_token",
                params={
                    "client_id": self._config.app_id,
                    "client_secret": self._config.app_secret,
                    "code": code,
                },
            )
        except MetaRequestError as exc:
            raise MetaInvalidCodeError(str(exc)) from exc
        token = data.get("access_token")
        if not token:
            raise MetaInvalidCodeError("Resposta sem access_token.")
        return token

    def get_phone_number(self, phone_number_id: str, access_token: str) -> PhoneNumberInfo:
        data = self._request(
            "GET",
            phone_number_id,
            access_token,
            params={"fields": "display_phone_number,verified_name,quality_rating"},
        )
        return PhoneNumberInfo(
            display_phone_number=data.get("display_phone_number"),
            verified_name=data.get("verified_name"),
            quality_rating=data.get("quality_rating"),
        )

    def register_phone(self, phone_number_id: str, access_token: str, pin: str) -> None:
        self._request(
            "POST", f"{phone_number_id}/register", access_token, json={"messaging_product": "whatsapp", "pin": pin}
        )

    def deregister_phone(self, phone_number_id: str, access_token: str) -> None:
        self._request("POST", f"{phone_number_id}/deregister", access_token)

    def subscribe_app(self, waba_id: str, access_token: str) -> None:
        self._request("POST", f"{waba_id}/subscribed_apps", access_token)

    def unsubscribe_app(self, waba_id: str, access_token: str) -> None:
        self._request("DELETE", f"{waba_id}/subscribed_apps", access_token)

    def send_text(self, phone_number_id: str, access_token: str, to: str, text: str) -> None:
        self._request(
            "POST",
            f"{phone_number_id}/messages",
            access_token,
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "text",
                "text": {"body": text},
            },
        )

    def send_template(
        self,
        phone_number_id: str,
        access_token: str,
        to: str,
        name: str,
        language: str,
        body_params: list[str] | None = None,
    ) -> None:
        template = {"name": name, "language": {"code": language}}
        if body_params:
            # Variáveis {{1}}, {{2}}... do corpo do template aprovado (D1: nome, data, hora).
            template["components"] = [
                {"type": "body", "parameters": [{"type": "text", "text": str(p)} for p in body_params]}
            ]
        self._request(
            "POST",
            f"{phone_number_id}/messages",
            access_token,
            json={
                "messaging_product": "whatsapp",
                "to": to,
                "type": "template",
                "template": template,
            },
        )

    def mark_read_with_typing(self, phone_number_id: str, access_token: str, message_id: str) -> None:
        """Marca como lida e mostra "digitando..." (some sozinho na resposta ou após ~25s)."""
        self._request(
            "POST",
            f"{phone_number_id}/messages",
            access_token,
            json={
                "messaging_product": "whatsapp",
                "status": "read",
                "message_id": message_id,
                "typing_indicator": {"type": "text"},
            },
        )
