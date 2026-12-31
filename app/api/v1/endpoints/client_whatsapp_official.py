"""WhatsApp Oficial (Meta Cloud API) pelo portal do cliente (EDI-133).

O front abre a janela da Meta (Embedded Signup) e envia aqui o `code` e os ids
recebidos. `tenant_id` vem sempre do token do portal.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.client_auth import get_current_client
from app.schemas.whatsapp_official import (
    WhatsAppOfficialConfigResponse,
    WhatsAppOfficialConnectRequest,
    WhatsAppOfficialConnectResponse,
    WhatsAppOfficialStatusResponse,
    WhatsAppOfficialTestMessageRequest,
)
from modules.client_portal.application.auth import ClientPrincipal
from modules.observability.interface.logger_factory import get_logger
from modules.whatsapp_official.application.official_connection import (
    AlreadyConnectedError,
    NoApprovedTemplateError,
    NotConnectedError,
    PhoneNumberInUseError,
    WhatsAppOfficialUseCase,
)
from modules.whatsapp_official.application.ports import (
    MetaInvalidCodeError,
    MetaRequestError,
    MetaUnavailableError,
)
from modules.whatsapp_official.infrastructure.fernet_token_cipher import (
    FernetTokenCipher,
    TokenCipherNotConfiguredError,
)
from modules.whatsapp_official.infrastructure.meta_app_config import (
    MetaAppConfig,
    MetaAppNotConfiguredError,
    load_meta_app_config,
)
from modules.whatsapp_official.infrastructure.meta_graph_gateway import MetaGraphApiGateway
from modules.whatsapp_official.infrastructure.postgres_official_connection_repository import (
    PostgresOfficialConnectionRepository,
)
from modules.whatsapp_templates.infrastructure.postgres_template_repository import PostgresTemplateRepository

logger = logging.getLogger("client_whatsapp_official")

router = APIRouter(prefix="/client/whatsapp-official", tags=["Portal do Cliente - WhatsApp Oficial"])

_NOT_CONFIGURED = "WhatsApp Oficial indisponível no momento. Fale com o suporte."
_META_UNAVAILABLE = "A Meta não respondeu. Tente novamente em instantes."


def get_meta_app_config() -> MetaAppConfig:
    try:
        return load_meta_app_config()
    except MetaAppNotConfiguredError as exc:
        logger.error(f"[EDI-133] {exc}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_NOT_CONFIGURED)


def get_use_case(config: MetaAppConfig = Depends(get_meta_app_config)) -> WhatsAppOfficialUseCase:
    try:
        cipher = FernetTokenCipher()
    except TokenCipherNotConfiguredError as exc:
        logger.error(f"[EDI-133] {exc}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_NOT_CONFIGURED)
    return WhatsAppOfficialUseCase(
        PostgresOfficialConnectionRepository(), MetaGraphApiGateway(config), cipher,
        templates=PostgresTemplateRepository(),
    )


def _log_meta_failure(principal: ClientPrincipal, exc: Exception, method: str) -> None:
    logger.error(f"[EDI-133] Graph API falhou em {method}: {exc}")
    get_logger(tenant_id=principal.tenant_id, tenant_name=principal.tenant_id, agent="client_whatsapp_official").error(
        message=f"Meta Graph API failure on client portal: {exc}",
        method=f"app.api.v1.endpoints.client_whatsapp_official.{method}",
        line=0,
        thread_id="system",
        extra={"error": str(exc)},
    )


@router.get("/config", response_model=WhatsAppOfficialConfigResponse)
def get_config(
    principal: ClientPrincipal = Depends(get_current_client),
    config: MetaAppConfig = Depends(get_meta_app_config),
):
    """Dados públicos para inicializar o SDK do Facebook no front."""
    return WhatsAppOfficialConfigResponse(
        app_id=config.app_id, config_id=config.config_id, graph_api_version=config.graph_api_version
    )


@router.get("/status", response_model=WhatsAppOfficialStatusResponse)
def get_status(
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: WhatsAppOfficialUseCase = Depends(get_use_case),
):
    result = use_case.status(principal.tenant_id)
    return WhatsAppOfficialStatusResponse(**result.__dict__)


@router.post("/connect", response_model=WhatsAppOfficialConnectResponse)
def connect(
    body: WhatsAppOfficialConnectRequest,
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: WhatsAppOfficialUseCase = Depends(get_use_case),
):
    """Chamado logo após a janela da Meta — o `code` expira em ~30s."""
    try:
        connection = use_case.connect(
            principal.tenant_id, body.code, body.waba_id, body.phone_number_id, body.onboarding_type
        )
    except AlreadyConnectedError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Este tenant já possui um WhatsApp Oficial conectado."
        )
    except PhoneNumberInUseError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Este número já está conectado em outra conta.")
    except MetaInvalidCodeError as exc:
        _log_meta_failure(principal, exc, "connect")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código da Meta inválido ou expirado. Tente conectar novamente.",
        )
    except MetaRequestError as exc:
        _log_meta_failure(principal, exc, "connect")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"A Meta recusou a conexão: {exc}")
    except MetaUnavailableError as exc:
        _log_meta_failure(principal, exc, "connect")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_META_UNAVAILABLE)
    return WhatsAppOfficialConnectResponse(
        display_phone_number=connection.display_phone_number, verified_name=connection.verified_name
    )


@router.post("/test-message", status_code=status.HTTP_202_ACCEPTED)
def send_test_message(
    body: WhatsAppOfficialTestMessageRequest,
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: WhatsAppOfficialUseCase = Depends(get_use_case),
):
    """Envia um template aprovado do tenant para validar a conexão."""
    try:
        use_case.send_test_message(principal.tenant_id, body.to)
    except NotConnectedError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nenhum WhatsApp Oficial conectado.")
    except NoApprovedTemplateError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Para enviar o teste, crie um template de mensagem e aguarde a aprovação da Meta.",
        )
    except MetaRequestError as exc:
        _log_meta_failure(principal, exc, "send_test_message")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"A Meta recusou o envio: {exc}")
    except MetaUnavailableError as exc:
        _log_meta_failure(principal, exc, "send_test_message")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_META_UNAVAILABLE)
    return {"status": "sent"}


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def disconnect(
    principal: ClientPrincipal = Depends(get_current_client),
    use_case: WhatsAppOfficialUseCase = Depends(get_use_case),
):
    try:
        failures = use_case.disconnect(principal.tenant_id)
    except NotConnectedError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nenhum WhatsApp Oficial conectado.")
    for failure in failures:
        _log_meta_failure(principal, Exception(failure), "disconnect")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
