"""Montagem dos textos do pedido de confirmação (D1) — Application layer."""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from modules.presence_confirmation.domain.booking import BookingRecord, PresenceSettings

_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")
_DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")


def render(template: str, **values) -> str:
    """Placeholder desconhecido fica intacto (texto editado pelo admin nunca quebra)."""

    def _sub(match):
        key = match.group(1)
        return str(values[key]) if key in values else match.group(0)

    return _PLACEHOLDER_RE.sub(_sub, template)


def booking_values(booking: BookingRecord, settings: PresenceSettings, business_name: str = "") -> dict:
    local: datetime = booking.start_at.astimezone(ZoneInfo(settings.timezone))
    nome = (booking.cliente_nome or "").strip().split(" ")[0] or "tudo bem"
    return {
        "nome": nome,
        "nome_completo": booking.cliente_nome or "",
        "servico": booking.summary or "atendimento",
        "data": f"{_DIAS[local.weekday()]}, {local:%d/%m}",
        "hora": f"{local:%H:%M}",
        "empresa": business_name or "",
        "empresa_trecho": f"na {business_name} " if business_name else "",
        "telefone": booking.cliente_telefone or "não informado",
        "email": booking.cliente_email or "não informado",
        # EDI-141: variáveis extras dos templates de lembrete.
        "profissional": booking.professional or business_name or "",
        "data_hora": f"{local:%d/%m} às {local:%H:%M}",
        "instrucoes": settings.pre_appointment_instructions or "",
    }


def template_params(variables: tuple[str, ...], values: dict) -> list[str]:
    """Um valor por variável do template. A Meta recusa parâmetro vazio: usa "-"."""
    return [str(values.get(key) or "").strip() or "-" for key in variables]
