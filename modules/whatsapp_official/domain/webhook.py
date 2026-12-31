"""Webhook da Meta (WhatsApp Cloud API, EDI-133) — Domain layer.

Validação da assinatura e extração das mensagens de texto recebidas e dos status
de entrega. Mensagens não-texto são ignoradas aqui. `smb_message_echoes`
(mensagens enviadas pelo app WhatsApp Business na coexistência) são extraídos
à parte: indicam atendimento humano (EDI-134).
"""
import hashlib
import hmac
from dataclasses import dataclass

SIGNATURE_PREFIX = "sha256="


@dataclass(frozen=True)
class InboundTextMessage:
    phone_number_id: str
    sender_phone: str
    text: str
    message_id: str


def is_valid_signature(app_secret: str, raw_body: bytes, signature_header: str | None) -> bool:
    """`X-Hub-Signature-256: sha256=<HMAC-SHA256 do corpo cru com o app secret>`."""
    if not app_secret or not signature_header or not signature_header.startswith(SIGNATURE_PREFIX):
        return False
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header[len(SIGNATURE_PREFIX):])


def extract_text_messages(payload: dict) -> list[InboundTextMessage]:
    messages: list[InboundTextMessage] = []
    if payload.get("object") != "whatsapp_business_account":
        return messages

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            if change.get("field") != "messages":
                continue
            value = change.get("value") or {}
            phone_number_id = (value.get("metadata") or {}).get("phone_number_id")
            if not phone_number_id:
                continue
            for message in value.get("messages") or []:
                text = (message.get("text") or {}).get("body") if message.get("type") == "text" else None
                if not text or not message.get("from") or not message.get("id"):
                    continue
                messages.append(
                    InboundTextMessage(
                        phone_number_id=str(phone_number_id),
                        sender_phone=str(message["from"]),
                        text=text,
                        message_id=str(message["id"]),
                    )
                )
    return messages


@dataclass(frozen=True)
class DeliveryStatus:
    """O que aconteceu com uma mensagem enviada: `sent`, `delivered`, `read` ou `failed`.
    A Meta aceita o envio na hora e só avisa por aqui quando não entrega."""

    phone_number_id: str
    recipient_phone: str
    message_id: str
    status: str
    error: str | None = None

    @property
    def failed(self) -> bool:
        return self.status == "failed"


def _delivery_error(status: dict) -> str | None:
    parts = []
    for error in status.get("errors") or []:
        details = (error.get("error_data") or {}).get("details") or error.get("message") or error.get("title")
        parts.append(f"{error.get('code')}: {details}")
    return "; ".join(parts) or None


def extract_delivery_statuses(payload: dict) -> list[DeliveryStatus]:
    statuses: list[DeliveryStatus] = []
    if payload.get("object") != "whatsapp_business_account":
        return statuses

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            if change.get("field") != "messages":
                continue
            value = change.get("value") or {}
            phone_number_id = (value.get("metadata") or {}).get("phone_number_id")
            for status in value.get("statuses") or []:
                if not phone_number_id or not status.get("id") or not status.get("status"):
                    continue
                statuses.append(
                    DeliveryStatus(
                        phone_number_id=str(phone_number_id),
                        recipient_phone=str(status.get("recipient_id") or ""),
                        message_id=str(status["id"]),
                        status=str(status["status"]),
                        error=_delivery_error(status),
                    )
                )
    return statuses


@dataclass(frozen=True)
class BusinessEcho:
    """Mensagem enviada pelo app WhatsApp Business do cliente (coexistência)."""

    phone_number_id: str
    contact_phone: str
    text: str
    message_id: str


def extract_message_echoes(payload: dict) -> list[BusinessEcho]:
    echoes: list[BusinessEcho] = []
    if payload.get("object") != "whatsapp_business_account":
        return echoes

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            if change.get("field") != "smb_message_echoes":
                continue
            value = change.get("value") or {}
            phone_number_id = (value.get("metadata") or {}).get("phone_number_id")
            if not phone_number_id:
                continue
            for echo in value.get("message_echoes") or []:
                if not echo.get("to") or not echo.get("id"):
                    continue
                # Mídia também conta como resposta humana; só texto vira contexto.
                text = (echo.get("text") or {}).get("body") if echo.get("type") == "text" else ""
                echoes.append(
                    BusinessEcho(
                        phone_number_id=str(phone_number_id),
                        contact_phone=str(echo["to"]),
                        text=text or "",
                        message_id=str(echo["id"]),
                    )
                )
    return echoes
