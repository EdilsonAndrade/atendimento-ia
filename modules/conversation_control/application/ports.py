"""Ports (Protocols) do módulo conversation_control (EDI-134) — Application layer."""
from datetime import datetime
from typing import Protocol

from modules.conversation_control.domain.paused_contact import PausedContact
from modules.conversation_control.domain.settings import ConversationSettings
from modules.conversation_history.domain.conversation_message import ConversationMessage


class TenantNotFoundError(Exception):
    pass


class ConversationSettingsRepository(Protocol):
    def get(self, tenant_id: str) -> ConversationSettings | None:
        """None quando o tenant não existe."""
        ...

    def save(self, tenant_id: str, settings: ConversationSettings) -> None:
        ...


class PausedContactRepository(Protocol):
    def get(self, tenant_id: str, phone: str) -> PausedContact | None:
        ...

    def upsert(self, tenant_id: str, phone: str, reason: str, paused_until: datetime | None) -> None:
        ...

    def list_active(self, tenant_id: str, now: datetime) -> list[PausedContact]:
        ...

    def delete(self, tenant_id: str, phone: str, reason: str | None = None) -> bool:
        """Apaga o registro (só se for desse `reason`, quando informado)."""
        ...


class ConversationLog(Protocol):
    """Subconjunto do repositório de `conversation_messages` usado aqui."""

    def save_message(self, message: ConversationMessage, pending_context: bool = False) -> datetime:
        ...

    def claim_pending_context(self, tenant_id: str, base_thread_id: str) -> list[ConversationMessage]:
        ...

    def count_since(self, tenant_id: str, base_thread_id: str, source: str, since: datetime) -> int:
        ...

    def exists_with_content_since(
        self, tenant_id: str, base_thread_id: str, source: str, content: str, since: datetime
    ) -> bool:
        ...


class PauseNotifier(Protocol):
    def notify_anti_loop(self, tenant_id: str, phone: str, replies: int, settings: ConversationSettings) -> None:
        """Nunca lança."""
        ...
