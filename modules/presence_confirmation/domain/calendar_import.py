"""Leitura de eventos do Google Calendar criados fora da IA (EDI-141) — Domain layer.

Um evento vira agendamento quando tem telefone no título ou na descrição. Nome =
título sem o telefone (e sem separadores); e-mail opcional da descrição.
"""
import re
from dataclasses import dataclass
from datetime import datetime

from modules.presence_confirmation.domain.booking import normalize_whatsapp_phone

_PHONE_RE = re.compile(r"(?:\+?55[\s.-]?)?\(?\d{2}\)?[\s.-]?9?\d{4}[\s.-]?\d{4}")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SEPARATORS = " -–—|:/,;()"


@dataclass(frozen=True)
class CalendarEvent:
    event_id: str
    summary: str
    description: str
    start_at: datetime
    end_at: datetime
    created_at: datetime | None = None
    professional: str | None = None


@dataclass(frozen=True)
class ImportedContact:
    name: str | None
    phone: str
    email: str | None


def strip_phones(text: str | None) -> str:
    return _PHONE_RE.sub(lambda m: "" if normalize_whatsapp_phone(m.group(0)) else m.group(0), text or "")


def extract_contact(event: CalendarEvent) -> ImportedContact | None:
    for text in (event.summary or "", event.description or ""):
        for match in _PHONE_RE.finditer(text):
            phone = normalize_whatsapp_phone(match.group(0))
            if phone:
                name = (event.summary or "").replace(match.group(0), "") if text is event.summary else event.summary
                name = (name or "").strip(_SEPARATORS).strip() or None
                email_match = _EMAIL_RE.search(event.description or "")
                return ImportedContact(name=name, phone=phone, email=email_match.group(0) if email_match else None)
    return None
