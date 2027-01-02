"""Diz à IA que o horário do contato foi liberado por falta de confirmação (EDI-141) — Application layer.

Vem do banco, e não do histórico: numa conversa nova, o corte do histórico do grafo
começa na primeira mensagem do cliente e descarta o lembrete e o aviso enviados antes.
"""
from datetime import datetime, timedelta

from modules.presence_confirmation.application.ports import (
    BookingRepository,
    PresenceSettingsRepository,
    TextProvider,
)
from modules.presence_confirmation.application.texts import booking_values, render
from modules.presence_confirmation.domain.booking import PresenceSettings, normalize_whatsapp_phone

RELEASED_CONTEXT_WINDOW = timedelta(days=3)


def phone_from_thread(tenant_id: str, base_thread_id: str | None) -> str | None:
    """`<tenant>:<telefone>` → telefone. Conversa do site (sem telefone) → None."""
    prefix = f"{tenant_id}:"
    if not base_thread_id or not base_thread_id.startswith(prefix):
        return None
    contact = base_thread_id[len(prefix):].split("@")[0]
    return normalize_whatsapp_phone(contact) if contact.isdigit() else None


def released_booking_block(bookings: BookingRepository, settings: PresenceSettingsRepository, texts: TextProvider,
                           tenant_id: str, phone: str, now: datetime) -> str:
    booking = bookings.last_released(tenant_id, phone, now - RELEASED_CONTEXT_WINDOW)
    if booking is None:
        return ""
    values = booking_values(booking, settings.get(tenant_id) or PresenceSettings())
    # A busca compara só os 8 últimos dígitos: com outro DDD pode ser outra pessoa,
    # então os dados do cadastro não entram no prompt.
    registered = normalize_whatsapp_phone(booking.cliente_telefone)
    same_area = registered is not None and registered[:4] == (normalize_whatsapp_phone(phone) or "")[:4]
    for key in ("nome_completo", "telefone", "email"):
        values[key] = (values[key] if same_area else "") or "não informado"
    return render(texts.get("released_booking_context"), **values)
