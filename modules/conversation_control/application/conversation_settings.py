"""Configurações de conversa do tenant — admin e portal do cliente (EDI-134)."""
from datetime import datetime, timezone

from modules.conversation_control.application.ports import (
    ConversationSettingsRepository,
    PausedContactRepository,
    TenantNotFoundError,
)
from modules.conversation_control.domain.paused_contact import PausedContact
from modules.conversation_control.domain.settings import CLIENT_EDITABLE_FIELDS, ConversationSettings


class FieldNotEditableError(Exception):
    def __init__(self, fields: list[str]):
        super().__init__("Campo não pode ser alterado pelo cliente.")
        self.fields = fields


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ConversationSettingsUseCase:
    def __init__(self, settings_repository: ConversationSettingsRepository, paused_contacts: PausedContactRepository):
        self._settings = settings_repository
        self._paused_contacts = paused_contacts

    def get(self, tenant_id: str) -> ConversationSettings:
        settings = self._settings.get(tenant_id)
        if settings is None:
            raise TenantNotFoundError(tenant_id)
        return settings

    def update(self, tenant_id: str, changes: dict) -> ConversationSettings:
        updated = self.get(tenant_id).with_changes(changes)
        self._settings.save(tenant_id, updated)
        return updated

    def update_by_client(self, tenant_id: str, changes: dict) -> ConversationSettings:
        forbidden = sorted(name for name in changes if name not in CLIENT_EDITABLE_FIELDS)
        if forbidden:
            raise FieldNotEditableError(forbidden)
        return self.update(tenant_id, changes)

    def list_paused_contacts(self, tenant_id: str) -> list[PausedContact]:
        self.get(tenant_id)
        return self._paused_contacts.list_active(tenant_id, _utcnow())

    def reactivate_contact(self, tenant_id: str, phone: str) -> bool:
        self.get(tenant_id)
        return self._paused_contacts.delete(tenant_id, phone)
