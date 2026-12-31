"""Ports (Protocols) do módulo whatsapp_official — Application layer."""
from dataclasses import dataclass
from typing import Protocol

from modules.whatsapp_official.domain.connection import OfficialConnection


class OfficialConnectionRepository(Protocol):
    def get_by_tenant(self, tenant_id: str) -> OfficialConnection | None:
        ...

    def get_by_phone_number_id(self, phone_number_id: str) -> OfficialConnection | None:
        ...

    def save(self, connection: OfficialConnection) -> None:
        """Upsert por `tenant_id`."""
        ...

    def delete(self, tenant_id: str) -> None:
        ...


@dataclass(frozen=True)
class PhoneNumberInfo:
    display_phone_number: str | None = None
    verified_name: str | None = None
    quality_rating: str | None = None


class MetaInvalidCodeError(Exception):
    """O `code` do Embedded Signup é inválido, expirado ou já foi usado."""


class MetaRequestError(Exception):
    """A Meta recusou a operação (4xx) — `message` vem da Graph API."""


class MetaUnavailableError(Exception):
    """Falha de rede/timeout ou 5xx da Graph API."""


class MetaGraphGateway(Protocol):
    def exchange_code(self, code: str) -> str:
        """Troca o `code` do Embedded Signup pelo token de negócio."""
        ...

    def get_phone_number(self, phone_number_id: str, access_token: str) -> PhoneNumberInfo:
        ...

    def register_phone(self, phone_number_id: str, access_token: str, pin: str) -> None:
        ...

    def deregister_phone(self, phone_number_id: str, access_token: str) -> None:
        ...

    def subscribe_app(self, waba_id: str, access_token: str) -> None:
        ...

    def unsubscribe_app(self, waba_id: str, access_token: str) -> None:
        ...

    def send_text(self, phone_number_id: str, access_token: str, to: str, text: str) -> None:
        ...

    def send_buttons(
        self, phone_number_id: str, access_token: str, to: str, text: str, buttons: list[tuple[str, str]]
    ) -> None:
        """Mensagem interativa com botões de resposta (janela de 24h) — EDI-141."""
        ...

    def send_template(
        self,
        phone_number_id: str,
        access_token: str,
        to: str,
        name: str,
        language: str,
        components: list[dict] | None = None,
    ) -> None:
        ...

    def mark_read_with_typing(self, phone_number_id: str, access_token: str, message_id: str) -> None:
        ...


class TokenCipher(Protocol):
    def encrypt(self, value: str) -> str:
        ...

    def decrypt(self, value: str) -> str:
        ...
