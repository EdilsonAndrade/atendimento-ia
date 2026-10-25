"""Gestão dos usuários do portal do cliente pelo admin (EDI-131).

Protegido por `X-Admin-Key` (ver `app/core/admin_api_key.py`): as respostas
trazem senha temporária.
"""
from fastapi import APIRouter, Depends, HTTPException, status

from app.core.admin_api_key import verificar_admin_api_key
from app.schemas.client_portal import (
    TemporaryPasswordResponse,
    TenantUserCreate,
    TenantUserCreatedResponse,
    TenantUserResponse,
    TenantUserUpdate,
)
from modules.client_portal.application.ports import EmailAlreadyExistsError
from modules.client_portal.application.user_admin import (
    TenantNotFoundError,
    TenantUserAdminUseCase,
    TenantUserNotFoundError,
)
from modules.client_portal.domain.tenant_user import TenantUser
from modules.client_portal.infrastructure.postgres_tenant_user_repository import (
    PostgresTenantUserRepository,
)

router = APIRouter(
    prefix="/tenants/{tenant_id}/users",
    tags=["Portal do Cliente - Usuários (admin)"],
    dependencies=[Depends(verificar_admin_api_key)],
)


def get_use_case() -> TenantUserAdminUseCase:
    return TenantUserAdminUseCase(PostgresTenantUserRepository())


def _to_response(user: TenantUser) -> TenantUserResponse:
    return TenantUserResponse(
        id=user.id,
        name=user.name,
        email=user.email,
        is_active=user.is_active,
        must_change_password=user.must_change_password,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


def _tenant_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant não encontrado.")


def _user_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuário não encontrado.")


@router.post("", response_model=TenantUserCreatedResponse, status_code=status.HTTP_201_CREATED)
def create_user(tenant_id: str, payload: TenantUserCreate, use_case: TenantUserAdminUseCase = Depends(get_use_case)):
    try:
        created = use_case.create(tenant_id, payload.name, payload.email)
    except TenantNotFoundError:
        raise _tenant_not_found()
    except EmailAlreadyExistsError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="E-mail já cadastrado.")
    return TenantUserCreatedResponse(
        **_to_response(created.user).model_dump(), temporary_password=created.temporary_password
    )


@router.get("", response_model=list[TenantUserResponse])
def list_users(tenant_id: str, use_case: TenantUserAdminUseCase = Depends(get_use_case)):
    try:
        return [_to_response(user) for user in use_case.list(tenant_id)]
    except TenantNotFoundError:
        raise _tenant_not_found()


@router.patch("/{user_id}", response_model=TenantUserResponse)
def update_user(
    tenant_id: str, user_id: str, payload: TenantUserUpdate, use_case: TenantUserAdminUseCase = Depends(get_use_case)
):
    try:
        return _to_response(use_case.update(tenant_id, user_id, payload.name, payload.is_active))
    except TenantNotFoundError:
        raise _tenant_not_found()
    except TenantUserNotFoundError:
        raise _user_not_found()


@router.post("/{user_id}/reset-password", response_model=TemporaryPasswordResponse)
def reset_user_password(tenant_id: str, user_id: str, use_case: TenantUserAdminUseCase = Depends(get_use_case)):
    try:
        return TemporaryPasswordResponse(temporary_password=use_case.reset_password(tenant_id, user_id))
    except TenantNotFoundError:
        raise _tenant_not_found()
    except TenantUserNotFoundError:
        raise _user_not_found()


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(tenant_id: str, user_id: str, use_case: TenantUserAdminUseCase = Depends(get_use_case)):
    try:
        use_case.delete(tenant_id, user_id)
    except TenantNotFoundError:
        raise _tenant_not_found()
    except TenantUserNotFoundError:
        raise _user_not_found()
