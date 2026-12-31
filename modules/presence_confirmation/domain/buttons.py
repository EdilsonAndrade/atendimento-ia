"""Botões do pedido de confirmação (EDI-141) — Domain layer.

Payload enviado em cada botão de resposta rápida: `presence:<booking_id>:<ação>`.
A ação vem do texto do botão no template (Confirmar / Remarcar / Cancelar, em
pt/en/es); botão que não se encaixa vira `other` e o clique segue para a IA.
"""
import re
import unicodedata
from dataclasses import dataclass

PAYLOAD_PREFIX = "presence"

BUTTON_CONFIRM = "confirm"
BUTTON_RESCHEDULE = "reschedule"
BUTTON_CANCEL = "cancel"
BUTTON_CANCEL_YES = "cancel_yes"
BUTTON_CANCEL_NO = "cancel_no"
BUTTON_OTHER = "other"
BUTTON_ACTIONS = (BUTTON_CONFIRM, BUTTON_RESCHEDULE, BUTTON_CANCEL, BUTTON_CANCEL_YES, BUTTON_CANCEL_NO, BUTTON_OTHER)

# Ordem importa: "reagendar" e "remarcar" antes de "cancelar"/"confirmar" não colidem,
# mas "desmarcar" é cancelamento.
_KEYWORDS = (
    (BUTTON_RESCHEDULE, ("remarc", "reagend", "reprogram", "reschedul", "outro horario", "mudar horario")),
    (BUTTON_CANCEL, ("cancel", "desmarc", "nao vou", "nao poderei")),
    (BUTTON_CONFIRM, ("confirm", "sim", "vou sim", "estarei", "yes", "si")),
)


def _normalize(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", plain.lower()).strip()


def classify_button(text: str) -> str:
    normalized = _normalize(text)
    words = set(re.findall(r"[a-z]+", normalized))
    for action, keywords in _KEYWORDS:
        for keyword in keywords:
            if (" " in keyword or len(keyword) > 3) and keyword in normalized:
                return action
            if keyword in words:
                return action
    return BUTTON_OTHER


def build_payload(booking_id: int, action: str) -> str:
    return f"{PAYLOAD_PREFIX}:{booking_id}:{action}"


@dataclass(frozen=True)
class ButtonPayload:
    booking_id: int
    action: str


def parse_payload(payload: str | None) -> ButtonPayload | None:
    parts = (payload or "").split(":")
    if len(parts) != 3 or parts[0] != PAYLOAD_PREFIX or not parts[1].isdigit() or parts[2] not in BUTTON_ACTIONS:
        return None
    return ButtonPayload(int(parts[1]), parts[2])
