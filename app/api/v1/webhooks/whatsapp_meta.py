"""Webhook da WhatsApp Cloud API (Meta) — EDI-133.

Configurado no app Meta da InterasisAI (campos `messages`, `smb_message_echoes` e
`message_template_status_update`). Recebe as mensagens
dos números oficiais de todos os tenants; o tenant é descoberto pelo
`phone_number_id`. A resposta da IA volta pela Graph API (mesmo canal).
"""
import asyncio
import json
import logging
import secrets
import time

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse

from modules.conversation_control.domain.message_origin import ORIGIN_HUMAN
from modules.webhook.whatsapp import processar_mensagem_e_responder, registrar_mensagem_da_empresa
from modules.whatsapp_official.application.official_connection import WhatsAppOfficialUseCase
from modules.whatsapp_official.domain.webhook import (
    extract_delivery_statuses,
    extract_message_echoes,
    extract_text_messages,
    is_valid_signature,
)
from modules.whatsapp_official.infrastructure.fernet_token_cipher import (
    FernetTokenCipher,
    TokenCipherNotConfiguredError,
)
from modules.whatsapp_official.infrastructure.meta_app_config import (
    MetaAppNotConfiguredError,
    load_meta_app_config,
)
from modules.whatsapp_official.infrastructure.meta_graph_gateway import MetaGraphApiGateway
from modules.whatsapp_official.infrastructure.meta_reply_channel import MetaCloudReplyChannel
from modules.whatsapp_official.infrastructure.postgres_official_connection_repository import (
    PostgresOfficialConnectionRepository,
)
from modules.whatsapp_templates.application.button_replies import button_reply_router
from modules.whatsapp_templates.application.templates import WhatsAppTemplatesUseCase
from modules.whatsapp_templates.domain.webhook import (
    ButtonReply,
    extract_button_replies,
    extract_template_status_updates,
)
from modules.whatsapp_templates.infrastructure.adapters import OfficialConnectionProvider
from modules.whatsapp_templates.infrastructure.postgres_template_repository import PostgresTemplateRepository

logger = logging.getLogger("whatsapp_meta_webhook")

router = APIRouter(tags=["Webhooks WhatsApp"])

# A Meta reentrega o mesmo evento se não receber 200 rápido: guarda os ids por 10 min.
DEDUP_TTL_SECONDS = 600
PROCESSED_MESSAGE_IDS: dict[str, float] = {}


def _already_processed(message_id: str) -> bool:
    now = time.time()
    for old_id in [mid for mid, ts in PROCESSED_MESSAGE_IDS.items() if now - ts > DEDUP_TTL_SECONDS]:
        del PROCESSED_MESSAGE_IDS[old_id]
    if message_id in PROCESSED_MESSAGE_IDS:
        return True
    PROCESSED_MESSAGE_IDS[message_id] = now
    return False


async def _handle_button_reply(reply: ButtonReply, tenant_id: str, phone_number_id: str, reply_channel) -> None:
    """EDI-140: um handler registrado (EDI-141/142) pode assumir o clique; senão a IA
    responde como se o contato tivesse digitado o texto do botão (o fluxo grava no histórico)."""
    try:
        handled = await asyncio.to_thread(button_reply_router.dispatch, tenant_id, reply)
    except Exception as exc:
        logger.error(f"[EDI-140] Falha ao despachar clique de botão (tenant {tenant_id}): {exc}")
        handled = False
    if handled:
        return
    await processar_mensagem_e_responder(
        tenant_id=tenant_id,
        sender_phone=reply.sender_phone,
        user_message=reply.text,
        instance_name=f"meta:{phone_number_id}",
        reply_channel=reply_channel,
    )


@router.get("/webhook/whatsapp/meta", response_class=PlainTextResponse, summary="Verificação do webhook pela Meta")
def verify_meta_webhook(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
):
    try:
        expected = load_meta_app_config().webhook_verify_token
    except MetaAppNotConfiguredError:
        expected = ""
    if hub_mode != "subscribe" or not expected or not secrets.compare_digest(hub_verify_token, expected):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token de verificação inválido.")
    return hub_challenge


