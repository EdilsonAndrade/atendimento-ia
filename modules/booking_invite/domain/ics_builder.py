"""Geração de convite iCalendar (RFC 5545) — Domain layer, sem I/O.

Gerado à mão (sem dependência nova): é um texto pequeno e o que importa para
Gmail/Outlook/Apple reconhecerem o convite é METHOD + UID + SEQUENCE + ORGANIZER +
ATTENDEE, com CRLF, escape de texto e dobra de linha em 75 octetos.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

METHOD_REQUEST = "REQUEST"
METHOD_CANCEL = "CANCEL"

_PRODID = "-//InterasisAI//Agendamento//PT-BR"


@dataclass(frozen=True)
class InviteEvent:
    uid: str
    start: datetime  # timezone-aware
    end: datetime  # timezone-aware
    summary: str
    organizer_email: str
    organizer_name: str
    attendee_email: str
    attendee_name: Optional[str] = None
    description: str = ""
    location: str = ""
    sequence: int = 0


def _escape_text(value: str) -> str:
    return (
        (value or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _escape_param(value: str) -> str:
    # Valores de parâmetro (CN=...) não aceitam aspas duplas; entre aspas aceitam ; , :
    return '"' + (value or "").replace('"', "'") + '"'


def _fold(line: str) -> str:
    """Dobra linhas > 75 octetos (RFC 5545 §3.1) sem quebrar caractere UTF-8."""
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    parts = []
    current = b""
    limit = 75
    for ch in line:
        b = ch.encode("utf-8")
        if len(current) + len(b) > limit:
            parts.append(current.decode("utf-8"))
            current = b""
            limit = 74  # linhas de continuação começam com 1 espaço
        current += b
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def _utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("InviteEvent exige datetimes com timezone")
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_ics(event: InviteEvent, method: str, now: Optional[datetime] = None) -> str:
    if method not in (METHOD_REQUEST, METHOD_CANCEL):
        raise ValueError(f"method inválido: {method!r}")

    stamp = _utc(now or datetime.now(timezone.utc))
    attendee_cn = event.attendee_name or event.attendee_email
    status = "CANCELLED" if method == METHOD_CANCEL else "CONFIRMED"

    lines = [
        "BEGIN:VCALENDAR",
        f"PRODID:{_PRODID}",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:{event.uid}",
        f"SEQUENCE:{event.sequence}",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{_utc(event.start)}",
        f"DTEND:{_utc(event.end)}",
        f"SUMMARY:{_escape_text(event.summary)}",
    ]
    if event.description:
        lines.append(f"DESCRIPTION:{_escape_text(event.description)}")
    if event.location:
        lines.append(f"LOCATION:{_escape_text(event.location)}")
    lines += [
        f"ORGANIZER;CN={_escape_param(event.organizer_name)}:mailto:{event.organizer_email}",
        (
            f"ATTENDEE;CN={_escape_param(attendee_cn)};ROLE=REQ-PARTICIPANT;"
            f"PARTSTAT=NEEDS-ACTION;RSVP=FALSE:mailto:{event.attendee_email}"
        ),
        f"STATUS:{status}",
        "TRANSP:OPAQUE",
    ]
    if method == METHOD_REQUEST:
        lines += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "DESCRIPTION:Lembrete",
            "TRIGGER:-PT1H",
            "END:VALARM",
        ]
    lines += ["END:VEVENT", "END:VCALENDAR"]

    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
