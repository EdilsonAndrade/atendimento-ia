# --- SCHEMAS (PYDANTIC) do portal do cliente (EDI-131) ---
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, EmailStr, Field


class ClientLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ClientUser(BaseModel):
    id: str
    name: str
    email: str
    tenant_id: str
    tenant_name: Optional[str] = None
    must_change_password: bool
    # Conexão por QR Code (Evolution) liberada no portal para este tenant.
    whatsapp_qr_enabled: bool = False


class ClientLoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: ClientUser


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=1, max_length=128)


class TenantUserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    email: EmailStr


class TenantUserUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    is_active: Optional[bool] = None


class TenantUserResponse(BaseModel):
    id: str
    name: str
    email: str
    is_active: bool
    must_change_password: bool
    last_login_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class TenantUserCreatedResponse(TenantUserResponse):
    temporary_password: str


class TemporaryPasswordResponse(BaseModel):
    temporary_password: str


WhatsAppQrState = Literal["not_created", "connecting", "open", "close"]


class PortalSettings(BaseModel):
    whatsapp_qr_enabled: bool = Field(description="Libera a conexão por QR Code (Evolution) no portal do tenant.")


class WhatsAppQrStatusResponse(BaseModel):
    instance_name: Optional[str] = None
    state: WhatsAppQrState
    phone_number: Optional[str] = None
    profile_name: Optional[str] = None


class WhatsAppQrCodeResponse(BaseModel):
    instance_name: Optional[str] = None
    state: WhatsAppQrState
    qrcode_base64: Optional[str] = None
