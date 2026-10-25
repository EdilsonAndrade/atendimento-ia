"""Gestão dos usuários do portal pelo admin da InterasisAI (EDI-131) — Application layer."""
from dataclasses import dataclass

from modules.client_portal.application.ports import TenantUserRepository
from modules.client_portal.domain.passwords import generate_temporary_password, hash_password
from modules.client_portal.domain.tenant_user import TenantUser, normalize_email


class TenantNotFoundError(Exception):
    pass


class TenantUserNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class UserWithTemporaryPassword:
    user: TenantUser
    temporary_password: str


class TenantUserAdminUseCase:
    def __init__(self, repository: TenantUserRepository):
        self._repository = repository

    def _ensure_tenant(self, tenant_id: str) -> None:
        if not self._repository.tenant_exists(tenant_id):
            raise TenantNotFoundError()

    def create(self, tenant_id: str, name: str, email: str) -> UserWithTemporaryPassword:
        self._ensure_tenant(tenant_id)
        temporary_password = generate_temporary_password()
        user = self._repository.create(
            tenant_id, name.strip(), normalize_email(email), hash_password(temporary_password)
        )
        return UserWithTemporaryPassword(user=user, temporary_password=temporary_password)

    def list(self, tenant_id: str) -> list[TenantUser]:
        self._ensure_tenant(tenant_id)
        return self._repository.list_by_tenant(tenant_id)

    def update(self, tenant_id: str, user_id: str, name: str | None, is_active: bool | None) -> TenantUser:
        self._ensure_tenant(tenant_id)
        user = self._repository.update_profile(
            tenant_id, user_id, name.strip() if name is not None else None, is_active
        )
        if user is None:
            raise TenantUserNotFoundError()
        return user

    def reset_password(self, tenant_id: str, user_id: str) -> str:
        self._ensure_tenant(tenant_id)
        user = self._repository.get_by_id(user_id)
        if user is None or user.tenant_id != tenant_id:
            raise TenantUserNotFoundError()
        temporary_password = generate_temporary_password()
        self._repository.set_password(user_id, hash_password(temporary_password), must_change_password=True)
        return temporary_password

    def delete(self, tenant_id: str, user_id: str) -> None:
        self._ensure_tenant(tenant_id)
        if not self._repository.delete(tenant_id, user_id):
            raise TenantUserNotFoundError()
