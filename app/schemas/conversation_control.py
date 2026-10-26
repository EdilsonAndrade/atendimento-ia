# --- SCHEMAS (PYDANTIC) do controle de conversa: pausa humana, anti-loop, opt-out (EDI-134) ---
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class ConversationSettingsResponse(BaseModel):
    save_external_messages: bool
    auto_reply_max_count: int
    auto_reply_window_minutes: int
    auto_reply_pause_hours: int
    human_takeover_pause_minutes: int
    human_takeover_grace_minutes: int


class ConversationSettingsUpdate(BaseModel):
    """PATCH parcial: só os campos enviados mudam."""

    save_external_messages: Optional[bool] = None
    auto_reply_max_count: Optional[int] = Field(default=None, ge=1, le=50)
    auto_reply_window_minutes: Optional[int] = Field(default=None, ge=1, le=120)
    auto_reply_pause_hours: Optional[int] = Field(default=None, ge=1, le=72)
    human_takeover_pause_minutes: Optional[int] = Field(default=None, ge=1, le=1440)
    human_takeover_grace_minutes: Optional[int] = Field(default=None, ge=1, le=60)


class ClientConversationSettingsResponse(ConversationSettingsResponse):
    editable_fields: list[str]


class PausedContactResponse(BaseModel):
    phone: str
    reason: Literal["anti_loop", "human_takeover", "opt_out"]
    paused_until: Optional[datetime] = None
    created_at: Optional[datetime] = None
