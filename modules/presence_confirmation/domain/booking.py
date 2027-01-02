"""Agendamento local e configuração da confirmação de presença (D1) — Domain layer.

Framework-free: nenhuma dependência de FastAPI/psycopg/LangChain.
"""
import re
from dataclasses import dataclass, field, fields
from datetime import datetime, timedelta

STATUS_AGENDADO = "agendado"
STATUS_CONFIRMADO = "confirmado"
STATUS_CANCELADO = "cancelado"
STATUS_REMARCADO = "remarcado"
STATUS_NAO_CONFIRMOU = "nao_confirmou"
# EDI-141: cliques em "Cancelar" (aguarda o "sim") e "Remarcar" (a IA conduz).
STATUS_CANCELAMENTO_SOLICITADO = "cancelamento_solicitado"
STATUS_REMARCACAO_SOLICITADA = "remarcacao_solicitada"
# Esperando a pessoa terminar a ação (botões): no prazo também viram "não confirmou".
STATUSES_AWAITING_ACTION = (STATUS_CANCELAMENTO_SOLICITADO, STATUS_REMARCACAO_SOLICITADA)
STATUSES = (
    STATUS_AGENDADO, STATUS_CONFIRMADO, STATUS_CANCELADO, STATUS_REMARCADO, STATUS_NAO_CONFIRMOU,
    STATUS_CANCELAMENTO_SOLICITADO, STATUS_REMARCACAO_SOLICITADA,
)

CHANNEL_WHATSAPP = "whatsapp"
CHANNEL_SITE = "site"
CHANNEL_GOOGLE_CALENDAR = "google_calendar"

# Origem do agendamento (EDI-141).
SOURCE_AGENDAMENTOS = "agendamentos"  # marcado pela IA (tools do Google Calendar)
SOURCE_GOOGLE_CALENDAR = "google_calendar"  # criado direto na agenda, importado pelo robô

# Canal por onde o pedido de confirmação saiu (`last_request_channel`).
REQUEST_CHANNEL_WHATSAPP = "whatsapp"
REQUEST_CHANNEL_EMAIL = "email"
REQUEST_CHANNEL_NONE = "none"  # nenhum canal disponível: não tenta de novo

# `status_thread_id` de quem perdeu o horário por falta de confirmação: aqui (release_slot)
# ou pela fila de espera (`release_no_shows`, D2).
THREAD_NO_RESPONSE_RELEASE = "no_response_release"
RELEASE_THREADS = (THREAD_NO_RESPONSE_RELEASE, "no_show_release")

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
    source: str = SOURCE_AGENDAMENTOS
    professional: str | None = None
    reminders_sent: int = 0
    followup_sent: bool = False

    @property
    def released_for_no_response(self) -> bool:
        """Cancelado pelo sistema porque a pessoa não confirmou a tempo."""
        return self.status == STATUS_CANCELADO and self.status_thread_id in RELEASE_THREADS

    def belongs_to(self, email: str | None, phones) -> bool:
        """Mesmo cliente: e-mail igual ou telefone com os mesmos 8 últimos dígitos."""
        if email and self.cliente_email and self.cliente_email.strip().lower() == email.strip().lower():
            return True
        return any(same_phone(self.cliente_telefone, p) for p in phones or ())


class SettingOutOfRangeError(ValueError):
    def __init__(self, field: str, minimum: int, maximum: int):
        super().__init__(f"{field} deve estar entre {minimum} e {maximum}.")
        self.field = field


NO_RESPONSE_NOTIFY = "notify"
NO_RESPONSE_RELEASE_SLOT = "release_slot"
NO_RESPONSE_ACTIONS = (NO_RESPONSE_NOTIFY, NO_RESPONSE_RELEASE_SLOT)

MAX_REMINDERS = 5
MAX_INSTRUCTIONS_LENGTH = 1000
REMINDER_OFFSET_RANGE = (30, 7 * 24 * 60)
FOLLOWUP_RANGE = (30, 48 * 60)
DEADLINE_RANGE = (0, 48 * 60)
# Liberar a vaga só faz sentido se ainda der tempo de oferecê-la na fila de espera
# (D2 só oferece horários a mais de 2h — modules/waitlist/domain/models.py MIN_LEAD).
# +30 min de folga: o robô roda a cada 10 min e a fila exige início > agora + 2h.
RELEASE_SLOT_MIN_DEADLINE = 2 * 60 + 30

