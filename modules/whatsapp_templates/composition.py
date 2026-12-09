"""Montagem dos use cases de templates com os adapters reais (EDI-140).

Levanta `MetaAppNotConfiguredError` / `TokenCipherNotConfiguredError` se o
ambiente não tem o app da Meta configurado — quem chama decide como responder.
"""
from modules.whatsapp_official.infrastructure.fernet_token_cipher import FernetTokenCipher
from modules.whatsapp_official.infrastructure.meta_app_config import load_meta_app_config
from modules.whatsapp_official.infrastructure.meta_graph_gateway import MetaGraphApiGateway
from modules.whatsapp_official.infrastructure.postgres_official_connection_repository import (
    PostgresOfficialConnectionRepository,
)
from modules.whatsapp_templates.application.send_template import SendTemplateUseCase
from modules.whatsapp_templates.application.templates import (
    ListTemplateSuggestionsUseCase,
    WhatsAppTemplatesUseCase,
)
from modules.whatsapp_templates.infrastructure.adapters import (
    ConversationTemplateHistory,
    OfficialConnectionProvider,
)
from modules.whatsapp_templates.infrastructure.postgres_template_repository import (
    PostgresTemplateRepository,
    PostgresTemplateSuggestionRepository,
)


def _connections() -> OfficialConnectionProvider:
    return OfficialConnectionProvider(PostgresOfficialConnectionRepository(), FernetTokenCipher())


def templates_use_case() -> WhatsAppTemplatesUseCase:
    return WhatsAppTemplatesUseCase(
        _connections(),
        MetaGraphApiGateway(load_meta_app_config()),
        PostgresTemplateRepository(),
    )


def suggestions_use_case() -> ListTemplateSuggestionsUseCase:
    return ListTemplateSuggestionsUseCase(PostgresTemplateSuggestionRepository())


def send_template_use_case() -> SendTemplateUseCase:
    return SendTemplateUseCase(
        _connections(),
        MetaGraphApiGateway(load_meta_app_config()),
        PostgresTemplateRepository(),
        ConversationTemplateHistory(),
    )
