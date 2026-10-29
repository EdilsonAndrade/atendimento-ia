"""Conexão do WhatsApp via QR pelo portal do cliente (EDI-131).

`tenant_id` e instância vêm sempre do token — o front não informa nenhum dos dois.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.client_auth import get_current_client
from app.schemas.client_portal import WhatsAppQrCodeResponse, WhatsAppQrStatusResponse
from modules.client_portal.application.auth import ClientPrincipal
from modules.client_portal.application.ports import WhatsAppGatewayError
from modules.client_portal.application.whatsapp_qr import QrCodeResult, WhatsAppQrUseCase
from modules.client_portal.infrastructure.evolution_gateway import EvolutionWhatsAppGateway
from modules.client_portal.infrastructure.postgres_tenant_instance_repository import (
    PostgresTenantInstanceRepository,
)
from modules.observability.interface.logger_factory import get_logger

logger = logging.getLogger("client_whatsapp_qr")

router = APIRouter(prefix="/client/whatsapp-qr", tags=["Portal do Cliente - WhatsApp (QR)"])


def get_use_case() -> WhatsAppQrUseCase:
    return WhatsAppQrUseCase(PostgresTenantInstanceRepository(), EvolutionWhatsAppGateway())


def _gateway_unavailable(principal: ClientPrincipal, exc: Exception, method: str) -> HTTPException:
    logger.error(f"[EDI-131] Evolution API falhou em {method}: {exc}")
    get_logger(tenant_id=principal.tenant_id, tenant_name=principal.tenant_id, agent="client_whatsapp_qr").error(
        message=f"Evolution API failure on client portal: {exc}",
        method=f"app.api.v1.endpoints.client_whatsapp_qr.{method}",
        line=0,
        thread_id="system",
        extra={"error": str(exc)},
    )
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="O serviço do WhatsApp não respondeu. Tente novamente em instantes.",
    )


def get_qr_client(principal: ClientPrincipal = Depends(get_current_client)) -> ClientPrincipal:
    """403 quando o admin não liberou o QR Code para o tenant (`tenants.portal_whatsapp_qr_enabled`)."""
    if not principal.user.tenant_whatsapp_qr_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Conexão por QR Code não está disponível para este cliente."
        )
    return principal


def _to_qr_response(result: QrCodeResult) -> WhatsAppQrCodeResponse:
    return WhatsAppQrCodeResponse(
        instance_name=result.instance_name, state=result.state, qrcode_base64=result.qrcode_base64
    )


@router.get("/status", response_model=WhatsAppQrStatusResponse)
def get_status(
    principal: ClientPrincipal = Depends(get_qr_client),
    use_case: WhatsAppQrUseCase = Depends(get_use_case),
):
    try:
        instance_name, instance_status = use_case.status(principal.tenant_id)
    except WhatsAppGatewayError as exc:
        raise _gateway_unavailable(principal, exc, "get_status")
    return WhatsAppQrStatusResponse(
        instance_name=instance_name,
        state=instance_status.state,
        phone_number=instance_status.phone_number,
        profile_name=instance_status.profile_name,
    )


@router.post("/connect", response_model=WhatsAppQrCodeResponse)
def connect(
    principal: ClientPrincipal = Depends(get_qr_client),
    use_case: WhatsAppQrUseCase = Depends(get_use_case),
):
    try:
        return _to_qr_response(use_case.connect(principal.tenant_id))
    except WhatsAppGatewayError as exc:
        raise _gateway_unavailable(principal, exc, "connect")


@router.get("/qrcode", response_model=WhatsAppQrCodeResponse)
def get_qrcode(
    principal: ClientPrincipal = Depends(get_qr_client),
    use_case: WhatsAppQrUseCase = Depends(get_use_case),
):
    """Polling do front (a cada 5s enquanto `state = connecting`)."""
    try:
        return _to_qr_response(use_case.qrcode(principal.tenant_id))
    except WhatsAppGatewayError as exc:
        raise _gateway_unavailable(principal, exc, "get_qrcode")


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    principal: ClientPrincipal = Depends(get_qr_client),
    use_case: WhatsAppQrUseCase = Depends(get_use_case),
):
    try:
        if not use_case.logout(principal.tenant_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nenhum WhatsApp conectado.")
    except WhatsAppGatewayError as exc:
        raise _gateway_unavailable(principal, exc, "logout")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
