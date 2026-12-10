"""Ports dos templates do WhatsApp Oficial (EDI-140) — Application layer."""
from dataclasses import dataclass
from typing import Protocol

from modules.whatsapp_templates.domain.template import MessageTemplate, NewTemplate, TemplateSuggestion


@dataclass(frozen=True)
class TemplateConnection:
    """Dados da conexão oficial do tenant necessários para falar com a Graph API."""

    tenant_id: str
    waba_id: str
    phone_number_id: str
    access_token: str


class ConnectionProvider(Protocol):
    def for_tenant(self, tenant_id: str) -> TemplateConnection:
        """Levanta `NotConnectedError` se o tenant não tem WhatsApp Oficial conectado."""
        ...


class TemplateRepository(Protocol):
    def list_by_tenant(self, tenant_id: str) -> list[MessageTemplate]:
        ...

    def get(self, tenant_id: str, name: str, language: str) -> MessageTemplate | None:
        ...

    def upsert(self, template: MessageTemplate) -> None:
        ...

    def replace_all(self, tenant_id: str, templates: list[MessageTemplate]) -> None:
        """Espelha a lista da Meta: grava os que vieram e apaga os que sumiram."""
        ...

    def delete_by_name(self, tenant_id: str, name: str) -> None:
        ...

    def update_status_by_meta_id(self, meta_template_id: str, status: str, reason: str | None) -> bool:
        ...


class TemplateSuggestionRepository(Protocol):
    def list_active(self) -> list[TemplateSuggestion]:
        ...


class MetaTemplateGateway(Protocol):
    def list_templates(self, waba_id: str, access_token: str) -> list[dict]:
        ...

    def create_template(self, waba_id: str, access_token: str, name: str, language: str, category: str,
                        components: list[dict]) -> dict:
        ...

    def delete_template(self, waba_id: str, access_token: str, name: str) -> None:
        ...

    def send_template(self, phone_number_id: str, access_token: str, to: str, name: str, language: str,
                      components: list[dict] | None = None) -> None:
        ...


class TemplateHistory(Protocol):
    def record_sent_template(self, tenant_id: str, to: str, phone_number_id: str, text: str) -> None:
        """Grava no histórico da conversa a mensagem enviada por template."""
        ...


__all__ = [
    "ConnectionProvider",
    "MetaTemplateGateway",
    "NewTemplate",
    "TemplateConnection",
    "TemplateHistory",
    "TemplateRepository",
    "TemplateSuggestionRepository",
]
