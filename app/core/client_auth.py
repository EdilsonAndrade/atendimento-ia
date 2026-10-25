"""Dependências FastAPI de autenticação do portal do cliente (EDI-131)."""
from fastapi import HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from modules.client_portal.application.auth import (
    AuthenticateClientUseCase,
    ClientPrincipal,
    PasswordChangeRequiredError,
)
from modules.client_portal.application.ports import InvalidClientTokenError
from modules.client_portal.infrastructure.jwt_client_token import (
    ClientTokenNotConfiguredError,
    JwtClientTokenIssuer,
)
from modules.client_portal.infrastructure.postgres_tenant_user_repository import (
    PostgresTenantUserRepository,
)

_bearer = HTTPBearer(auto_error=False)


def get_client_token_issuer() -> JwtClientTokenIssuer:
    try:
        return JwtClientTokenIssuer()
    except ClientTokenNotConfiguredError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Portal do cliente indisponível: CLIENT_JWT_SECRET ausente ou com menos de 32 caracteres.",
        )


def _authenticate(
    credentials: HTTPAuthorizationCredentials | None, allow_pending_password_change: bool
) -> ClientPrincipal:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sessão inválida ou expirada.")
    use_case = AuthenticateClientUseCase(PostgresTenantUserRepository(), get_client_token_issuer())
    try:
        return use_case.execute(credentials.credentials, allow_pending_password_change)
    except InvalidClientTokenError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sessão inválida ou expirada.")
    except PasswordChangeRequiredError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Troca de senha obrigatória.")


def get_current_client(
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer),
) -> ClientPrincipal:
    """Para as rotas `/client/*`: exige senha definitiva (403 enquanto a temporária não for trocada)."""
    return _authenticate(credentials, allow_pending_password_change=False)


def get_current_client_allow_pending(
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer),
) -> ClientPrincipal:
    """Para `/client-auth/me` e `/client-auth/change-password`, usadas justamente na troca obrigatória."""
    return _authenticate(credentials, allow_pending_password_change=True)