@router.post("/webhook/whatsapp/meta", summary="Recebe mensagens da WhatsApp Cloud API (Meta)")
async def meta_webhook(request: Request, background_tasks: BackgroundTasks):
    raw_body = await request.body()
    try:
        config = load_meta_app_config()
        cipher = FernetTokenCipher()
    except (MetaAppNotConfiguredError, TokenCipherNotConfiguredError) as exc:
        logger.error(f"[WhatsApp Meta] Webhook sem configuração: {exc}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Webhook não configurado.")

    if not is_valid_signature(config.app_secret, raw_body, request.headers.get("X-Hub-Signature-256")):
        logger.warning("[WhatsApp Meta] Assinatura inválida no webhook")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Assinatura inválida.")

    try:
        payload = json.loads(raw_body)
    except ValueError:
        return {"status": "invalid_json"}

    gateway = MetaGraphApiGateway(config)
    use_case = WhatsAppOfficialUseCase(PostgresOfficialConnectionRepository(), gateway, cipher)

    queued = 0
    for message in extract_text_messages(payload):
        if _already_processed(message.message_id):
            logger.info(f"[WhatsApp Meta] Mensagem duplicada ignorada (ID: {message.message_id})")
            continue
        target = use_case.resolve_inbound(message.phone_number_id)
        if target is None:
            logger.warning(f"[WhatsApp Meta] phone_number_id sem conexão ativa: {message.phone_number_id}")
            continue

        background_tasks.add_task(
            processar_mensagem_e_responder,
            tenant_id=target.tenant_id,
            sender_phone=message.sender_phone,
            user_message=message.text,
            instance_name=f"meta:{target.phone_number_id}",
            reply_channel=MetaCloudReplyChannel(
                gateway, target.phone_number_id, target.access_token, message.message_id
            ),
        )
        queued += 1

    # EDI-140: clique em botão de resposta rápida (template ou mensagem interativa).
    for reply in extract_button_replies(payload):
        if _already_processed(reply.message_id):
            continue
        target = use_case.resolve_inbound(reply.phone_number_id)
        if target is None:
            continue
        background_tasks.add_task(
            _handle_button_reply,
            reply,
            target.tenant_id,
            target.phone_number_id,
            MetaCloudReplyChannel(gateway, target.phone_number_id, target.access_token, reply.message_id),
        )
        queued += 1

    # EDI-141: a Meta aceita o envio e só avisa aqui se entregou; sem isso a falha some.
    for delivery in extract_delivery_statuses(payload):
        line = (
            f"[WhatsApp Meta] Entrega {delivery.status} para {delivery.recipient_phone} "
            f"(número {delivery.phone_number_id}, ID: {delivery.message_id})"
        )
        if delivery.failed:
            logger.error(f"{line} - motivo {delivery.error or 'não informado'}")
        else:
            logger.info(line)

    # EDI-140: aprovação/rejeição/pausa de template.
    status_updates = extract_template_status_updates(payload)
    if status_updates:
        templates_use_case = WhatsAppTemplatesUseCase(
            OfficialConnectionProvider(PostgresOfficialConnectionRepository(), cipher),
            gateway,
            PostgresTemplateRepository(),
        )
        for update in status_updates:
            try:
                if not templates_use_case.apply_status_update(update):
                    logger.info(f"[EDI-140] Status de template desconhecido ignorado: {update.meta_template_id}")
            except Exception as exc:
                logger.error(f"[EDI-140] Falha ao atualizar status do template {update.meta_template_id}: {exc}")

    # EDI-134: resposta pelo app WhatsApp Business (coexistência) = humano assumiu.
    for echo in extract_message_echoes(payload):
        if _already_processed(echo.message_id):
            continue
        target = use_case.resolve_inbound(echo.phone_number_id)
        if target is None:
            continue
        background_tasks.add_task(
            registrar_mensagem_da_empresa,
            tenant_id=target.tenant_id,
            contact_phone=echo.contact_phone,
            text=echo.text,
            instance_name=f"meta:{target.phone_number_id}",
            origin=ORIGIN_HUMAN,
        )

    # Sempre 200 para eventos válidos (status de entrega, echoes etc.), senão a Meta reenvia.
    return {"status": "queued" if queued else "ignored", "queued": queued}
