"""Conexão do WhatsApp Oficial (Meta Cloud API) de um tenant (EDI-133) — Domain layer."""
import secrets
from dataclasses import dataclass
from datetime import datetime

ONBOARDING_COEXISTENCE = "coexistence"  # número segue ativo no app WhatsApp Business
ONBOARDING_CLOUD_API = "cloud_api"  # número novo, registrado só na API (com PIN)
ONBOARDING_TYPES = (ONBOARDING_COEXISTENCE, ONBOARDING_CLOUD_API)

STATUS_CONNECTED = "connected"
STATUS_ERROR = "error"


@dataclass(frozen=True)
class OfficialConnection:
    tenant_id: str
    waba_id: str
    phone_number_id: str
    onboarding_type: str
    status: str
    display_phone_number: str | None = None
    verified_name: str | None = None
    access_token_encrypted: str | None = None
    pin_encrypted: str | None = None
    error_message: str | None = None
    connected_at: datetime | None = None

    @property
    def is_connected(self) -> bool:
        return self.status == STATUS_CONNECTED


def generate_registration_pin() -> str:
    """PIN de 6 dígitos da verificação em duas etapas, exigido no `/register` do número."""
    return f"{secrets.randbelow(1_000_000):06d}"
