"""Entidade TenantUser (login do portal do cliente, EDI-131) — Domain layer."""
from dataclasses import dataclass
from datetime import datetime, timedelta

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_DURATION = timedelta(minutes=15)


@dataclass
class TenantUser:
    id: str
    tenant_id: str
    name: str
    email: str
    password_hash: str
    is_active: bool = True
    must_change_password: bool = True
    failed_attempts: int = 0
    locked_until: datetime | None = None
    last_login_at: datetime | None = None
    token_version: int = 0
    tenant_name: str | None = None
    created_at: datetime | None = None
    # Flag do tenant (`tenants.portal_whatsapp_qr_enabled`): QR Code liberado no portal.
    tenant_whatsapp_qr_enabled: bool = False

    def is_locked(self, now: datetime) -> bool:
        return self.locked_until is not None and self.locked_until > now


def normalize_email(email: str) -> str:
    return email.strip().lower()
