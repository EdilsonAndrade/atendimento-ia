"""Agendamento local e configuração da confirmação de presença (D1) — Domain layer.

Framework-free: nenhuma dependência de FastAPI/psycopg/LangChain.
"""
import re
from dataclasses import dataclass, fields
from datetime import datetime, timedelta

STATUS_AGENDADO = "agendado"
STATUS_CONFIRMADO = "confirmado"
STATUS_CANCELADO = "cancelado"
STATUS_REMARCADO = "remarcado"
STATUS_NAO_CONFIRMOU = "nao_confirmou"
STATUSES = (STATUS_AGENDADO, STATUS_CONFIRMADO, STATUS_CANCELADO, STATUS_REMARCADO, STATUS_NAO_CONFIRMOU)

CHANNEL_WHATSAPP = "whatsapp"
CHANNEL_SITE = "site"

# Canal por onde o pedido de confirmação saiu (`last_request_channel`).
REQUEST_CHANNEL_WHATSAPP = "whatsapp"
REQUEST_CHANNEL_EMAIL = "email"
REQUEST_CHANNEL_NONE = "none"  # nenhum canal disponível: não tenta de novo

MAX_REQUESTS = 2

_DIGITOS_COMPARACAO = 8


def digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def normalize_whatsapp_phone(value: str | None) -> str | None:
    """Telefone no formato que o WhatsApp usa (só dígitos, com DDI).

    "(19) 99999-0001" → "5519999990001". Número já com DDI fica como está.
    Menos de 10 dígitos não é um telefone utilizável.
    """
    d = digits(value)
    if len(d) < 10:
        return None
    if len(d) in (10, 11):
        d = f"55{d}"
    return d


def same_phone(a: str | None, b: str | None) -> bool:
    da, db = digits(a), digits(b)
    if len(da) < _DIGITOS_COMPARACAO or len(db) < _DIGITOS_COMPARACAO:
        return False
    return da[-_DIGITOS_COMPARACAO:] == db[-_DIGITOS_COMPARACAO:]


@dataclass
class BookingRecord:
    tenant_id: str
    google_event_id: str
    start_at: datetime
    end_at: datetime
    channel: str
    summary: str | None = None
    cliente_nome: str | None = None
    cliente_telefone: str | None = None
    cliente_email: str | None = None
    base_thread_id: str | None = None
    active_thread_id: str | None = None
    status: str = STATUS_AGENDADO
    confirmation_requests_sent: int = 0
    last_request_at: datetime | None = None
    last_request_channel: str | None = None
    link_nonce: str | None = None
    rescheduled_from_event_id: str | None = None
    rescheduled_to_event_id: str | None = None
    status_changed_at: datetime | None = None
    status_thread_id: str | None = None
    wants_earlier: bool = False
    created_at: datetime | None = None
    id: int | None = None

    def belongs_to(self, email: str | None, phones) -> bool:
        """Mesmo cliente: e-mail igual ou telefone com os mesmos 8 últimos dígitos."""
        if email and self.cliente_email and self.cliente_email.strip().lower() == email.strip().lower():
            return True
        return any(same_phone(self.cliente_telefone, p) for p in phones or ())


class SettingOutOfRangeError(ValueError):
    def __init__(self, field: str, minimum: int, maximum: int):
        super().__init__(f"{field} deve estar entre {minimum} e {maximum}.")
        self.field = field


FIELD_RANGES: dict[str, tuple[int, int]] = {
    "lead_hours": (1, 168),
    "retry_hours": (1, 48),
    "deadline_hours": (0, 48),
    "quiet_start_hour": (0, 23),
    "quiet_end_hour": (0, 23),
}


@dataclass(frozen=True)
class PresenceSettings:
    enabled: bool = False
    lead_hours: int = 24
    retry_hours: int = 4
    deadline_hours: int = 3
    timezone: str = "America/Sao_Paulo"
    quiet_start_hour: int = 21
    quiet_end_hour: int = 8
    meta_template_name: str | None = None
    meta_template_language: str = "pt_BR"
    site_chat_url: str | None = None

    def with_changes(self, changes: dict) -> "PresenceSettings":
        known = {f.name for f in fields(self)}
        values = {**self.__dict__, **{k: v for k, v in changes.items() if k in known and v is not None}}
        for name, (minimum, maximum) in FIELD_RANGES.items():
            if not minimum <= int(values[name]) <= maximum:
                raise SettingOutOfRangeError(name, minimum, maximum)
        if values["deadline_hours"] >= values["lead_hours"]:
            raise ValueError("deadline_hours deve ser menor que lead_hours.")
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(values["timezone"])
        except Exception as exc:
            raise ValueError(f"timezone inválido: {values['timezone']!r}") from exc
        return PresenceSettings(**values)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


# --- WhatsApp oficial (Meta): janela de atendimento de 24 h ---------------------
META_MODE_TEXT = "text"
META_MODE_TEMPLATE = "template"
META_SERVICE_WINDOW_HOURS = 24


def choose_meta_mode(last_inbound_at: datetime | None, now: datetime, template_name: str | None) -> str | None:
    """Texto livre só dentro de 24 h da última mensagem RECEBIDA do cliente; fora
    da janela, só template aprovado. None = não dá para enviar pela Meta."""
    if last_inbound_at is not None and now - last_inbound_at < timedelta(hours=META_SERVICE_WINDOW_HOURS):
        return META_MODE_TEXT
    if template_name:
        return META_MODE_TEMPLATE
    return None
