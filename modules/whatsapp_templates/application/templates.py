"""Gestão dos templates do WhatsApp Oficial de um tenant (EDI-140) — Application layer.

A Meta é a fonte da verdade; a tabela local é um espelho com o status de aprovação,
usado quando a Meta não responde e pelo envio (só template aprovado sai).
"""
import logging

from modules.whatsapp_official.application.ports import MetaRequestError, MetaUnavailableError
from modules.whatsapp_templates.application.ports import (
    ConnectionProvider,
    MetaTemplateGateway,
    TemplateRepository,
    TemplateSuggestionRepository,
)
from modules.whatsapp_templates.domain.template import (
    STATUS_PENDING,
    MessageTemplate,
    NewTemplate,
    TemplateSuggestion,
    from_meta,
    to_meta_components,
    validate_new_template,
)
from modules.whatsapp_templates.domain.webhook import TemplateStatusUpdate

logger = logging.getLogger("whatsapp_templates")


class TemplateAlreadyExistsError(Exception):
    pass


class WhatsAppTemplatesUseCase:
    def __init__(
        self,
        connections: ConnectionProvider,
        gateway: MetaTemplateGateway,
        templates: TemplateRepository,
    ):
        self._connections = connections
        self._gateway = gateway
        self._templates = templates

    def list(self, tenant_id: str) -> tuple[list[MessageTemplate], bool]:
        """Devolve `(templates, synced)`. Sem resposta da Meta, devolve o espelho local."""
        connection = self._connections.for_tenant(tenant_id)
        try:
            raw = self._gateway.list_templates(connection.waba_id, connection.access_token)
        except (MetaRequestError, MetaUnavailableError) as exc:
            logger.warning(f"[EDI-140] Lista de templates da Meta indisponível (tenant {tenant_id}): {exc}")
            return self._templates.list_by_tenant(tenant_id), False
        self._templates.replace_all(tenant_id, [from_meta(tenant_id, item) for item in raw])
        return self._templates.list_by_tenant(tenant_id), True

    def create(self, tenant_id: str, new_template: NewTemplate) -> MessageTemplate:
        template = validate_new_template(new_template)
        connection = self._connections.for_tenant(tenant_id)
        if self._templates.get(tenant_id, template.name, template.language) is not None:
            raise TemplateAlreadyExistsError()

        result = self._gateway.create_template(
            connection.waba_id,
            connection.access_token,
            template.name,
            template.language,
            template.category,
            to_meta_components(template),
        )
        saved = MessageTemplate(
            tenant_id=tenant_id,
            name=template.name,
            language=template.language,
            category=(result.get("category") or template.category).upper(),
            status=(result.get("status") or STATUS_PENDING).upper(),
            body=template.body,
            examples=template.examples,
            buttons=template.buttons,
            meta_template_id=str(result["id"]) if result.get("id") else None,
        )
        self._templates.upsert(saved)
        return self._templates.get(tenant_id, saved.name, saved.language) or saved

    def delete(self, tenant_id: str, name: str) -> None:
        connection = self._connections.for_tenant(tenant_id)
        self._gateway.delete_template(connection.waba_id, connection.access_token, name)
        self._templates.delete_by_name(tenant_id, name)

    def apply_status_update(self, update: TemplateStatusUpdate) -> bool:
        """Webhook da Meta. Template desconhecido (criado fora daqui e nunca listado) é ignorado."""
        return self._templates.update_status_by_meta_id(update.meta_template_id, update.status, update.reason)


class ListTemplateSuggestionsUseCase:
    """Modelos sugeridos (texto no banco, semeado por migration) para pré-preencher o formulário."""

    def __init__(self, suggestions: TemplateSuggestionRepository):
        self._suggestions = suggestions

    def execute(self) -> list[TemplateSuggestion]:
        return self._suggestions.list_active()
