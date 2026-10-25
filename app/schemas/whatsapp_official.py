# --- SCHEMAS (PYDANTIC) do WhatsApp Oficial no portal do cliente (EDI-133) ---
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class WhatsAppOfficialConfigResponse(BaseModel):
    app_id: str
    config_id: str
    graph_api_version: str


class WhatsAppOfficialStatusResponse(BaseModel):
    provider: Literal["evolution", "meta_cloud"]
    status: Literal["not_connected", "connected", "error"]
    display_phone_number: Optional[str] = None
    verified_name: Optional[str] = None
    quality_rating: Optional[str] = None
    connected_at: Optional[datetime] = None
    error_message: Optional[str] = None


class WhatsAppOfficialConnectRequest(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    waba_id: str = Field(pattern=r"^\d{1,32}$")
    phone_number_id: str = Field(pattern=r"^\d{1,32}$")
    onboarding_type: Literal["coexistence", "cloud_api"]


class WhatsAppOfficialConnectResponse(BaseModel):
    status: Literal["connected"] = "connected"
    display_phone_number: Optional[str] = None
    verified_name: Optional[str] = None


class WhatsAppOfficialTestMessageRequest(BaseModel):
    # Somente dígitos, com DDI (ex.: 5511999998888).
    to: str = Field(pattern=r"^\d{10,15}$")