# Valores que podem ir em cada variável ({{1}}, {{2}}…) de um template de lembrete.
TEMPLATE_VARIABLE_KEYS = (
    "nome", "nome_completo", "servico", "empresa", "profissional", "data", "hora", "data_hora", "instrucoes",
)
# Sem lista explícita: montada pelo número de variáveis do template.
_DEFAULT_VARIABLES = {
    0: (),
    1: ("nome",),
    2: ("nome", "data_hora"),
    3: ("nome", "empresa", "data_hora"),
    4: ("nome", "empresa", "data_hora", "instrucoes"),
}


def default_template_variables(count: int) -> tuple[str, ...]:
    if count in _DEFAULT_VARIABLES:
        return _DEFAULT_VARIABLES[count]
    return _DEFAULT_VARIABLES[4] + ("instrucoes",) * (count - 4)


@dataclass(frozen=True)
class Reminder:
    """Um lembrete: sai `offset_minutes` antes do horário, pelo template indicado
    (fora da janela de 24h da Meta) ou como texto livre."""

    offset_minutes: int
    template_name: str | None = None
    template_language: str | None = None
    template_variables: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "offset_minutes": self.offset_minutes,
            "template_name": self.template_name,
            "template_language": self.template_language,
            "template_variables": list(self.template_variables),
        }

    @staticmethod
    def from_dict(data: dict) -> "Reminder":
        return Reminder(
            offset_minutes=int(data["offset_minutes"]),
            template_name=(data.get("template_name") or None),
            template_language=(data.get("template_language") or None),
            template_variables=tuple(data.get("template_variables") or ()),
        )


def parse_hhmm(value: str, field_name: str) -> int:
    """"21:30" → minutos do dia."""
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", (value or "").strip())
    if not match:
        raise ValueError(f"{field_name} deve estar no formato HH:MM.")
    return int(match.group(1)) * 60 + int(match.group(2))


