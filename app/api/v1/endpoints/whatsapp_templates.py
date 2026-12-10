"""Templates de mensagem do WhatsApp Oficial (EDI-140).

- Portal do cliente (`tenant_id` do token): `/client/whatsapp-official/templates`
  e `/client/whatsapp-official/template-suggestions`.
- Admin (`X-Admin-Key`, chamado pelo servidor Next): `/tenants/{tenant_id}/whatsapp-templates`
  e `/whatsapp-template-suggestions`.
"""
import logging
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.admin_api_key import verificar_admin_api_key
from app.core.client_auth import get_current_client
from app.schemas.whatsapp_templates import (
    TemplateCreateRequest,
    TemplateListResponse,
    TemplateResponse,
    TemplateSuggestionResponse,
)
from modules.client_portal.application.auth import ClientPrincipal
from modules.whatsapp_official.application.official_connection import NotConnectedError
from modules.whatsapp_official.application.ports import MetaRequestError, MetaUnavailableError
from modules.whatsapp_official.infrastructure.fernet_token_cipher import TokenCipherNotConfiguredError
from modules.whatsapp_official.infrastructure.meta_app_config import MetaAppNotConfiguredError
from modules.whatsapp_templates import composition
from modules.whatsapp_templates.application.templates import (
    ListTemplateSuggestionsUseCase,
    TemplateAlreadyExistsError,
    WhatsAppTemplatesUseCase,
)
from modules.whatsapp_templates.domain.template import InvalidTemplateError

logger = logging.getLogger("whatsapp_templates")

client_router = APIRouter(prefix="/client/whatsapp-official", tags=["Portal do Cliente - WhatsApp Oficial"])
admin_router = APIRouter(
    prefix="/tenants/{tenant_id}/whatsapp-templates",
    tags=["WhatsApp Oficial - Templates (admin)"],
    dependencies=[Depends(verificar_admin_api_key)],
)
admin_suggestions_router = APIRouter(
    prefix="/whatsapp-template-suggestions",
    tags=["WhatsApp Oficial - Templates (admin)"],
    dependencies=[Depends(verificar_admin_api_key)],
)

_NOT_CONFIGURED = "WhatsApp Oficial indisponível no momento. Fale com o suporte."


def get_templates_use_case() -> WhatsAppTemplatesUseCase:
    try:
        return composition.templates_use_case()
    except (MetaAppNotConfiguredError, TokenCipherNotConfiguredError) as exc:
        logger.error(f"[EDI-140] {exc}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_NOT_CONFIGURED)


def get_suggestions_use_case() -> ListTemplateSuggestionsUseCase:
    return composition.suggestions_use_case()


@contextmanager
def _http_errors(tenant_id: str, action: str):
    try:
        yield
    except NotConnectedError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nenhum WhatsApp Oficial conectado.")
    except InvalidTemplateError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except TemplateAlreadyExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Já existe um template com este nome e idioma."
        )
    except MetaRequestError as exc:
        logger.warning(f"[EDI-140] Meta recusou {action} (tenant {tenant_id}): {exc}")
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"A Meta recusou: {exc}")
    except MetaUnavailableError as exc:
        logger.error(f"[EDI-140] Meta indisponível em {action} (tenant {tenant_id}): {exc}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="A Meta não respondeu. Tente novamente em instantes."
        )


def _list(tenant_id: str, use_case: WhatsAppTemplatesUseCase) -> TemplateListResponse:
    with _http_errors(tenant_id, "list"):
        templates, synced = use_case.list(tenant_id)
    return TemplateListResponse(templates=[TemplateResponse.from_template(t) for t in templates], synced=synced)


def _create(tenant_id: str, body: TemplateCreateRequest, use_case: WhatsAppTemplatesUseCase) -> TemplateResponse:
    with _http_errors(tenant_id, "create"):
        return TemplateResponse.from_template(use_case.create(tenant_id, body.to_domain()))


def _delete(tenant_id: str, name: str, use_case: WhatsAppTemplatesUseCase) -> Response:
    with _http_errors(tenant_id, "delete"):
        use_case.delete(tenant_id, name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _suggestions(use_case: ListTemplateSuggestionsUseCase) -> list[TemplateSuggestionResponse]:
    return [TemplateSuggestionResponse.from_suggestion(s) for s in use_case.execute()]


# ------------------------------------------------------------------ portal


@client_router.get("/templates", response_model=TemplateListResponse)
def client_list_templates(
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: WhatsAppTemplatesUseCase = Depends(get_templates_use_case),
):
    return _list(principal.tenant_id, use_case)


@client_router.post("/templates", response_model=TemplateResponse, status_code=status.HTTP_201_CREATED)
def client_create_template(
    body: TemplateCreateRequest,
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: WhatsAppTemplatesUseCase = Depends(get_templates_use_case),
):
    return _create(principal.tenant_id, body, use_case)


@client_router.delete("/templates/{name}", status_code=status.HTTP_204_NO_CONTENT)
def client_delete_template(
    name: str,
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: WhatsAppTemplatesUseCase = Depends(get_templates_use_case),
):
    return _delete(principal.tenant_id, name, use_case)


@client_router.get("/template-suggestions", response_model=list[TemplateSuggestionResponse])
def client_list_suggestions(
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: ListTemplateSuggestionsUseCase = Depends(get_suggestions_use_case),
):
    return _suggestions(use_case)


# ------------------------------------------------------------------- admin


@admin_router.get("", response_model=TemplateListResponse)
def admin_list_templates(tenant_id: str, use_case: WhatsAppTemplatesUseCase = Depends(get_templates_use_case)):
    return _list(tenant_id, use_case)


@admin_router.post("", response_model=TemplateResponse, status_code=status.HTTP_201_CREATED)
def admin_create_template(
    tenant_id: str, body: TemplateCreateRequest, use_case: WhatsAppTemplatesUseCase = Depends(get_templates_use_case)
):
    return _create(tenant_id, body, use_case)


@admin_router.delete("/{name}", status_code=status.HTTP_204_NO_CONTENT)
def admin_delete_template(
    tenant_id: str, name: str, use_case: WhatsAppTemplatesUseCase = Depends(get_templates_use_case)
):
    return _delete(tenant_id, name, use_case)


@admin_suggestions_router.get("", response_model=list[TemplateSuggestionResponse])
def admin_list_suggestions(use_case: ListTemplateSuggestionsUseCase = Depends(get_suggestions_use_case)):
    return _suggestions(use_case)
