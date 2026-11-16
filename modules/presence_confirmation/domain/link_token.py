"""Token assinado dos links do e-mail de confirmação de presença (D1) — Domain layer.

Formato: base64url(json{b, a, e, n}) + "." + base64url(HMAC-SHA256).
- `b`: id do agendamento local; `a`: ação (confirmar | remarcar | cancelar);
- `e`: expiração (epoch, = horário do agendamento); `n`: nonce de uso único,
  conferido com `booking_records.link_nonce` (apagado depois do uso).
"""
import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timezone

ACTION_CONFIRM = "confirmar"
ACTION_RESCHEDULE = "remarcar"
ACTION_CANCEL = "cancelar"
# D2: aceite de vaga pelo e-mail. Aqui `b` é o id do candidato (slot_offer_candidates).
ACTION_ACCEPT_SLOT = "aceitar_vaga"
ACTIONS = (ACTION_CONFIRM, ACTION_RESCHEDULE, ACTION_CANCEL, ACTION_ACCEPT_SLOT)


class InvalidLinkToken(Exception):
    pass


class ExpiredLinkToken(InvalidLinkToken):
    pass


@dataclass(frozen=True)
class LinkClaims:
    booking_id: int
    action: str
    expires_at: datetime
    nonce: str


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(secret: str, payload: str) -> str:
    return _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())


def build_token(secret: str, booking_id: int, action: str, expires_at: datetime, nonce: str) -> str:
    if action not in ACTIONS:
        raise ValueError(f"ação inválida: {action!r}")
    payload = _b64(
        json.dumps(
            {"b": booking_id, "a": action, "e": int(expires_at.timestamp()), "n": nonce}, separators=(",", ":")
        ).encode()
    )
    return f"{payload}.{_sign(secret, payload)}"


def parse_token(secret: str, token: str, now: datetime | None = None) -> LinkClaims:
    try:
        payload, signature = token.split(".", 1)
    except ValueError as exc:
        raise InvalidLinkToken("formato inválido") from exc
    if not hmac.compare_digest(_sign(secret, payload), signature):
        raise InvalidLinkToken("assinatura inválida")
    try:
        data = json.loads(_unb64(payload))
        claims = LinkClaims(
            booking_id=int(data["b"]),
            action=str(data["a"]),
            expires_at=datetime.fromtimestamp(int(data["e"]), tz=timezone.utc),
            nonce=str(data["n"]),
        )
    except Exception as exc:
        raise InvalidLinkToken("conteúdo inválido") from exc
    if claims.action not in ACTIONS:
        raise InvalidLinkToken("ação inválida")
    if (now or datetime.now(timezone.utc)) >= claims.expires_at:
        raise ExpiredLinkToken("link expirado")
    return claims
