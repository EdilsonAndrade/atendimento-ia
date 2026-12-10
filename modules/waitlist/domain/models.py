"""Fila de espera, vaga aberta e candidatos (D2) — Domain layer. Framework-free."""
import re
import unicodedata
from dataclasses import dataclass, fields
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ENTRY_ATIVO = "ativo"
ENTRY_ENCAIXADO = "encaixado"
ENTRY_SAIU = "saiu"
ENTRY_VENCIDO = "vencido"

OFFER_ABERTA = "aberta"
OFFER_PREENCHIDA = "preenchida"
OFFER_ENCERRADA = "encerrada"

CAND_OFERTADO = "ofertado"
CAND_ACEITOU = "aceitou"
CAND_PERDEU = "perdeu"
CAND_EXPIROU = "expirou"

KIND_FILA = "fila"
KIND_ADIANTAR = "adiantar"

PERIODS = ("manha", "tarde", "noite")

# Vaga que começa em menos que isso não é ofertada (e a oferta em andamento encerra).
MIN_LEAD = timedelta(hours=2)


def normalize(text: str | None) -> str:
    without_accents = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", without_accents.lower()).split())


_STOPWORDS = {"com", "para", "sem", "dos", "das", "uma", "por"}


def service_matches(wanted: str | None, offered: str | None, ignore=()) -> bool:
    """Fila sem serviço aceita qualquer vaga; senão um nome contém o outro
    ("corte" x "Corte - Ana"). Com `ignore` (ex.: nomes de clientes que vão no título
    do evento), compara só as palavras que sobram: basta uma em comum."""
    w, o = normalize(wanted), normalize(offered)
    if not w:
        return True
    if not o:
        return False
    if w in o or o in w:
        return True
    names = {t for name in ignore for t in normalize(name).split()}
    w_tokens = [t for t in w.split() if t not in names]
    o_tokens = [t for t in o.split() if t not in names]
    if not w_tokens or not o_tokens:
        return False
    w2, o2 = " ".join(w_tokens), " ".join(o_tokens)
    if w2 in o2 or o2 in w2:
        return True
    return bool({t for t in w_tokens if len(t) > 2 and t not in _STOPWORDS}
                & {t for t in o_tokens if len(t) > 2 and t not in _STOPWORDS})


def strip_client_name(summary: str | None, client_name: str | None) -> str | None:
    """Tira o nome do cliente do título do evento ("Corte - Ana Souza" → "Corte"), para a
    vaga ser ofertada (e o novo evento criado) sem o nome de quem desmarcou."""
    if not summary:
        return summary
    names = {t for t in normalize(client_name).split() if len(t) > 1}
    if not names:
        return summary.strip()
    kept = [w for w in re.split(r"(\s+)", summary) if normalize(w) not in names]
    cleaned = re.sub(r"\s+", " ", "".join(kept))
    cleaned = re.sub(r"(\s*[-–|:,/]\s*)+$", "", cleaned)
    cleaned = re.sub(r"^(\s*[-–|:,/]\s*)+", "", cleaned)
    cleaned = re.sub(r"\s*([-–|:,/])(\s*[-–|:,/])+\s*", r" \1 ", cleaned).strip()
    return cleaned or None


def event_summary(servico: str | None, client_name: str | None) -> str:
    base = servico or "Agendamento"
    return f"{base} - {client_name}" if client_name else base


def period_of(hour: int) -> str:
    if hour < 12:
        return "manha"
    if hour < 18:
        return "tarde"
    return "noite"


def client_key(phone: str | None, email: str | None) -> str:
    """Identidade estável do cliente numa oferta (evita ofertar a mesma vaga 2x)."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) >= 8:
        return f"tel:{digits[-8:]}"
    return f"email:{(email or '').strip().lower()}"


@dataclass
class WaitlistEntry:
    tenant_id: str
    window_start: date
    window_end: date
    expires_at: datetime
    cliente_nome: str | None = None
    cliente_telefone: str | None = None
    cliente_email: str | None = None
    servico: str | None = None
    period: str | None = None
    base_thread_id: str | None = None
    status: str = ENTRY_ATIVO
    created_at: datetime | None = None
    id: int | None = None

    def accepts(self, slot_start: datetime, slot_summary: str | None, timezone_name: str, now: datetime) -> bool:
        if self.status != ENTRY_ATIVO or self.expires_at <= now:
            return False
        local = slot_start.astimezone(ZoneInfo(timezone_name))
        if not self.window_start <= local.date() <= self.window_end:
            return False
        if self.period and period_of(local.hour) != self.period:
            return False
        return service_matches(self.servico, slot_summary)


@dataclass
class SlotOffer:
    tenant_id: str
    source_booking_id: int
    slot_start: datetime
    slot_end: datetime
    servico: str | None = None
    status: str = OFFER_ABERTA
    round: int = 0
    round_started_at: datetime | None = None
    filled_by_candidate_id: int | None = None
    filled_booking_id: int | None = None
    closed_reason: str | None = None
    created_at: datetime | None = None
    id: int | None = None

    @property
    def duration(self) -> timedelta:
        return self.slot_end - self.slot_start


@dataclass
class OfferCandidate:
    offer_id: int
    kind: str
    client_key: str
    round: int
    waitlist_entry_id: int | None = None
    booking_id: int | None = None
    cliente_nome: str | None = None
    cliente_telefone: str | None = None
    cliente_email: str | None = None
    channel: str | None = None
    link_nonce: str | None = None
    status: str = CAND_OFERTADO
    sent_at: datetime | None = None
    id: int | None = None


class SettingOutOfRangeError(ValueError):
    def __init__(self, field: str, minimum: int, maximum: int):
        super().__init__(f"{field} deve estar entre {minimum} e {maximum}.")
        self.field = field


FIELD_RANGES = {"round_size": (1, 10), "offer_minutes": (5, 720), "waitlist_days": (1, 90)}


@dataclass(frozen=True)
class WaitlistSettings:
    enabled: bool = False
    round_size: int = 3
    offer_minutes: int = 60
    waitlist_days: int = 14
    release_no_shows: bool = False

    def with_changes(self, changes: dict) -> "WaitlistSettings":
        known = {f.name for f in fields(self)}
        values = {**self.__dict__, **{k: v for k, v in changes.items() if k in known and v is not None}}
        for name, (minimum, maximum) in FIELD_RANGES.items():
            if not minimum <= int(values[name]) <= maximum:
                raise SettingOutOfRangeError(name, minimum, maximum)
        return WaitlistSettings(**values)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


# ---------------------------------------------------------------- rodadas
STEP_CLOSE_NO_TIME = "close_no_time"
STEP_WAIT = "wait"
STEP_NEW_ROUND = "new_round"


def next_offer_step(offer: SlotOffer, settings: WaitlistSettings, now: datetime) -> str:
    if offer.slot_start - now < MIN_LEAD:
        return STEP_CLOSE_NO_TIME
    if offer.round_started_at is not None and now < offer.round_started_at + timedelta(minutes=settings.offer_minutes):
        return STEP_WAIT
    return STEP_NEW_ROUND
