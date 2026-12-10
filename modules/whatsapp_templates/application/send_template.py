"""Envio de mensagem por template (EDI-140) — Application layer.

Serviço interno usado pelos lembretes/confirmações (EDI-141) e encaixe (EDI-142).
Fora da janela de 24h esta é a única forma de iniciar conversa; a Meta cobra por
mensagem entregue no cartão da empresa.
"""
import logging

from modules.whatsapp_templates.application.ports import (
    ConnectionProvider,
    MetaTemplateGateway,
    TemplateHistory,
    TemplateRepository,
)
from modules.whatsapp_templates.domain.template import render_body, to_send_components

logger = logging.getLogger("whatsapp_templates")


class TemplateNotApprovedError(Exception):
    """Template inexistente no espelho local ou ainda não aprovado pela Meta."""


class SendTemplateUseCase:
    def __init__(
        self,
        connections: ConnectionProvider,
        gateway: MetaTemplateGateway,
        templates: TemplateRepository,
        history: TemplateHistory,
    ):
        self._connections = connections
        self._gateway = gateway
        self._templates = templates
        self._history = history

    def execute(
        self,
        tenant_id: str,
        to: str,
        template_name: str,
        language: str,
        params: list[str] | None = None,
        button_payloads: list[str] | None = None,
    ) -> None:
        params = [str(value) for value in (params or [])]
        connection = self._connections.for_tenant(tenant_id)
        template = self._templates.get(tenant_id, template_name, language)
        if template is None or not template.is_approved:
            raise TemplateNotApprovedError(f"Template {template_name} ({language}) não está aprovado.")

        self._gateway.send_template(
            connection.phone_number_id,
            connection.access_token,
            to,
            template_name,
            language,
            to_send_components(params, button_payloads),
        )
        try:
            self._history.record_sent_template(
                tenant_id, to, connection.phone_number_id, render_body(template.body, params)
            )
        except Exception as exc:  # o envio já aconteceu: falha no histórico não pode virar erro
            logger.error(f"[EDI-140] Template enviado mas não gravado no histórico (tenant {tenant_id}): {exc}")