def format_hhmm(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def _in_range(name: str, value: int, bounds: tuple[int, int]) -> None:
    if not bounds[0] <= int(value) <= bounds[1]:
        raise SettingOutOfRangeError(name, *bounds)


@dataclass(frozen=True)
class PresenceSettings:
    enabled: bool = False
    reminders: tuple[Reminder, ...] = field(default_factory=lambda: (Reminder(24 * 60),))
    no_response_followup_minutes: int | None = 4 * 60
    no_response_deadline_minutes: int = 3 * 60
    no_response_action: str = NO_RESPONSE_NOTIFY
    timezone: str = "America/Sao_Paulo"
    quiet_start_hour: int = 21
    quiet_start_minute: int = 0
    quiet_end_hour: int = 8
    quiet_end_minute: int = 0
    pre_appointment_instructions: str | None = None
    # Template "da vez" usado pelo sender. D2/D3/D4 trocam por cópia; a D1 usa o do lembrete.
    meta_template_name: str | None = None
    meta_template_language: str = "pt_BR"
    site_chat_url: str | None = None
    # Aviso de vaga liberada fora da janela de 24h (quase sempre: a pessoa não respondeu).
    release_template_name: str | None = None
    release_template_language: str | None = None
    release_template_variables: tuple[str, ...] = ()

    @property
    def quiet_start(self) -> str:
        return format_hhmm(self.quiet_start_hour, self.quiet_start_minute)

    @property
    def quiet_end(self) -> str:
        return format_hhmm(self.quiet_end_hour, self.quiet_end_minute)

    def sorted_reminders(self) -> tuple[Reminder, ...]:
        """Da maior antecedência para a menor (ordem de envio)."""
        return tuple(sorted(self.reminders, key=lambda r: r.offset_minutes, reverse=True))

    def with_changes(self, changes: dict) -> "PresenceSettings":
        """Aplica mudanças parciais e valida o resultado. `quiet_hours` = {start, end} em HH:MM;
        `reminders` = lista de dicts ou `Reminder`. Campos ausentes ficam como estão."""
        known = {f.name for f in fields(self)}
        values = dict(self.__dict__)
        nullable = {"no_response_followup_minutes", "pre_appointment_instructions", "site_chat_url",
                    "meta_template_name", "release_template_name", "release_template_language"}
        for key, value in changes.items():
            if key == "quiet_hours" and value is not None:
                start = parse_hhmm(value.get("start", self.quiet_start), "quiet_hours.start")
                end = parse_hhmm(value.get("end", self.quiet_end), "quiet_hours.end")
                values.update(quiet_start_hour=start // 60, quiet_start_minute=start % 60,
                              quiet_end_hour=end // 60, quiet_end_minute=end % 60)
            elif key == "reminders" and value is not None:
                values["reminders"] = tuple(r if isinstance(r, Reminder) else Reminder.from_dict(r) for r in value)
            elif key == "release_template_variables":
                values[key] = tuple(value or ())
            elif key in known and (value is not None or key in nullable):
                values[key] = value

        if isinstance(values.get("pre_appointment_instructions"), str):
            values["pre_appointment_instructions"] = values["pre_appointment_instructions"].strip() or None
        result = PresenceSettings(**values)
        result.validate()
        return result

    def validate(self) -> None:
        if len(self.reminders) > MAX_REMINDERS:
            raise ValueError(f"No máximo {MAX_REMINDERS} lembretes.")
        offsets = [r.offset_minutes for r in self.reminders]
        if len(set(offsets)) != len(offsets):
            raise ValueError("Dois lembretes com a mesma antecedência.")
        for reminder in self.reminders:
            _in_range("reminders.offset_minutes", reminder.offset_minutes, REMINDER_OFFSET_RANGE)
            for key in reminder.template_variables:
                if key not in TEMPLATE_VARIABLE_KEYS:
                    raise ValueError(f"Variável de template desconhecida: {key!r}.")
        for key in self.release_template_variables:
            if key not in TEMPLATE_VARIABLE_KEYS:
                raise ValueError(f"Variável de template desconhecida: {key!r}.")
        if self.enabled and not self.reminders:
            raise ValueError("Cadastre pelo menos um lembrete para ligar a confirmação.")
        if self.no_response_followup_minutes is not None:
            _in_range("no_response_followup_minutes", self.no_response_followup_minutes, FOLLOWUP_RANGE)
        _in_range("no_response_deadline_minutes", self.no_response_deadline_minutes, DEADLINE_RANGE)
        if offsets and self.no_response_deadline_minutes >= min(offsets):
            raise ValueError("no_response_deadline_minutes deve ser menor que a menor antecedência dos lembretes.")
        if self.no_response_action not in NO_RESPONSE_ACTIONS:
            raise ValueError(f"no_response_action deve ser um de {', '.join(NO_RESPONSE_ACTIONS)}.")
        if (self.no_response_action == NO_RESPONSE_RELEASE_SLOT
                and self.no_response_deadline_minutes < RELEASE_SLOT_MIN_DEADLINE):
            raise ValueError(
                "Para liberar a vaga, o prazo de \"não confirmou\" deve ser de pelo menos 2h30 "
                "(a lista de espera só oferece horários com mais de 2 horas de antecedência)."
            )
        if self.pre_appointment_instructions and len(self.pre_appointment_instructions) > MAX_INSTRUCTIONS_LENGTH:
            raise ValueError(f"pre_appointment_instructions aceita até {MAX_INSTRUCTIONS_LENGTH} caracteres.")
        for name, bound in (("quiet_start_hour", 23), ("quiet_end_hour", 23),
                            ("quiet_start_minute", 59), ("quiet_end_minute", 59)):
            _in_range(name, getattr(self, name), (0, bound))
        try:
            from zoneinfo import ZoneInfo

            ZoneInfo(self.timezone)
        except Exception as exc:
            raise ValueError(f"timezone inválido: {self.timezone!r}") from exc

    def as_dict(self) -> dict:
        return dict(self.__dict__)


# --- Status para a API (EDI-141) -------------------------------------------------
API_STATUSES = (
    "scheduled", "sent", "confirmed", "cancel_requested", "cancelled", "reschedule_requested",
    "rescheduled", "no_response",
)
_API_STATUS = {
    STATUS_CONFIRMADO: "confirmed",
    STATUS_CANCELAMENTO_SOLICITADO: "cancel_requested",
    STATUS_CANCELADO: "cancelled",
    STATUS_REMARCACAO_SOLICITADA: "reschedule_requested",
    STATUS_REMARCADO: "rescheduled",
    STATUS_NAO_CONFIRMOU: "no_response",
}


def api_status(booking: BookingRecord) -> str:
    if booking.status == STATUS_AGENDADO:
        return "sent" if booking.confirmation_requests_sent > 0 else "scheduled"
    return _API_STATUS.get(booking.status, booking.status)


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
