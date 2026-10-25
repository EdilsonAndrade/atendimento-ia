"""Ports (Protocols) do módulo client_portal — Application layer."""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from modules.client_portal.domain.tenant_user import TenantUser


class TenantUserRepository(Protocol):
    def get_by_id(self, user_id: str) -> TenantUser | None:
        ...

    def get_by_email(self, email: str) -> TenantUser | None:
        """Busca case-insensitive (o e-mail é único globalmente)."""
        ...

    def list_by_tenant(self, tenant_id: str) -> list[TenantUser]:
        ...

    def tenant_exists(self, tenant_id: str) -> bool:
        ...

    def create(self, tenant_id: str, name: str, email: str, password_hash: str) -> TenantUser:
        """Lança EmailAlreadyExistsError se o e-mail já estiver cadastrado."""
        ...

    def update_profile(
        self, tenant_id: str, user_id: str, name: str | None, is_active: bool | None
    ) -> TenantUser | None:
        """Desativar incrementa `token_version` (derruba sessões abertas).
        Devolve None se o usuário não existir no tenant."""
        ...

    def set_password(self, user_id: str, password_hash: str, must_change_password: bool) -> None:
        """Também zera o bloqueio e incrementa `token_version`."""
        ...

    def register_failed_login(self, user_id: str, failed_attempts: int, locked_until: datetime | None) -> None:
        ...

    def register_successful_login(self, user_id: str, now: datetime) -> None:
        ...

    def delete(self, tenant_id: str, user_id: str) -> bool:
        ...

    def save_reset_token(self, user_id: str, token_hash: str, expires_at: datetime) -> None:
        ...

    def consume_reset_token(self, token_hash: str, now: datetime) -> str | None:
        """Marca o token como usado e devolve o `user_id` — None se não existir,
        já tiver sido usado ou estiver expirado (uso único, atômico)."""
        ...


class EmailAlreadyExistsError(Exception):
    pass


@dataclass(frozen=True)
class ClientTokenClaims:
    user_id: str
    tenant_id: str
    token_version: int


class ClientTokenIssuer(Protocol):
    expires_in: int

    def issue(self, user: TenantUser) -> str:
        ...

    def decode(self, token: str) -> ClientTokenClaims:
        """Lança InvalidClientTokenError para token inválido/expirado/de outro emissor."""
        ...


class InvalidClientTokenError(Exception):
    pass


class EmailSenderPort(Protocol):
    def send(self, to: list[str], subject: str, body: str) -> None:
        ...


@dataclass(frozen=True)
class WhatsAppInstanceStatus:
    """`state`: not_created | connecting | open | close."""

    state: str
    phone_number: str | None = None
    profile_name: str | None = None


class WhatsAppGateway(Protocol):
    """Evolution API vista pelo portal do cliente."""

    def fetch_status(self, instance_name: str) -> WhatsAppInstanceStatus:
        ...

    def create_instance(self, instance_name: str) -> str | None:
        """Cria a instância e devolve o QR (data URL base64)."""
        ...

    def connect(self, instance_name: str) -> str | None:
        """Devolve o QR atual (data URL base64); None se já conectada."""
        ...

    def logout(self, instance_name: str) -> None:
        ...


class WhatsAppGatewayError(Exception):
    pass


class TenantInstanceRepository(Protocol):
    def get_instance_name(self, tenant_id: str) -> str | None:
        ...

    def instance_name_taken(self, instance_name: str) -> bool:
        ...

    def save(self, tenant_id: str, instance_name: str) -> None:
        ...
