"""Recuperação de quem conversou e não agendou (D3) — Domain layer. Framework-free."""
import re
import unicodedata
from dataclasses import dataclass, fields
from datetime import date, datetime, timedelta

MODE_APPROVAL = "aprovacao"
MODE_AUTOMATIC = "automatico"
MODES = (MODE_APPROVAL, MODE_AUTOMATIC)

MAX_ATTEMPTS = 2

# Motivos de encerramento (follow_up_queue.closed_reason)
CLOSE_REPLIED = "cliente respondeu"
CLOSE_BOOKED = "cliente agendou"
CLOSE_WAITLIST = "cliente entrou na fila de espera"
CLOSE_OPT_OUT = "opt-out"
CLOSE_PAUSED = "conversa pausada"
CLOSE_EXPIRED = "tentativa 1 não saiu a tempo"
CLOSE_NO_HISTORY = "sem mensagem do cliente no histórico"


class SettingOutOfRangeError(ValueError):
    def __init__(self, message: str, field: str):
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class RecoverySettings:
    enabled: bool = False
    mode: str = MODE_APPROVAL
    first_attempt_hours: int = 24
    second_attempt_hours: int = 72
    meta_template_name: str | None = None
    meta_template_language: str = "pt_BR"

    def with_changes(self, changes: dict) -> "RecoverySettings":
        known = {f.name for f in fields(self)}
        values = {**self.__dict__, **{k: v for k, v in changes.items() if k in known and v is not None}}
        if values["mode"] not in MODES:
            raise SettingOutOfRangeError(f"mode deve ser um de {MODES}.", "mode")
        if not 1 <= int(values["first_attempt_hours"]) <= 168:
            raise SettingOutOfRangeError("first_attempt_hours deve estar entre 1 e 168.", "first_attempt_hours")
        if not int(values["first_attempt_hours"]) < int(values["second_attempt_hours"]) <= 336:
            raise SettingOutOfRangeError(
                "second_attempt_hours deve ser maior que first_attempt_hours e no máximo 336.", "second_attempt_hours"
            )
        return RecoverySettings(**values)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class RecoveryEntry:
    """Entrada da `follow_up_queue` vista pela D3."""

    id: int
    tenant_id: str
    base_thread_id: str
    outcome: str
    draft_message: str | None
    status: str
    attempts: int = 0
    last_attempt_at: datetime | None = None
    created_at: datetime | None = None


# ---------------------------------------------------------------- tempo
STEP_SEND_FIRST = "first"
STEP_SEND_SECOND = "second"
STEP_WAIT = "wait"
STEP_EXPIRE = "expire"
STEP_DONE = "done"


def next_step(entry: RecoveryEntry, settings: RecoverySettings, last_inbound_at: datetime, now: datetime) -> str:
    """Tentativa 1 em `first_attempt_hours` e tentativa 2 em `second_attempt_hours` depois da
    última mensagem do cliente. A 2 nunca sai antes de (second - first) horas depois da 1
    (aprovação tardia), e a 1 que não saiu até a hora da 2 não sai mais."""
    first_due = last_inbound_at + timedelta(hours=settings.first_attempt_hours)
    second_due = last_inbound_at + timedelta(hours=settings.second_attempt_hours)
    if entry.attempts >= MAX_ATTEMPTS:
        return STEP_DONE
    if entry.attempts == 0:
        if now >= second_due:
            return STEP_EXPIRE
        return STEP_SEND_FIRST if now >= first_due else STEP_WAIT
    gap = timedelta(hours=settings.second_attempt_hours - settings.first_attempt_hours)
    if entry.last_attempt_at is not None:
        second_due = max(second_due, entry.last_attempt_at + gap)
    return STEP_SEND_SECOND if now >= second_due else STEP_WAIT


# ---------------------------------------------------------------- preço
def _normalize(text: str | None) -> str:
    without_accents = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9$%,. ]+", " ", without_accents.lower()).split())


_MONEY_RE = re.compile(
    r"r\s?\$|\$\s?\d|\breais\b|\breal\b|\d+\s*(?:,|\.)\d{2}\b|\b\d+\s*(?:conto|contos|pila)\b"
    r"|\bpreco\b|\bvalor(?:es)?\b|\bcusta\b|\bcusto\b|\bmensalidade\b|\bplano(?:s)?\b"
)
_DISCOUNT_RE = re.compile(
    r"\d+\s*%|\bdesconto\b|\bpromo\w*|\boferta\b|\bgratis\b|\bcortesia\b|\bbrinde\b|\bcupom\b|\bcondicao especial\b"
    r"|\bsem custo\b|\bmetade do\b|\bpague\b|\bganhe\b|\boff\b"
)


def mentions_money(text: str | None) -> bool:
    return bool(_MONEY_RE.search(_normalize(text)))


def mentions_discount(text: str | None) -> bool:
    return bool(_DISCOUNT_RE.search(_normalize(text)))


def draft_is_safe(draft: str | None, oferta_texto: str | None, oferta_validade: date | None, today: date) -> bool:
    """O chat nunca passa preço: qualquer valor em dinheiro reprova o rascunho, mesmo com
    oferta vigente. Desconto/condição só passa quando o rascunho traz o texto da oferta
    vigente do tenant (e nada é inventado fora dela)."""
    if not draft or not draft.strip():
        return False
    if mentions_money(draft):
        return False
    if not mentions_discount(draft):
        return True
    vigente = bool(oferta_texto and oferta_validade and oferta_validade >= today)
    if not vigente:
        return False
    return _normalize(oferta_texto) in _normalize(draft)
