"""Casos de uso de autenticação do portal do cliente (EDI-131) — Application layer."""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from modules.client_portal.application.ports import (
    ClientTokenIssuer,
    EmailSenderPort,
    InvalidClientTokenError,
    TenantUserRepository,
)
from modules.client_portal.domain.passwords import (
    generate_reset_token,
    hash_password,
    hash_reset_token,
    validate_password_strength,
    verify_password,
)
from modules.client_portal.domain.tenant_user import (
    LOCKOUT_DURATION,
    MAX_FAILED_ATTEMPTS,
    TenantUser,
    normalize_email,
)

logger = logging.getLogger(__name__)

RESET_TOKEN_TTL = timedelta(hours=1)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InvalidCredentialsError(Exception):
    pass


class AccountLockedError(Exception):
    pass


class InactiveUserError(Exception):
    pass


class PasswordChangeRequiredError(Exception):
    pass


class WrongCurrentPasswordError(Exception):
    pass


class InvalidResetTokenError(Exception):
    pass


@dataclass(frozen=True)
class LoginResult:
    access_token: str
    expires_in: int
    user: TenantUser


class LoginUseCase:
    def __init__(
        self,
        repository: TenantUserRepository,
        token_issuer: ClientTokenIssuer,
        clock: Callable[[], datetime] = _utcnow,
    ):
        self._repository = repository
        self._token_issuer = token_issuer
        self._clock = clock

    def execute(self, email: str, password: str) -> LoginResult:
        now = self._clock()
        user = self._repository.get_by_email(normalize_email(email))
        if user is None:
            raise InvalidCredentialsError()
        if user.is_locked(now):
            raise AccountLockedError()

        if not verify_password(password, user.password_hash):
            attempts = user.failed_attempts + 1
            locked_until = None
            if attempts >= MAX_FAILED_ATTEMPTS:
                locked_until = now + LOCKOUT_DURATION
                attempts = 0
            self._repository.register_failed_login(user.id, attempts, locked_until)
            if locked_until is not None:
                raise AccountLockedError()
            raise InvalidCredentialsError()

        # Inativo só é revelado com a senha correta — senão o 403 entregaria
        # quais e-mails existem.
        if not user.is_active:
            raise InactiveUserError()

        self._repository.register_successful_login(user.id, now)
        return LoginResult(
            access_token=self._token_issuer.issue(user),
            expires_in=self._token_issuer.expires_in,
            user=user,
        )


@dataclass(frozen=True)
class ClientPrincipal:
    user: TenantUser

    @property
    def tenant_id(self) -> str:
        return self.user.tenant_id


class AuthenticateClientUseCase:
    """Valida o JWT e confere no banco que o usuário segue ativo e que o token
    não foi revogado (`token_version`)."""

    def __init__(self, repository: TenantUserRepository, token_issuer: ClientTokenIssuer):
        self._repository = repository
        self._token_issuer = token_issuer

    def execute(self, token: str, allow_pending_password_change: bool = False) -> ClientPrincipal:
        claims = self._token_issuer.decode(token)
        user = self._repository.get_by_id(claims.user_id)
        if (
            user is None
            or not user.is_active
            or user.tenant_id != claims.tenant_id
            or user.token_version != claims.token_version
        ):
            raise InvalidClientTokenError()
        if user.must_change_password and not allow_pending_password_change:
            raise PasswordChangeRequiredError()
        return ClientPrincipal(user=user)


class ChangePasswordUseCase:
    def __init__(self, repository: TenantUserRepository, token_issuer: ClientTokenIssuer):
        self._repository = repository
        self._token_issuer = token_issuer

    def execute(self, user: TenantUser, current_password: str, new_password: str) -> LoginResult:
        if not verify_password(current_password, user.password_hash):
            raise WrongCurrentPasswordError()
        validate_password_strength(new_password)
        self._repository.set_password(user.id, hash_password(new_password), must_change_password=False)

        # `set_password` incrementou o token_version: o token atual morreu, então
        # devolvemos um novo para o portal seguir logado sem pedir a senha de novo.
        updated = self._repository.get_by_id(user.id)
        return LoginResult(
            access_token=self._token_issuer.issue(updated),
            expires_in=self._token_issuer.expires_in,
            user=updated,
        )


class RequestPasswordResetUseCase:
    def __init__(
        self,
        repository: TenantUserRepository,
        email_sender: EmailSenderPort,
        portal_url: str,
        clock: Callable[[], datetime] = _utcnow,
    ):
        self._repository = repository
        self._email_sender = email_sender
        self._portal_url = portal_url.rstrip("/")
        self._clock = clock

    def execute(self, email: str) -> None:
        """Nunca revela se o e-mail existe: o endpoint responde 202 em todos os casos."""
        user = self._repository.get_by_email(normalize_email(email))
        if user is None or not user.is_active:
            logger.info("[EDI-131] Pedido de redefinição para e-mail sem usuário ativo — ignorado.")
            return

        token = generate_reset_token()
        self._repository.save_reset_token(user.id, hash_reset_token(token), self._clock() + RESET_TOKEN_TTL)
        link = f"{self._portal_url}/pt-BR/portal/redefinir-senha?token={token}"
        self._email_sender.send(
            [user.email],
            "InterasisAI — redefinição de senha",
            (
                f"Olá, {user.name}.\n\n"
                "Recebemos um pedido para redefinir a senha do seu acesso ao portal InterasisAI.\n"
                f"Para criar uma nova senha, acesse o link abaixo (válido por 1 hora):\n\n{link}\n\n"
                "Se você não fez esse pedido, ignore este e-mail — sua senha continua a mesma."
            ),
        )


class ResetPasswordUseCase:
    def __init__(self, repository: TenantUserRepository, clock: Callable[[], datetime] = _utcnow):
        self._repository = repository
        self._clock = clock

    def execute(self, token: str, new_password: str) -> None:
        validate_password_strength(new_password)
        user_id = self._repository.consume_reset_token(hash_reset_token(token), self._clock())
        if user_id is None:
            raise InvalidResetTokenError()
        self._repository.set_password(user_id, hash_password(new_password), must_change_password=False)
