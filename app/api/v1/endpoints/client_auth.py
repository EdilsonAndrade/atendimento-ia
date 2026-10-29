"""Autenticação do portal do cliente (EDI-131)."""
import os

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.client_auth import get_client_token_issuer, get_current_client_allow_pending
from app.core.limiter import limiter
from app.schemas.client_portal import (
    ChangePasswordRequest,
    ClientLoginRequest,
    ClientLoginResponse,
    ClientUser,
    ForgotPasswordRequest,
    ResetPasswordRequest,
)
from modules.client_portal.application.auth import (
    AccountLockedError,
    ChangePasswordUseCase,
    ClientPrincipal,
    InactiveUserError,
    InvalidCredentialsError,
    InvalidResetTokenError,
    LoginResult,
    LoginUseCase,
    RequestPasswordResetUseCase,
    ResetPasswordUseCase,
    WrongCurrentPasswordError,
)
from modules.client_portal.domain.passwords import WeakPasswordError
from modules.client_portal.domain.tenant_user import TenantUser
from modules.client_portal.infrastructure.jwt_client_token import JwtClientTokenIssuer
from modules.client_portal.infrastructure.postgres_tenant_user_repository import (
    PostgresTenantUserRepository,
)
from modules.tenant_limits.infrastructure.smtp_email_sender import SmtpEmailSender

router = APIRouter(prefix="/client-auth", tags=["Portal do Cliente - Auth"])


def get_repository() -> PostgresTenantUserRepository:
    return PostgresTenantUserRepository()


def _to_client_user(user: TenantUser) -> ClientUser:
    return ClientUser(
        id=user.id,
        name=user.name,
        email=user.email,
        tenant_id=user.tenant_id,
        tenant_name=user.tenant_name,
        must_change_password=user.must_change_password,
        whatsapp_qr_enabled=user.tenant_whatsapp_qr_enabled,
    )


def _to_login_response(result: LoginResult) -> ClientLoginResponse:
    return ClientLoginResponse(
        access_token=result.access_token,
        expires_in=result.expires_in,
        user=_to_client_user(result.user),
    )


@router.post("/login", response_model=ClientLoginResponse, summary="Login do cliente com e-mail e senha")
@limiter.limit("30/minute")
def login(
    request: Request,
    payload: ClientLoginRequest,
    repository: PostgresTenantUserRepository = Depends(get_repository),
    token_issuer: JwtClientTokenIssuer = Depends(get_client_token_issuer),
):
    """O bloqueio por conta (5 erros → 15 min) é a defesa principal; o limite
    por IP é folgado porque o portal chama via servidor Next (IP compartilhado)."""
    try:
        return _to_login_response(LoginUseCase(repository, token_issuer).execute(payload.email, payload.password))
    except InvalidCredentialsError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="E-mail ou senha inválidos.")
    except AccountLockedError:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED, detail="Muitas tentativas. Tente novamente em 15 minutos."
        )
    except InactiveUserError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Usuário inativo.")


@router.get("/me", response_model=ClientUser, summary="Usuário logado no portal")
def me(principal: ClientPrincipal = Depends(get_current_client_allow_pending)):
    return _to_client_user(principal.user)


@router.post(
    "/change-password",
    response_model=ClientLoginResponse,
    summary="Troca a senha e devolve um novo token (os anteriores são invalidados)",
)
def change_password(
    payload: ChangePasswordRequest,
    principal: ClientPrincipal = Depends(get_current_client_allow_pending),
    repository: PostgresTenantUserRepository = Depends(get_repository),
    token_issuer: JwtClientTokenIssuer = Depends(get_client_token_issuer),
):
    try:
        result = ChangePasswordUseCase(repository, token_issuer).execute(
            principal.user, payload.current_password, payload.new_password
        )
    except WrongCurrentPasswordError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Senha atual incorreta.")
    except WeakPasswordError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return _to_login_response(result)


@router.post(
    "/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Envia link de redefinição (sempre 202, não revela se o e-mail existe)",
)
@limiter.limit("10/minute")
def forgot_password(
    request: Request,
    payload: ForgotPasswordRequest,
    repository: PostgresTenantUserRepository = Depends(get_repository),
):
    RequestPasswordResetUseCase(
        repository,
        SmtpEmailSender(),
        portal_url=os.getenv("CLIENT_PORTAL_URL", "https://interasisai.com.br"),
    ).execute(payload.email)
    return {"status": "accepted"}


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT, summary="Redefine a senha pelo link do e-mail")
@limiter.limit("10/minute")
def reset_password(
    request: Request,
    payload: ResetPasswordRequest,
    repository: PostgresTenantUserRepository = Depends(get_repository),
):
    try:
        ResetPasswordUseCase(repository).execute(payload.token, payload.new_password)
    except WeakPasswordError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    except InvalidResetTokenError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Link inválido ou expirado.")


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Logout (o front descarta o token)")
def logout():
    return None
