"""Adapters de conexão oficial e histórico para os templates (EDI-140) — Infrastructure layer."""
from modules.whatsapp_official.application.official_connection import NotConnectedError
from modules.whatsapp_official.application.ports import OfficialConnectionRepository, TokenCipher
from modules.whatsapp_templates.application.ports import TemplateConnection


class OfficialConnectionProvider:
    """Conexão do EDI-133 (`tenant_whatsapp_connections`) com o token já decifrado."""

    def __init__(self, repository: OfficialConnectionRepository, cipher: TokenCipher):
        self._repository = repository
        self._cipher = cipher

    def for_tenant(self, tenant_id: str) -> TemplateConnection:
        connection = self._repository.get_by_tenant(tenant_id)
        if connection is None or not connection.is_connected or not connection.access_token_encrypted:
            raise NotConnectedError()
        return TemplateConnection(
            tenant_id=tenant_id,
            waba_id=connection.waba_id,
            phone_number_id=connection.phone_number_id,
            access_token=self._cipher.decrypt(connection.access_token_encrypted),
        )


class ConversationTemplateHistory:
    """Grava o template enviado na conversa do contato (mesma thread do atendimento)."""

    def record_sent_template(self, tenant_id: str, to: str, phone_number_id: str, text: str) -> None:
        # Import tardio: o módulo do webhook carrega o grafo da IA.
        from modules.webhook.whatsapp import _resolve_conversation, conversation_guard_use_case

        conversation = _resolve_conversation(tenant_id, to, f"meta:{phone_number_id}")
        conversation_guard_use_case.record_template_message(conversation, text)
