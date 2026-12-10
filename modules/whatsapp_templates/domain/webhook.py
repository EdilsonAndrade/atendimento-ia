"""Eventos do webhook da Meta ligados a templates (EDI-140) — Domain layer.

- `message_template_status_update`: aprovação, rejeição, pausa… de um template.
- Cliques em botão: `type=button` (resposta rápida de template) e
  `type=interactive` com `button_reply` (mensagem interativa).
"""
from dataclasses import dataclass

from modules.whatsapp_templates.domain.template import normalize_reason


@dataclass(frozen=True)
class TemplateStatusUpdate:
    meta_template_id: str
    name: str | None
    language: str | None
    status: str
    reason: str | None


@dataclass(frozen=True)
class ButtonReply:
    phone_number_id: str
    sender_phone: str
    message_id: str
    text: str
    payload: str | None
    context_message_id: str | None


def _changes(payload: dict, field: str):
    if payload.get("object") != "whatsapp_business_account":
        return
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            if change.get("field") == field:
                yield change.get("value") or {}


def extract_template_status_updates(payload: dict) -> list[TemplateStatusUpdate]:
    updates: list[TemplateStatusUpdate] = []
    for value in _changes(payload, "message_template_status_update"):
        template_id = value.get("message_template_id")
        event = value.get("event")
        if not template_id or not event:
            continue
        updates.append(
            TemplateStatusUpdate(
                meta_template_id=str(template_id),
                name=value.get("message_template_name"),
                language=value.get("message_template_language"),
                status=str(event).upper(),
                reason=normalize_reason(value.get("reason")),
            )
        )
    return updates


def extract_button_replies(payload: dict) -> list[ButtonReply]:
    replies: list[ButtonReply] = []
    for value in _changes(payload, "messages"):
        phone_number_id = (value.get("metadata") or {}).get("phone_number_id")
        if not phone_number_id:
            continue
        for message in value.get("messages") or []:
            text, reply_payload = None, None
            if message.get("type") == "button":
                button = message.get("button") or {}
                text, reply_payload = button.get("text"), button.get("payload")
            elif message.get("type") == "interactive":
                reply = (message.get("interactive") or {}).get("button_reply") or {}
                text, reply_payload = reply.get("title"), reply.get("id")
            if not text or not message.get("from") or not message.get("id"):
                continue
            replies.append(
                ButtonReply(
                    phone_number_id=str(phone_number_id),
                    sender_phone=str(message["from"]),
                    message_id=str(message["id"]),
                    text=str(text),
                    payload=str(reply_payload) if reply_payload else None,
                    context_message_id=(message.get("context") or {}).get("id"),
                )
            )
    return replies
