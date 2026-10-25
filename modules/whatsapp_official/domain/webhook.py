"""Webhook da Meta (WhatsApp Cloud API, EDI-133) — Domain layer.

Validação da assinatura e extração das mensagens de texto recebidas. Status de
entrega, `smb_message_echoes` (mensagens enviadas pelo app/WhatsApp Web na
coexistência) e mensagens não-texto são ignorados aqui.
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
